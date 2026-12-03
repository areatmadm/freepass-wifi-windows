using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;

namespace FreepassWifi
{
    // P/Invoke declarations and thin wrappers for the Wlan API and the interface index lookup.
    static class Native
    {
        public const uint SourceAcm = 0x8;
        public const uint AcmConnectionComplete = 10;
        public const uint AcmDisconnected = 21;
        const int OpCurrentConnection = 7;
        const uint InterfaceConnected = 1;

        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        public delegate void WlanCallback(IntPtr data, IntPtr context);

        [StructLayout(LayoutKind.Sequential)]
        public struct WlanNotification
        {
            public uint Source;
            public uint Code;
            public Guid Interface;
            public uint DataSize;
            public IntPtr Data;
        }

        [DllImport("wlanapi.dll")]
        static extern uint WlanOpenHandle(uint clientVersion, IntPtr reserved, out uint negotiated, out IntPtr handle);

        [DllImport("wlanapi.dll")]
        static extern uint WlanCloseHandle(IntPtr handle, IntPtr reserved);

        [DllImport("wlanapi.dll")]
        static extern uint WlanRegisterNotification(IntPtr handle, uint source, bool ignoreDuplicate,
            WlanCallback callback, IntPtr context, IntPtr reserved, out uint previous);

        [DllImport("wlanapi.dll")]
        static extern uint WlanEnumInterfaces(IntPtr handle, IntPtr reserved, out IntPtr list);

        [DllImport("wlanapi.dll")]
        static extern uint WlanQueryInterface(IntPtr handle, ref Guid iface, int opcode, IntPtr reserved,
            out uint size, out IntPtr data, IntPtr valueType);

        [DllImport("wlanapi.dll")]
        static extern void WlanFreeMemory(IntPtr memory);

        [DllImport("iphlpapi.dll")]
        static extern uint ConvertInterfaceGuidToLuid(ref Guid guid, out ulong luid);

        [DllImport("iphlpapi.dll")]
        static extern uint ConvertInterfaceLuidToIndex(ref ulong luid, out uint index);

        [DllImport("kernel32.dll")]
        public static extern bool FreeConsole();

        public sealed class Wlan : IDisposable
        {
            IntPtr handle;
            WlanCallback callback; // kept so the delegate is not collected while registered

            public static Wlan Open(out uint error)
            {
                uint negotiated;
                IntPtr handle;
                error = WlanOpenHandle(2, IntPtr.Zero, out negotiated, out handle);
                return error == 0 ? new Wlan { handle = handle } : null;
            }

            public uint Register(WlanCallback callback)
            {
                this.callback = callback;
                uint previous;
                return WlanRegisterNotification(handle, SourceAcm, false, callback, IntPtr.Zero, IntPtr.Zero, out previous);
            }

            // Interface GUIDs and whether each is connected right now.
            public List<KeyValuePair<Guid, bool>> Interfaces()
            {
                var result = new List<KeyValuePair<Guid, bool>>();
                IntPtr list;
                if (WlanEnumInterfaces(handle, IntPtr.Zero, out list) != 0) return result;
                try
                {
                    int count = Marshal.ReadInt32(list, 0);
                    for (int i = 0; i < count; i++)
                    {
                        // WLAN_INTERFACE_INFO: GUID (16), WCHAR[256] description (512), state (4); array starts at offset 8.
                        int offset = 8 + i * 532;
                        var bytes = new byte[16];
                        Marshal.Copy(list + offset, bytes, 0, 16);
                        uint state = (uint)Marshal.ReadInt32(list, offset + 528);
                        result.Add(new KeyValuePair<Guid, bool>(new Guid(bytes), state == InterfaceConnected));
                    }
                }
                finally
                {
                    WlanFreeMemory(list);
                }
                return result;
            }

            // SSID bytes of the current connection, or null (not connected, or the system hides it).
            public byte[] CurrentSsid(Guid iface)
            {
                uint size;
                IntPtr data;
                if (WlanQueryInterface(handle, ref iface, OpCurrentConnection, IntPtr.Zero, out size, out data, IntPtr.Zero) != 0)
                    return null;
                try
                {
                    // WLAN_CONNECTION_ATTRIBUTES: state (4), mode (4), WCHAR[256] profile (512), then the
                    // association attributes, which start with DOT11_SSID { ULONG length; UCHAR[32] }.
                    if (size < 560 || (uint)Marshal.ReadInt32(data, 0) != InterfaceConnected) return null;
                    return ReadSsid(data, 520);
                }
                finally
                {
                    WlanFreeMemory(data);
                }
            }

            public void Dispose()
            {
                if (handle != IntPtr.Zero)
                {
                    WlanCloseHandle(handle, IntPtr.Zero);
                    handle = IntPtr.Zero;
                }
            }
        }

        public static byte[] ReadSsid(IntPtr data, int offset)
        {
            int length = Marshal.ReadInt32(data, offset);
            if (length <= 0 || length > 32) return null;
            var ssid = new byte[length];
            Marshal.Copy(data + offset + 4, ssid, 0, length);
            return ssid;
        }

        public static uint InterfaceIndex(Guid iface)
        {
            ulong luid;
            uint index;
            if (ConvertInterfaceGuidToLuid(ref iface, out luid) != 0) return 0;
            return ConvertInterfaceLuidToIndex(ref luid, out index) == 0 ? index : 0;
        }
    }

    // Windows' own view of connectivity (INetworkListManager), read only, for the ncsi event.
    static class Ncsi
    {
#if !NET
        [ComImport, Guid("DCB00000-570F-4A9B-8D69-199FDBA5723B"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
        interface INetworkListManager
        {
            [PreserveSig] int GetNetworks(int flags, out IntPtr networks);
            [PreserveSig] int GetNetwork(Guid id, out IntPtr network);
            [PreserveSig] int GetNetworkConnections(out IntPtr connections);
            [PreserveSig] int GetNetworkConnection(Guid id, out IntPtr connection);
            [PreserveSig] int get_IsConnectedToInternet(out short value);
            [PreserveSig] int get_IsConnected(out short value);
            [PreserveSig] int GetConnectivity(out int connectivity);
        }
#endif

        static readonly object gate = new object();
        static string last;
        static long watchUntil;
        static Thread poller;

#if NET
        // Native AOT has no built-in COM interop ([ComImport] / Activator.CreateInstance fail), so the one
        // call needed (INetworkListManager::GetConnectivity) goes through the vtable by hand.
        [DllImport("ole32.dll")]
        static extern int CoInitializeEx(IntPtr reserved, uint options);

        [DllImport("ole32.dll")]
        static extern void CoUninitialize();

        [DllImport("ole32.dll")]
        static extern int CoCreateInstance(ref Guid clsid, IntPtr outer, uint context, ref Guid iid, out IntPtr instance);

        public static unsafe string State()
        {
            int init = CoInitializeEx(IntPtr.Zero, 0); // multithreaded apartment; S_FALSE means already initialized
            try
            {
                var clsid = new Guid("DCB00C01-570F-4A9B-8D69-199FDBA5723B");
                var iid = new Guid("DCB00000-570F-4A9B-8D69-199FDBA5723B");
                IntPtr instance;
                if (CoCreateInstance(ref clsid, IntPtr.Zero, 1 /* CLSCTX_INPROC_SERVER */, ref iid, out instance) != 0 || instance == IntPtr.Zero)
                    return null;
                try
                {
                    // vtable: IUnknown 0-2, IDispatch 3-6, then GetNetworks ... GetConnectivity (index 13).
                    var table = *(delegate* unmanaged[Stdcall]<IntPtr, int*, int>**)instance;
                    int flags;
                    if (table[13](instance, &flags) != 0) return null;
                    return Classify(flags);
                }
                finally
                {
                    ((delegate* unmanaged[Stdcall]<IntPtr, uint>)(*(IntPtr**)instance)[2])(instance);
                }
            }
            catch (Exception)
            {
                return null;
            }
            finally
            {
                if (init >= 0) CoUninitialize();
            }
        }
#else
        public static string State()
        {
            try
            {
                var type = Type.GetTypeFromCLSID(new Guid("DCB00C01-570F-4A9B-8D69-199FDBA5723B"));
                var manager = (INetworkListManager)Activator.CreateInstance(type);
                try
                {
                    int flags;
                    if (manager.GetConnectivity(out flags) != 0) return null;
                    return Classify(flags);
                }
                finally
                {
                    Marshal.ReleaseComObject(manager);
                }
            }
            catch (Exception)
            {
                return null;
            }
        }
#endif

        static string Classify(int flags)
        {
            if ((flags & (0x40 | 0x400)) != 0) return "internet";
            return (flags & 0x333) != 0 ? "local" : "disconnected";
        }

        // Poll once a second for a while and log each change. Only runs after a join, never idle.
        public static void Watch(int seconds)
        {
            lock (gate)
            {
                watchUntil = Environment.TickCount + seconds * 1000;
                if (poller != null) return;
                last = null;
                poller = new Thread(() =>
                {
                    while (true)
                    {
                        string state = State();
                        lock (gate)
                        {
                            if (state != null && state != last)
                            {
                                if (last != null) new Entry("ncsi", null).Str("state", state).Write();
                                last = state;
                            }
                            if (unchecked(Environment.TickCount - watchUntil) > 0)
                            {
                                poller = null;
                                return;
                            }
                        }
                        Thread.Sleep(1000);
                    }
                }) { IsBackground = true };
                poller.Start();
            }
        }
    }
}
