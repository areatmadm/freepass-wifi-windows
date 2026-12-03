using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;

namespace FreepassWifi
{
    static class Clock
    {
        static readonly Stopwatch watch = Stopwatch.StartNew();
        public static double Ms { get { return watch.Elapsed.TotalMilliseconds; } }
    }

    static class Ids
    {
        public static string New()
        {
            var bytes = new byte[8];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
            return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }
    }

    // One JSON Lines event, built field by field (spec/log-schema.json).
    sealed class Entry
    {
        readonly StringBuilder json = new StringBuilder();

        public Entry(string ev, string join)
        {
            json.Append("{\"v\":1,\"ts\":\"")
                .Append(DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture))
                .Append("\",\"mono_ms\":").Append(Number(Clock.Ms))
                .Append(",\"impl\":\"csharp\",\"ver\":\"").Append(Portals.Version)
                .Append("\",\"run\":\"").Append(Log.Run).Append('"');
            if (join != null) json.Append(",\"join\":\"").Append(join).Append('"');
            json.Append(",\"event\":\"").Append(ev).Append('"');
        }

        static string Number(double value)
        {
            return Math.Round(value, 1).ToString("0.0", CultureInfo.InvariantCulture);
        }

        static void Escape(StringBuilder to, string text)
        {
            to.Append('"');
            foreach (char c in text)
            {
                if (c == '"') to.Append("\\\"");
                else if (c == '\\') to.Append("\\\\");
                else if (c == '\n') to.Append("\\n");
                else if (c == '\r') to.Append("\\r");
                else if (c == '\t') to.Append("\\t");
                else if (c < 0x20) to.Append("\\u").Append(((int)c).ToString("x4"));
                else to.Append(c);
            }
            to.Append('"');
        }

        public Entry Str(string name, string value)
        {
            json.Append(",\"").Append(name).Append("\":");
            if (value == null) json.Append("null"); else Escape(json, value);
            return this;
        }

        public Entry Int(string name, long value)
        {
            json.Append(",\"").Append(name).Append("\":").Append(value.ToString(CultureInfo.InvariantCulture));
            return this;
        }

        public Entry Num(string name, double? value)
        {
            json.Append(",\"").Append(name).Append("\":").Append(value.HasValue ? Number(value.Value) : "null");
            return this;
        }

        public Entry Bool(string name, bool value)
        {
            json.Append(",\"").Append(name).Append("\":").Append(value ? "true" : "false");
            return this;
        }

        public void Write()
        {
            json.Append('}');
            Log.Append(json.ToString());
        }
    }

    static class Log
    {
        public const long MaxBytes = 1024 * 1024;
        public const int Files = 3; // freepass-wifi.log, .1, .2
        public static readonly string Run = Ids.New();
        public static string Path = DefaultPath();
        static readonly object gate = new object();

        public static string DefaultPath()
        {
            string baseDir = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (string.IsNullOrEmpty(baseDir)) baseDir = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return System.IO.Path.Combine(baseDir, "freepass-wifi", "freepass-wifi.log");
        }

        static void Rotate()
        {
            for (int i = Files - 1; i >= 1; i--)
            {
                string from = i == 1 ? Path : Path + "." + (i - 1);
                string to = Path + "." + i;
                if (File.Exists(to)) File.Delete(to);
                if (File.Exists(from)) File.Move(from, to);
            }
        }

        // The log file stays open between lines (one handle), so a line costs one write. Unbuffered
        // (bufferSize 1): each line reaches the OS before Append returns, as with open-write-close.
        static FileStream sink;
        static string sinkPath;

        static void CloseSink()
        {
            try { if (sink != null) sink.Dispose(); }
            catch (Exception) { }
            sink = null;
            sinkPath = null;
        }

        // Logging never takes the program down.
        public static void Append(string line)
        {
            lock (gate)
            {
                try
                {
                    if (sink != null && sinkPath != Path) CloseSink();
                    if (sink == null)
                    {
                        Directory.CreateDirectory(System.IO.Path.GetDirectoryName(Path));
                        var info = new FileInfo(Path);
                        if (info.Exists && info.Length >= MaxBytes) Rotate();
                        sink = new FileStream(Path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete, 1);
                        sinkPath = Path;
                    }
                    else if (sink.Length >= MaxBytes)
                    {
                        CloseSink(); // close before renaming
                        Rotate();
                        sink = new FileStream(Path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete, 1);
                        sinkPath = Path;
                    }
                    var bytes = Text.Utf8.GetBytes(line + "\n");
                    sink.Write(bytes, 0, bytes.Length);
                }
                catch (Exception)
                {
                    CloseSink();
                }
            }
        }

        public static void Resources(string join)
        {
            try
            {
                using (var self = Process.GetCurrentProcess())
                {
                    new Entry("resources", join)
                        .Int("rss_kb", self.WorkingSet64 / 1024)
                        .Num("cpu_ms", self.TotalProcessorTime.TotalMilliseconds)
                        .Int("handles", self.HandleCount)
                        .Write();
                }
            }
            catch (Exception)
            {
            }
        }
    }
}
