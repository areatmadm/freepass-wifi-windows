//! The documented KT_starbucks / KT_starbucks_Secure flow (docs/teardown.md, spec/portals.md),
//! ported from Sources/freepass-wifi.swift (macOS repository freepass-wifi/freepass-wifi-macos).
//! Nothing else is handled.

use std::cell::{Cell, RefCell};

use crate::http::{in_portal, Failure, Join, Response, Session, PROBE_URL};
use crate::log::{self, mono_ms, Entry};
use crate::text::{self, assign, join as join_url, lookup, Fields};
use crate::win;

const CONSENT_PAGE: &str = "auth_issue.php";
const WELCOME_MARK: &str = "wireless.do";
const OPEN_WAIT_MS: f64 = 30_000.0;
const RETRY_WINDOW_MS: f64 = 10_000.0;

/// (SSID, portal id). Matching is byte for byte.
pub const PORTALS: [(&str, &str); 2] = [("KT_starbucks", "kt-starbucks"), ("KT_starbucks_Secure", "kt-starbucks-secure")];

pub fn portal_for(ssid: &[u8]) -> Option<(&'static str, &'static str)> {
    PORTALS.iter().copied().find(|p| p.0.as_bytes() == ssid)
}

pub struct Outcome {
    pub ok: bool,
    pub result: &'static str,
    pub step: Option<&'static str>,
}

fn outcome(ok: bool, result: &'static str) -> Outcome {
    Outcome { ok, result, step: None }
}

fn online(reply: &Response) -> bool {
    reply.status == 200 && reply.text().contains("Success")
}

fn probe_online(ifindex: u32, join: &Join) -> bool {
    Session::new(ifindex, join).request(PROBE_URL, None, None, false, "probe").is_ok_and(|r| online(&r))
}

fn consent_fields(page: &str) -> Result<Fields, Failure> {
    let Some(block) = text::consent_block(page) else { return Err(Failure::Unrecognized("consent_fields")) };
    let mut fields = Fields::new();
    for (key, raw) in text::consent_pairs(block) {
        let value = raw.trim();
        let mut chars = value.chars();
        match (chars.next(), chars.next_back()) {
            _ if value == "device" => assign(&mut fields, key, "pc"),
            (Some(first @ ('"' | '\'')), Some(last)) if first == last && value.chars().count() > 1 => {
                assign(&mut fields, key, &value[1..value.len() - 1])
            }
            _ => return Err(Failure::Unrecognized("consent_fields")),
        }
    }
    Ok(fields)
}

fn authenticate(session: &mut Session, join: &Join, entry: &str) -> Result<Outcome, Failure> {
    let entry_page = session.request(entry, None, None, false, "entry")?.text().into_owned();
    let Some(branch) = text::branch_link(&entry_page) else { return Err(Failure::Unrecognized("branch")) };
    let branch_page = session.request(branch, None, Some(entry), false, "branch")?.text().into_owned();
    let Some((action, form)) = text::hidden_form(&branch_page) else {
        if branch_page.contains(WELCOME_MARK) {
            return Ok(outcome(true, "already authorized"));
        }
        return Err(Failure::Unrecognized("consent_page"));
    };
    let page = join_url(branch, &action);
    let consent_page = session.request(&page, Some(&form), Some(branch), false, "consent_page")?.text().into_owned();
    let consent = consent_fields(&consent_page)?;
    if lookup(&consent, "firstflag") != Some("starbucks") {
        return Err(Failure::Unrecognized("consent_fields"));
    }
    if lookup(&consent, "ssid").unwrap_or("").contains("secure") && lookup(&consent, "secure_id").unwrap_or("").is_empty() {
        return Err(Failure::Unrecognized("consent_fields"));
    }
    let consent_url = join_url(&page, CONSENT_PAGE);
    debug_assert!(in_portal(&consent_url));
    let reply = match session.request(&consent_url, Some(&consent), Some(&page), true, "consent_fields") {
        Ok(reply) => reply,
        Err(Failure::Network { .. }) => {
            // No answer to the consent request: assume it went through and wait for the network to open.
            join.auth_end.set(Some(mono_ms()));
            return Ok(outcome(true, "authorized"));
        }
        Err(other) => return Err(other),
    };
    let code = text::result_code(&reply.text()).unwrap_or("unreadable").to_string();
    join.auth_end.set(Some(mono_ms()));
    let rejected = code != "0000";
    *join.code.borrow_mut() = Some(code);
    Ok(if rejected { outcome(false, "consent rejected") } else { outcome(true, "authorized") })
}

fn await_open(ifindex: u32, join: &Join, claimed: &dyn Fn() -> bool) -> Option<f64> {
    let started = mono_ms();
    while mono_ms() - started < OPEN_WAIT_MS && claimed() {
        if probe_online(ifindex, join) {
            return Some(mono_ms() - started);
        }
        if win::pause(500) {
            break;
        }
    }
    None
}

fn attempt(ifindex: u32, join: &Join, claimed: &dyn Fn() -> bool) -> Result<Outcome, Failure> {
    let mut session = Session::new(ifindex, join);
    join.auth_start.set(Some(mono_ms()));
    let reply = session.request(PROBE_URL, None, None, false, "probe")?;
    if online(&reply) {
        return Ok(outcome(true, "already online"));
    }
    let Some(location) = reply.header("Location").first().copied() else { return Err(Failure::Unrecognized("probe")) };
    let result = authenticate(&mut session, join, &join_url(PROBE_URL, location))?;
    if !result.ok {
        return Ok(result);
    }
    match await_open(ifindex, join, claimed) {
        Some(waited) => {
            join.open_ms.set(Some(waited));
            Ok(result)
        }
        None if claimed() => Ok(outcome(false, "authorized but still offline")),
        None => Ok(outcome(false, "network changed")),
    }
}

fn open_browser() -> bool {
    #[cfg(feature = "test-hooks")]
    if crate::hooks::no_browser() {
        return true;
    }
    win::open_browser(PROBE_URL)
}

pub struct Handled {
    /// False when the connection was lost meanwhile: the caller must not mark it settled.
    pub keep: bool,
    pub summary: String,
}

/// One join, from the notification to the outcome (and the browser fallback).
pub fn handle(ssid: &str, portal: &str, notified_ms: f64, ifindex: u32, claimed: &dyn Fn() -> bool) -> Handled {
    let join = Join {
        id: log::new_id(),
        seq: Cell::new(0),
        start_ms: mono_ms(),
        attempts: Cell::new(0),
        auth_start: Cell::new(None),
        auth_end: Cell::new(None),
        open_ms: Cell::new(None),
        code: RefCell::new(None),
    };
    Entry::new("joined", Some(&join.id)).str("ssid", Some(ssid)).str("portal", Some(portal)).num("notify_mono_ms", Some(notified_ms)).write();
    let result = loop {
        join.attempts.set(join.attempts.get() + 1);
        join.auth_start.set(None);
        join.auth_end.set(None);
        join.open_ms.set(None);
        *join.code.borrow_mut() = None;
        match attempt(ifindex, &join, claimed) {
            Ok(done) => break done,
            Err(Failure::Unrecognized(step)) => break Outcome { ok: false, result: "unrecognized portal", step: Some(step) },
            Err(Failure::Network { .. }) => {
                if mono_ms() - join.start_ms < RETRY_WINDOW_MS && !win::pause(1000) {
                    continue;
                }
                break outcome(false, "network unreachable");
            }
        }
    };
    let now = mono_ms();
    let code = join.code.borrow().clone();
    let auth_ms = join.auth_start.get().zip(join.auth_end.get()).map(|(a, b)| b - a);
    let mut entry = Entry::new("outcome", Some(&join.id)).bool("ok", result.ok).str("result", Some(result.result));
    if let Some(step) = result.step {
        entry = entry.str("step", Some(step));
    }
    entry
        .str("code", code.as_deref())
        .int("attempts", join.attempts.get() as u64)
        .num("auth_ms", auth_ms)
        .num("open_ms", join.open_ms.get())
        .num("total_ms", Some(now - join.start_ms))
        .write();
    let mut summary = result.result.to_string();
    if let Some(step) = result.step {
        summary += &format!(" ({step})");
    }
    if let Some(code) = &code {
        summary += &format!(" code={code}");
    }
    let keep = claimed();
    if keep && !result.ok {
        if !probe_online(ifindex, &join) {
            let mut reason = result.result.to_string();
            if let Some(step) = result.step {
                reason += &format!(" at {step}");
            }
            if !open_browser() {
                reason = "cannot open browser".into();
            }
            Entry::new("fallback", Some(&join.id)).str("reason", Some(&reason)).write();
            summary += "; opened portal in browser";
        } else {
            summary += "; online anyway";
        }
    }
    log::resources(Some(&join.id));
    Handled { keep, summary }
}
