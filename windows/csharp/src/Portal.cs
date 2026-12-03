using System;
using System.Diagnostics;
using System.Text.RegularExpressions;
using System.Threading;

namespace FreepassWifi
{
    sealed class Outcome
    {
        public bool Ok;
        public string Result;
        public string Step;
        public Outcome(bool ok, string result, string step = null)
        {
            Ok = ok;
            Result = result;
            Step = step;
        }
    }

    // The documented flow only (docs/teardown.md), ported from Sources/freepass-wifi.swift.
    static class Portal
    {
        static bool Online(Response reply)
        {
            return reply.Status == 200 && reply.Text.Contains("Success");
        }

        static bool ProbeOnline(uint ifindex, JoinState join)
        {
            try
            {
                return Online(new Session(ifindex, join).Request(Portals.ProbeUrl, null, null, false, "probe"));
            }
            catch (Exception)
            {
                return false;
            }
        }

        static Tuple<string, Fields> HiddenForm(string text)
        {
            var form = Text.Groups("<form\\b([^>]*)>(.*?)</form>", text, RegexOptions.Singleline | RegexOptions.IgnoreCase);
            if (form.Count == 0) return null;
            var action = Text.Groups("action=\"([^\"]*)\"", form[0][0], RegexOptions.IgnoreCase);
            if (action.Count == 0) return null;
            var fields = new Fields();
            foreach (var input in Text.Groups("<input[^>]*name=\"([^\"]+)\"[^>]*value=\"([^\"]*)\"", form[0][1], RegexOptions.IgnoreCase))
                fields.Assign(input[0], input[1]);
            return Tuple.Create(action[0][0], fields);
        }

        static Fields ConsentFields(string text)
        {
            var block = Text.Groups("data:\\s*\\{(.*?)\\}\\s*,\\s*url:", text, RegexOptions.Singleline);
            if (block.Count == 0) throw new UnrecognizedFailure("consent_fields");
            var fields = new Fields();
            foreach (var pair in Text.Groups("'(\\w+)'\\s*:\\s*([^,\\n]+)", block[0][0]))
            {
                string value = pair[1].Trim();
                if (value == "device")
                    fields.Assign(pair[0], "pc");
                else if (value.Length > 1 && (value[0] == '"' || value[0] == '\'') && value[value.Length - 1] == value[0])
                    fields.Assign(pair[0], value.Substring(1, value.Length - 2));
                else
                    throw new UnrecognizedFailure("consent_fields");
            }
            return fields;
        }

        static Outcome Authenticate(Session session, JoinState join, string entry)
        {
            string entryPage = session.Request(entry, null, null, false, "entry").Text;
            var link = Text.Groups(Portals.BranchLink, entryPage);
            if (link.Count == 0) throw new UnrecognizedFailure("branch");
            string branch = link[0][0];
            string text = session.Request(branch, null, entry, false, "branch").Text;
            var form = HiddenForm(text);
            if (form == null)
            {
                if (text.Contains(Portals.WelcomeMark))
                {
                    join.AuthEndMs = Clock.Ms;
                    return new Outcome(true, "already authorized");
                }
                throw new UnrecognizedFailure("consent_page");
            }
            string page = Text.JoinUrl(branch, form.Item1);
            var consent = ConsentFields(session.Request(page, form.Item2, branch, false, "consent_page").Text);
            if (consent.Lookup("firstflag") != "starbucks") throw new UnrecognizedFailure("consent_fields");
            if ((consent.Lookup("ssid") ?? "").Contains("secure") && string.IsNullOrEmpty(consent.Lookup("secure_id")))
                throw new UnrecognizedFailure("consent_fields");
            var sent = new Outcome(true, "authorized");
            Response reply;
            try
            {
                reply = session.Request(Text.JoinUrl(page, Portals.ConsentPage), consent, page, true, "consent_fields");
            }
            catch (NetworkFailure)
            {
                // No answer to the consent request: assume it went through and wait for the network to open.
                join.AuthEndMs = Clock.Ms;
                return sent;
            }
            var code = Text.Groups("\"result_cd\"\\s*:\\s*\"(\\w+)\"", reply.Text);
            join.Code = code.Count > 0 ? code[0][0] : "unreadable";
            join.AuthEndMs = Clock.Ms;
            return join.Code != "0000" ? new Outcome(false, "consent rejected") : sent;
        }

        static double? AwaitOpen(uint ifindex, JoinState join, Func<bool> claimed)
        {
            double started = Clock.Ms;
            while (Clock.Ms - started < Portals.OpenWaitMs && claimed())
            {
                if (ProbeOnline(ifindex, join)) return Clock.Ms - started;
                Thread.Sleep(500);
            }
            return null;
        }

        static Outcome Attempt(uint ifindex, JoinState join, Func<bool> claimed)
        {
            var session = new Session(ifindex, join);
            var reply = session.Request(Portals.ProbeUrl, null, null, false, "probe");
            if (Online(reply)) return new Outcome(true, "already online");
            var location = reply.Header("Location");
            if (location.Count == 0) throw new UnrecognizedFailure("probe");
            var outcome = Authenticate(session, join, Text.JoinUrl(Portals.ProbeUrl, location[0]));
            if (!outcome.Ok) return outcome;
            double? waited = AwaitOpen(ifindex, join, claimed);
            if (waited == null)
                return claimed() ? new Outcome(false, "authorized but still offline") : new Outcome(false, "network changed");
            join.OpenMs = waited;
            return outcome;
        }

        static void OpenBrowser()
        {
#if TEST
            if (TestHooks.NoBrowser) return;
#endif
            Process.Start(new ProcessStartInfo(Portals.ProbeUrl) { UseShellExecute = true }).Dispose();
        }

        // One join, from the notification to the outcome. Returns false when the connection
        // was lost meanwhile (the caller then does not mark it settled).
        public static bool Handle(string ssid, string portal, double notifyMs, uint ifindex, Func<bool> claimed, Action<string> echo)
        {
            var join = new JoinState { Id = Ids.New(), StartMs = Clock.Ms };
            new Entry("joined", join.Id).Str("ssid", ssid).Str("portal", portal).Num("notify_mono_ms", notifyMs).Write();
            Outcome outcome;
            while (true)
            {
                join.Attempts++;
                join.AuthEndMs = null;
                join.OpenMs = null;
                join.Code = null;
                try
                {
                    outcome = Attempt(ifindex, join, claimed);
                }
                catch (UnrecognizedFailure e)
                {
                    outcome = new Outcome(false, "unrecognized portal", e.Step);
                }
                catch (Exception)
                {
                    outcome = new Outcome(false, "network unreachable");
                    if (Clock.Ms - join.StartMs < Portals.RetryWindowMs)
                    {
                        Thread.Sleep(1000);
                        continue;
                    }
                }
                break;
            }
            double now = Clock.Ms;
            var entry = new Entry("outcome", join.Id).Bool("ok", outcome.Ok).Str("result", outcome.Result);
            if (outcome.Step != null) entry.Str("step", outcome.Step);
            entry.Str("code", join.Code).Int("attempts", join.Attempts)
                .Num("auth_ms", join.AuthEndMs - join.AuthStartMs)
                .Num("open_ms", join.OpenMs)
                .Num("total_ms", now - join.StartMs)
                .Write();
            echo(outcome.Result + (outcome.Step != null ? " (" + outcome.Step + ")" : "") + (join.Code != null ? " code=" + join.Code : "")
                + " (" + ((now - join.StartMs) / 1000).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture) + "s)");
            bool keep = claimed();
            if (keep && !outcome.Ok)
            {
                if (!ProbeOnline(ifindex, join))
                {
                    string reason = outcome.Result + (outcome.Step != null ? " at " + outcome.Step : "");
                    try
                    {
                        OpenBrowser();
                    }
                    catch (Exception)
                    {
                        reason = "cannot open browser";
                    }
                    new Entry("fallback", join.Id).Str("reason", reason).Write();
                    echo("opened portal in browser");
                }
                else
                {
                    echo("online anyway");
                }
            }
            Log.Resources(join.Id);
            return keep;
        }
    }
}
