#if TEST
using System;
using System.Collections.Generic;
using System.Net;
using System.Text;
using System.Threading;

namespace FreepassWifi
{
    // Compiled into the test build only (define TEST). The release build contains none of this,
    // including the environment variable name (checked by build.ps1).
    static class TestHooks
    {
        public static bool NoBrowser;
        static Dictionary<string, IPEndPoint> map;

        // FREEPASS_TEST_MAP=host=ip:port,host=ip:port : where each host name connects to. The Host
        // header keeps the original name. Loopback only.
        public static IPEndPoint Map(string host)
        {
            if (map == null)
            {
                map = new Dictionary<string, IPEndPoint>(StringComparer.OrdinalIgnoreCase);
                string value = Environment.GetEnvironmentVariable("FREEPASS_TEST_MAP");
                foreach (string item in (value ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    int eq = item.IndexOf('=');
                    int colon = item.LastIndexOf(':');
                    IPAddress address;
                    int port;
                    if (eq < 1 || colon < eq || !IPAddress.TryParse(item.Substring(eq + 1, colon - eq - 1), out address)
                        || !int.TryParse(item.Substring(colon + 1), out port) || !IPAddress.IsLoopback(address))
                        continue;
                    map[item.Substring(0, eq)] = new IPEndPoint(address, port);
                }
            }
            IPEndPoint found;
            return map.TryGetValue(host, out found) ? found : null;
        }

        public static bool Command(string[] args, out int code)
        {
            code = 0;
            switch (args[0])
            {
                case "scenario":
                    code = Scenario(args);
                    return true;
                case "logpath":
                    Console.WriteLine(Log.DefaultPath());
                    return true;
                case "logfill":
                    code = LogFill(args);
                    return true;
                case "wlan-info":
                    code = WlanInfo();
                    return true;
                case "ncsi-state":
                    Console.WriteLine(Ncsi.State() ?? "unknown");
                    return true;
            }
            return false;
        }

        // scenario <portal-id> [--log <path>]: one join against the mapped hosts, through the same
        // Portal.Handle as the agent, without Wlan, autostart or the real browser.
        static int Scenario(string[] args)
        {
            string ssid = args.Length > 1 ? Portals.SsidOf(args[1]) : null;
            if (ssid == null) return Agent.Fail("usage: scenario <kt-starbucks|kt-starbucks-secure> [--log <path>]");
            if (args.Length == 4 && args[2] == "--log") Log.Path = args[3];
            NoBrowser = true;
            Agent.LogStarted();
            Portal.Handle(ssid, args[1], Clock.Ms, 0, () => true, Console.WriteLine);
            new Entry("stopped", null).Str("reason", "scenario finished").Write();
            return 0;
        }

        static int LogFill(string[] args)
        {
            if (args.Length != 3) return Agent.Fail("usage: logfill <path> <lines>");
            Log.Path = args[1];
            string filler = new string('x', 150);
            for (int i = 0; i < int.Parse(args[2]); i++) new Entry("stopped", null).Str("reason", filler).Write();
            return 0;
        }

        // Read-only look at the Wlan API: open, enumerate, query the current SSID (length only), register.
        static int WlanInfo()
        {
            uint error;
            var wlan = Native.Wlan.Open(out error);
            if (wlan == null)
            {
                Console.WriteLine("WlanOpenHandle failed: " + error);
                return 1;
            }
            using (wlan)
            {
                var interfaces = wlan.Interfaces();
                Console.WriteLine("interfaces: " + interfaces.Count);
                foreach (var iface in interfaces)
                {
                    byte[] ssid = iface.Value ? wlan.CurrentSsid(iface.Key) : null;
                    Console.WriteLine("  connected=" + iface.Value + " ifindex=" + Native.InterfaceIndex(iface.Key)
                        + " ssid_readable=" + (ssid != null) + " ssid_length=" + (ssid == null ? 0 : ssid.Length)
                        + " target=" + (Portals.PortalOf(ssid) ?? "no"));
                }
                int seen = 0;
                uint registered = wlan.Register((data, context) => { Interlocked.Increment(ref seen); });
                Console.WriteLine("WlanRegisterNotification: " + registered);
                Thread.Sleep(1500);
                Console.WriteLine("notifications in 1.5 s: " + seen);
            }
            return 0;
        }
    }
}
#endif
