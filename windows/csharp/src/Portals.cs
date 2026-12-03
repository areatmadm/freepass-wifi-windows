using System.Collections.Generic;

namespace FreepassWifi
{
    // Constants from spec/portals.md (same values as Sources/freepass-wifi.swift).
    static class Portals
    {
#if NET
        public const string Version = "0.1.0+net11-aot"; // build flavor in ver; netfx build logs "0.1.0"
#else
        public const string Version = "0.1.0";
#endif
        public const string ProbeUrl = "http://captive.apple.com/hotspot-detect.html";
        public const string Host = "first.wifi.olleh.com";
        public const string Path = "/starbucks/";
        public const string BranchLink = "[\"'](http://first\\.wifi\\.olleh\\.com/webauth/redirection\\w*\\.php[^\"']*)[\"']";
        public const string ConsentPage = "auth_issue.php";
        public const string WelcomeMark = "wireless.do";
        public const string UserAgent =
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            + "(KHTML, like Gecko) Version/18.0 Safari/605.1.15";
        public const int HttpTimeoutMs = 8000;
        public const int LookupTimeoutMs = 4000;
        public const double OpenWaitMs = 30000;
        public const double RetryWindowMs = 10000;
        public static readonly HashSet<string> SecretKeys = new HashSet<string> { "ID", "ip", "mac", "ap_mac" };

        // SSID bytes (exact match only) to portal id.
        public static string PortalOf(byte[] ssid)
        {
            if (ssid == null) return null;
            if (Equal(ssid, Text.Utf8.GetBytes("KT_starbucks"))) return "kt-starbucks";
            if (Equal(ssid, Text.Utf8.GetBytes("KT_starbucks_Secure"))) return "kt-starbucks-secure";
            return null;
        }

        public static string SsidOf(string portal)
        {
            if (portal == "kt-starbucks") return "KT_starbucks";
            if (portal == "kt-starbucks-secure") return "KT_starbucks_Secure";
            return null;
        }

        static bool Equal(byte[] a, byte[] b)
        {
            if (a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
            return true;
        }
    }
}
