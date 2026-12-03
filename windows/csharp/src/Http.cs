using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Threading.Tasks;

namespace FreepassWifi
{
    // The reply was not shaped like the documented flow; step names where (spec/portals.md).
    sealed class UnrecognizedFailure : Exception
    {
        public readonly string Step;
        public UnrecognizedFailure(string step) : base(step) { Step = step; }
    }

    sealed class NetworkFailure : Exception
    {
        public readonly string Stage;
        public NetworkFailure(string stage, string reason) : base(reason) { Stage = stage; }
    }

    sealed class Response
    {
        public int Status;
        public Fields Headers = new Fields();
        public byte[] Body = new byte[0];

        public List<string> Header(string name)
        {
            var found = new List<string>();
            foreach (var pair in Headers)
            {
                if (string.Equals(pair.Key, name, StringComparison.OrdinalIgnoreCase)) found.Add(pair.Value);
            }
            return found;
        }

        public string Text { get { return FreepassWifi.Text.Utf8.GetString(Body); } }
    }

    // Buffered reader over a connected socket; mirrors receive() in the Swift source.
    sealed class Reader
    {
        readonly Socket socket;
        byte[] buffer = new byte[0];
        bool closed;
        public double? FirstByteMs;
        readonly Stopwatch clock;

        public Reader(Socket socket, Stopwatch clock)
        {
            this.socket = socket;
            this.clock = clock;
        }

        void Fill()
        {
            var chunk = new byte[65536];
            int count;
            try
            {
                count = socket.Receive(chunk);
            }
            catch (SocketException e)
            {
                throw new NetworkFailure("receive", e.SocketErrorCode == SocketError.TimedOut ? "timed out" : e.SocketErrorCode.ToString());
            }
            if (count > 0 && FirstByteMs == null) FirstByteMs = clock.Elapsed.TotalMilliseconds;
            closed = count == 0;
            var grown = new byte[buffer.Length + count];
            Buffer.BlockCopy(buffer, 0, grown, 0, buffer.Length);
            Buffer.BlockCopy(chunk, 0, grown, buffer.Length, count);
            buffer = grown;
        }

        byte[] Take(int count)
        {
            while (buffer.Length < count)
            {
                if (closed) throw new NetworkFailure("receive", "IncompleteRead");
                Fill();
            }
            var taken = new byte[count];
            Buffer.BlockCopy(buffer, 0, taken, 0, count);
            var rest = new byte[buffer.Length - count];
            Buffer.BlockCopy(buffer, count, rest, 0, rest.Length);
            buffer = rest;
            return taken;
        }

        public string Line()
        {
            while (true)
            {
                int index = Array.IndexOf(buffer, (byte)'\n');
                if (index >= 0)
                {
                    int length = index > 0 && buffer[index - 1] == (byte)'\r' ? index - 1 : index;
                    string line = Text.Utf8.GetString(buffer, 0, length);
                    Take(index + 1);
                    return line;
                }
                if (closed) throw new NetworkFailure("receive", "IncompleteRead");
                Fill();
            }
        }

        public Response Read()
        {
            var response = new Response();
            var statusLine = Line().Split(new[] { ' ' }, 3, StringSplitOptions.RemoveEmptyEntries);
            int status;
            if (statusLine.Length < 2 || !statusLine[0].StartsWith("HTTP/", StringComparison.Ordinal)
                || !int.TryParse(statusLine[1], System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out status))
                throw new NetworkFailure("receive", "BadStatusLine");
            response.Status = status;
            while (true)
            {
                string header = Line();
                if (header.Length == 0) break;
                int colon = header.IndexOf(':');
                if (colon < 0) continue;
                response.Headers.Add(new KeyValuePair<string, string>(header.Substring(0, colon), header.Substring(colon + 1).Trim(' ', '\t')));
            }
            var body = new System.IO.MemoryStream();
            bool chunked = false;
            foreach (string value in response.Header("Transfer-Encoding"))
            {
                if (value.ToLowerInvariant().Contains("chunked")) chunked = true;
            }
            int length;
            var lengths = response.Header("Content-Length");
            if (chunked)
            {
                while (true)
                {
                    string field = Line().Split(';')[0].Trim();
                    int size;
                    if (!int.TryParse(field, System.Globalization.NumberStyles.AllowHexSpecifier, System.Globalization.CultureInfo.InvariantCulture, out size) || size < 0)
                        throw new NetworkFailure("receive", "IncompleteRead");
                    if (size == 0) break;
                    var piece = Take(size);
                    body.Write(piece, 0, piece.Length);
                    Line();
                }
            }
            else if (lengths.Count > 0 && int.TryParse(lengths[0], System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out length))
            {
                var piece = Take(length);
                body.Write(piece, 0, piece.Length);
            }
            else
            {
                while (!closed) Fill();
                body.Write(buffer, 0, buffer.Length);
            }
            response.Body = body.ToArray();
            return response;
        }
    }

    // State shared by every request of one join: sequence numbers, first request time.
    sealed class JoinState
    {
        public string Id;
        public double StartMs;
        public int Seq;
        public double? AuthStartMs;
        public double? AuthEndMs;
        public double? OpenMs;
        public string Code;
        public int Attempts;
    }

    // One attempt: connections, cookies and the request layout of Session.request in the Swift source.
    sealed class Session
    {
        readonly uint ifindex;
        readonly JoinState join;
        readonly Fields cookies = new Fields();

        public Session(uint ifindex, JoinState join)
        {
            this.ifindex = ifindex;
            this.join = join;
        }

        static IPEndPoint Resolve(string host, out bool loopbackTest)
        {
            loopbackTest = false;
#if TEST
            var mapped = TestHooks.Map(host);
            if (mapped != null)
            {
                loopbackTest = true;
                return mapped;
            }
#endif
            var task = Task.Run(() => Dns.GetHostAddresses(host));
            try
            {
                if (!task.Wait(Portals.LookupTimeoutMs)) throw new NetworkFailure("dns", "lookup timed out");
            }
            catch (AggregateException e)
            {
                var socketError = e.InnerException as SocketException;
                throw new NetworkFailure("dns", "lookup failed: " + (socketError != null ? socketError.SocketErrorCode.ToString() : e.InnerException.GetType().Name));
            }
            foreach (var address in task.Result)
            {
                if (address.AddressFamily == AddressFamily.InterNetwork) return new IPEndPoint(address, 80);
            }
            throw new NetworkFailure("dns", "no IPv4 address");
        }

        // IP_UNICAST_IF is option 31; the interface index goes in network byte order.
        const SocketOptionName UnicastIf = (SocketOptionName)31;

        Socket Connect(IPEndPoint endpoint, bool loopbackTest)
        {
            var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp);
            try
            {
                if (!loopbackTest)
                {
                    if (ifindex == 0) throw new NetworkFailure("connect", "no interface index");
                    try
                    {
                        socket.SetSocketOption(SocketOptionLevel.IP, UnicastIf, IPAddress.HostToNetworkOrder((int)ifindex));
                    }
                    catch (SocketException e)
                    {
                        throw new NetworkFailure("connect", "cannot bind interface: " + e.SocketErrorCode);
                    }
                }
                socket.SendTimeout = Portals.HttpTimeoutMs;
                socket.ReceiveTimeout = Portals.HttpTimeoutMs;
                var pending = socket.BeginConnect(endpoint, null, null);
                if (!pending.AsyncWaitHandle.WaitOne(Portals.HttpTimeoutMs)) throw new NetworkFailure("connect", "timed out");
                try
                {
                    socket.EndConnect(pending);
                }
                catch (SocketException e)
                {
                    throw new NetworkFailure("connect", e.SocketErrorCode.ToString());
                }
                return socket;
            }
            catch (Exception)
            {
                socket.Close();
                throw;
            }
        }

        public Response Request(string url, Fields data, string referer, bool scripted, string step)
        {
            var target = new Address(url);
            if (target.Scheme != "http" || (data != null && !Text.InPortal(url))) throw new UnrecognizedFailure(step);
            bool onPortal = string.Equals(target.Host, Portals.Host, StringComparison.OrdinalIgnoreCase);
            var headers = new Fields
            {
                new KeyValuePair<string, string>("User-Agent", Portals.UserAgent),
                new KeyValuePair<string, string>("Accept-Language", "ko-KR,ko;q=0.9"),
                new KeyValuePair<string, string>("Connection", "close"),
            };
            if (referer != null) headers.Add(new KeyValuePair<string, string>("Referer", referer));
            if (onPortal && cookies.Count > 0)
            {
                var pairs = new List<string>();
                foreach (var cookie in cookies) pairs.Add(cookie.Key + "=" + cookie.Value);
                headers.Add(new KeyValuePair<string, string>("Cookie", string.Join("; ", pairs)));
            }
            if (data != null) headers.Add(new KeyValuePair<string, string>("Content-Type", "application/x-www-form-urlencoded"));
            if (scripted)
            {
                headers.Assign("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8");
                headers.Add(new KeyValuePair<string, string>("Origin", target.Root));
                headers.Add(new KeyValuePair<string, string>("X-Requested-With", "XMLHttpRequest"));
                headers.Add(new KeyValuePair<string, string>("Accept", "*/*"));
            }
            string method = data == null ? "GET" : "POST";
            string path = (target.Path.Length == 0 ? "/" : target.Path) + (target.Query.Length == 0 ? "" : "?" + target.Query);
            string body = data == null ? null : Text.UrlEncode(data);
            var lines = new List<string> { method + " " + path + " HTTP/1.1", "Host: " + target.Host, "Accept-Encoding: identity" };
            if (body != null) lines.Add("Content-Length: " + Text.Utf8.GetByteCount(body));
            foreach (var header in headers) lines.Add(header.Key + ": " + header.Value);
            var message = Text.Utf8.GetBytes(string.Join("\r\n", lines) + "\r\n\r\n" + (body ?? ""));

            int seq = ++join.Seq;
            string logged = Text.Masked(url);
            var clock = Stopwatch.StartNew();
            if (join.AuthStartMs == null) join.AuthStartMs = Clock.Ms;
            string stage = "dns";
            double dns = 0, connect = 0;
            try
            {
                bool loopbackTest;
                var endpoint = Resolve(target.Host, out loopbackTest);
                dns = clock.Elapsed.TotalMilliseconds;
                stage = "connect";
                using (var socket = Connect(endpoint, loopbackTest))
                {
                    connect = clock.Elapsed.TotalMilliseconds - dns;
                    stage = "send";
                    double sent = clock.Elapsed.TotalMilliseconds;
                    try
                    {
                        socket.Send(message);
                    }
                    catch (SocketException e)
                    {
                        throw new NetworkFailure("send", e.SocketErrorCode.ToString());
                    }
                    stage = "receive";
                    var reader = new Reader(socket, clock);
                    var response = reader.Read();
                    double total = clock.Elapsed.TotalMilliseconds;
                    if (onPortal)
                    {
                        foreach (string line in response.Header("Set-Cookie"))
                        {
                            string pair = line.Split(';')[0];
                            int eq = pair.IndexOf('=');
                            cookies.Assign(
                                (eq < 0 ? pair : pair.Substring(0, eq)).Trim(' ', '\t'),
                                eq < 0 ? "" : pair.Substring(eq + 1).Trim(' ', '\t'));
                        }
                        foreach (var pair in Text.Groups("document\\.cookie\\s*=\\s*\"([^=;\"]+)=([^;\"]*)\"", response.Text))
                            cookies.Assign(pair[0], pair[1]);
                    }
                    new Entry("request", join.Id)
                        .Int("seq", seq).Str("method", method).Str("url", logged)
                        .Int("status", response.Status).Int("bytes", response.Body.Length)
                        .Num("dns_ms", dns).Num("connect_ms", connect)
                        .Num("ttfb_ms", (reader.FirstByteMs ?? total) - sent).Num("total_ms", total)
                        .Write();
                    return response;
                }
            }
            catch (NetworkFailure e)
            {
                LogFailure(seq, method, logged, e.Stage, e.Message);
                throw;
            }
            catch (UnrecognizedFailure)
            {
                throw;
            }
            catch (Exception e)
            {
                LogFailure(seq, method, logged, stage, e.GetType().Name);
                throw new NetworkFailure(stage, e.GetType().Name);
            }
        }

        void LogFailure(int seq, string method, string url, string stage, string reason)
        {
            new Entry("request_failed", join.Id)
                .Int("seq", seq).Str("method", method).Str("url", url)
                .Str("stage", stage).Str("reason", reason.Length > 200 ? reason.Substring(0, 200) : reason)
                .Write();
        }
    }
}
