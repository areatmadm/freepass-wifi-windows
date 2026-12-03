using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace FreepassWifi
{
    // Ordered key/value list. Assign keeps the position of an existing key.
    sealed class Fields : List<KeyValuePair<string, string>>
    {
        public void Assign(string key, string value)
        {
            for (int i = 0; i < Count; i++)
            {
                if (this[i].Key == key)
                {
                    this[i] = new KeyValuePair<string, string>(key, value);
                    return;
                }
            }
            Add(new KeyValuePair<string, string>(key, value));
        }

        public string Lookup(string key)
        {
            foreach (var pair in this)
            {
                if (pair.Key == key) return pair.Value;
            }
            return null;
        }
    }

    sealed class Address
    {
        public string Scheme = "";
        public string Host = "";
        public string Path = "";
        public string Query = "";

        public Address(string url)
        {
            string rest = url;
            int separator = rest.IndexOf("://", StringComparison.Ordinal);
            if (separator >= 0 && rest.Substring(0, separator).IndexOfAny(new[] { '/', '?', '#' }) < 0)
            {
                Scheme = rest.Substring(0, separator).ToLowerInvariant();
                rest = rest.Substring(separator + 3);
                int end = rest.IndexOfAny(new[] { '/', '?', '#' });
                if (end < 0) end = rest.Length;
                Host = rest.Substring(0, end);
                rest = rest.Substring(end);
            }
            int hash = rest.IndexOf('#');
            if (hash >= 0) rest = rest.Substring(0, hash);
            int mark = rest.IndexOf('?');
            if (mark >= 0)
            {
                Query = rest.Substring(mark + 1);
                rest = rest.Substring(0, mark);
            }
            Path = rest;
        }

        public string Root { get { return Scheme + "://" + Host; } }

        public override string ToString()
        {
            return Root + Path + (Query.Length == 0 ? "" : "?" + Query);
        }
    }

    static class Text
    {
        public static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);

        public static List<string[]> Groups(string pattern, string text, RegexOptions options = RegexOptions.None)
        {
            var regex = new Regex(pattern, options | RegexOptions.CultureInvariant);
            var result = new List<string[]>();
            foreach (Match match in regex.Matches(text))
            {
                var groups = new string[match.Groups.Count - 1];
                for (int i = 1; i < match.Groups.Count; i++)
                {
                    groups[i - 1] = match.Groups[i].Success ? match.Groups[i].Value : "";
                }
                result.Add(groups);
            }
            return result;
        }

        static string QuotePlus(string text)
        {
            var output = new StringBuilder();
            foreach (byte b in Utf8.GetBytes(text))
            {
                char c = (char)b;
                if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
                    || c == '_' || c == '.' || c == '-' || c == '~')
                    output.Append(c);
                else if (c == ' ')
                    output.Append('+');
                else
                    output.Append('%').Append(b.ToString("X2"));
            }
            return output.ToString();
        }

        public static string UrlEncode(Fields fields)
        {
            return string.Join("&", fields.Select(f => QuotePlus(f.Key) + "=" + QuotePlus(f.Value)));
        }

        public static string JoinUrl(string baseUrl, string reference)
        {
            if (new Address(reference).Scheme.Length != 0) return reference;
            var origin = new Address(baseUrl);
            if (reference.StartsWith("/", StringComparison.Ordinal)) return origin.Root + reference;
            int slash = origin.Path.LastIndexOf('/');
            string directory = slash >= 0 ? origin.Path.Substring(0, slash + 1) : "/";
            return origin.Root + directory + reference;
        }

        public static bool InPortal(string url)
        {
            var target = new Address(url);
            return target.Scheme == "http"
                && string.Equals(target.Host, Portals.Host, StringComparison.OrdinalIgnoreCase)
                && target.Path.StartsWith(Portals.Path, StringComparison.Ordinal);
        }

        // Log form of a URL: ID, ip, mac and ap_mac values replaced. Whitespace is
        // percent-encoded and the length capped so that the line always fits the schema.
        public static string Masked(string url)
        {
            var target = new Address(url);
            var pairs = target.Query.Split(new[] { '&' }, StringSplitOptions.RemoveEmptyEntries).Select(pair =>
            {
                int eq = pair.IndexOf('=');
                if (eq > 0 && Portals.SecretKeys.Contains(pair.Substring(0, eq)))
                    return pair.Substring(0, eq) + "=<masked>";
                return pair;
            });
            target.Query = string.Join("&", pairs);
            string text = target.ToString();
            text = Regex.Replace(text, @"\s", m => "%" + ((int)m.Value[0]).ToString("X2"));
            return text.Length > 2000 ? text.Substring(0, 2000) : text;
        }
    }
}
