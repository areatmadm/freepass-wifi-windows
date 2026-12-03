using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32;

namespace FreepassWifi
{
    // Per-user commands (on, off, status) and the agent body (run).
    static class Agent
    {
        const string ServiceName = "freepass-wifi";
        const string MutexName = "Local\\freepass-wifi";
        const string StopName = "Local\\freepass-wifi-stop";
        const string RunKey = "Software\\Microsoft\\Windows\\CurrentVersion\\Run";

        sealed class Notice
        {
            public bool Stop;
            public uint Code;
            public Guid Interface;
            public byte[] Ssid;
            public double Ms;
        }

        #if NET
        // Assembly.Location is empty in a Native AOT exe.
        static string ExePath { get { return Environment.ProcessPath; } }
#else
        static string ExePath { get { return Assembly.GetExecutingAssembly().Location; } }
#endif

        static string Registered()
        {
            using (var key = Registry.CurrentUser.OpenSubKey(RunKey))
                return key == null ? null : key.GetValue(ServiceName) as string;
        }

        static bool Running()
        {
            Mutex existing;
            if (!Mutex.TryOpenExisting(MutexName, out existing)) return false;
            existing.Dispose();
            return true;
        }

        public static int Fail(string message)
        {
            Console.Error.WriteLine("error: " + message);
            return 1;
        }

        public static int Report()
        {
            bool registered;
            try
            {
                registered = Registered() != null;
            }
            catch (Exception)
            {
                return Fail("cannot read autostart registration");
            }
            if (registered && Running()) Console.WriteLine("freepass-wifi is on");
            else if (registered) Console.WriteLine("freepass-wifi is on but not running");
            else Console.WriteLine("freepass-wifi is off");
            return 0;
        }

        // Ask the agent to stop and wait for its mutex to go; kill it if it does not.
        static bool StopAgent()
        {
            if (!Running()) return true;
            EventWaitHandle stop;
            if (EventWaitHandle.TryOpenExisting(StopName, out stop))
            {
                stop.Set();
                stop.Dispose();
            }
            for (int i = 0; i < 50 && Running(); i++) Thread.Sleep(100);
            if (!Running()) return true;
            string self = Path.GetFileNameWithoutExtension(ExePath);
            foreach (var process in Process.GetProcessesByName(self))
            {
                using (process)
                {
                    if (process.Id == Process.GetCurrentProcess().Id) continue;
                    try { process.Kill(); } catch (Exception) { }
                }
            }
            for (int i = 0; i < 20 && Running(); i++) Thread.Sleep(100);
            return !Running();
        }

        public static int On()
        {
            try
            {
                using (var key = Registry.CurrentUser.CreateSubKey(RunKey))
                    key.SetValue(ServiceName, "\"" + ExePath + "\" run");
            }
            catch (Exception)
            {
                return Fail("cannot register autostart");
            }
            if (!StopAgent()) return Fail("cannot stop running agent");
            try
            {
                Process.Start(new ProcessStartInfo(ExePath, "run") { UseShellExecute = false, CreateNoWindow = true }).Dispose();
            }
            catch (Exception)
            {
                return Fail("cannot start agent");
            }
            for (int i = 0; i < 30 && !Running(); i++) Thread.Sleep(100);
            return Report();
        }

        public static int Off()
        {
            if (!StopAgent()) return Fail("cannot stop agent");
            try
            {
                using (var key = Registry.CurrentUser.OpenSubKey(RunKey, true))
                {
                    if (key != null) key.DeleteValue(ServiceName, false);
                }
            }
            catch (Exception)
            {
                return Fail("cannot remove autostart registration");
            }
            return Report();
        }

        static string OsBuild()
        {
            try
            {
                using (var key = Registry.LocalMachine.OpenSubKey("SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion"))
                {
                    string build = key.GetValue("CurrentBuildNumber") as string;
                    object revision = key.GetValue("UBR");
                    return build + (revision != null ? "." + revision : "");
                }
            }
            catch (Exception)
            {
                return "unknown";
            }
        }

        public static void LogStarted()
        {
            new Entry("started", null).Str("os_build", OsBuild()).Write();
        }

        public static int Run()
        {
            bool created;
            using (var mutex = new Mutex(true, MutexName, out created))
            {
                if (!created) return 0;
                try
                {
                    Native.FreeConsole();
                    return Serve();
                }
                finally
                {
                    mutex.ReleaseMutex();
                }
            }
        }

        static int Serve()
        {
            LogStarted();
            uint error;
            var wlan = Native.Wlan.Open(out error);
            if (wlan == null)
            {
                new Entry("stopped", null).Str("reason", "cannot open wlan handle (error " + error + ")").Write();
                return 1;
            }
            var queue = new BlockingCollection<Notice>();
            var stop = new EventWaitHandle(false, EventResetMode.ManualReset, StopName);
            new Thread(() =>
            {
                stop.WaitOne();
                queue.Add(new Notice { Stop = true });
            }) { IsBackground = true }.Start();

            uint registered = wlan.Register((data, context) =>
            {
                // Runs on a system thread: copy what is needed and leave.
                try
                {
                    double ms = Clock.Ms;
                    var note = Marshal.PtrToStructure<Native.WlanNotification>(data);
                    if (note.Source != Native.SourceAcm) return;
                    if (note.Code != Native.AcmConnectionComplete && note.Code != Native.AcmDisconnected) return;
                    byte[] ssid = null;
                    // WLAN_CONNECTION_NOTIFICATION_DATA: mode (4), WCHAR[256] profile (512), then DOT11_SSID.
                    if (note.Code == Native.AcmConnectionComplete && note.Data != IntPtr.Zero && note.DataSize >= 552)
                        ssid = Native.ReadSsid(note.Data, 516);
                    queue.Add(new Notice { Code = note.Code, Interface = note.Interface, Ssid = ssid, Ms = ms });
                }
                catch (Exception)
                {
                }
            });
            if (registered != 0)
            {
                new Entry("stopped", null).Str("reason", "cannot register wlan notification (error " + registered + ")").Write();
                wlan.Dispose();
                return 1;
            }

            var settled = new HashSet<Guid>();
            // Already connected when the agent starts.
            foreach (var iface in wlan.Interfaces())
            {
                if (iface.Value) queue.Add(new Notice { Code = Native.AcmConnectionComplete, Interface = iface.Key, Ssid = null, Ms = Clock.Ms });
            }

            var firstSample = new Timer(_ => Log.Resources(null), null, 60000, Timeout.Infinite);
            string reason = "stop requested";
            while (true)
            {
                var notice = queue.Take();
                if (notice.Stop) break;
                try
                {
                    React(wlan, settled, notice);
                }
                catch (Exception e)
                {
                    new Entry("stopped", null).Str("reason", "internal error " + e.GetType().Name).Write();
                    reason = "internal error " + e.GetType().Name;
                    break;
                }
            }
            firstSample.Dispose();
            wlan.Dispose();
            new Entry("stopped", null).Str("reason", reason).Write();
            return reason == "stop requested" ? 0 : 1;
        }

        static void React(Native.Wlan wlan, HashSet<Guid> settled, Notice notice)
        {
            if (notice.Code == Native.AcmDisconnected)
            {
                settled.Remove(notice.Interface);
                return;
            }
            byte[] ssid = notice.Ssid ?? wlan.CurrentSsid(notice.Interface);
            string portal = Portals.PortalOf(ssid);
            if (portal == null)
            {
                settled.Remove(notice.Interface);
                return;
            }
            if (settled.Contains(notice.Interface)) return;
            Guid iface = notice.Interface;
            Func<bool> claimed = () =>
            {
                var current = wlan.CurrentSsid(iface);
                return current != null && Portals.PortalOf(current) == portal;
            };
            uint ifindex = Native.InterfaceIndex(iface);
            Ncsi.Watch(120);
            if (Portal.Handle(Portals.SsidOf(portal), portal, notice.Ms, ifindex, claimed, delegate { }))
                settled.Add(iface);
        }
    }
}
