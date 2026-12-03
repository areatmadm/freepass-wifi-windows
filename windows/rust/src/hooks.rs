//! Test-only entry points, compiled in only with `--features test-hooks`. A release build has
//! none of this code and none of these strings.

use std::net::Ipv4Addr;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::OnceLock;

use windows::core::GUID;

use crate::http::Failure;
use crate::log::{self, mono_ms};
use crate::portal::PORTALS;
use crate::win::{self, Change, Connectivity, Wlan};

static NO_BROWSER: AtomicBool = AtomicBool::new(false);
type Map = Vec<(String, Ipv4Addr, u16)>;

pub fn no_browser() -> bool {
    NO_BROWSER.load(Ordering::SeqCst)
}

fn map() -> Option<&'static Map> {
    static MAP: OnceLock<Option<Map>> = OnceLock::new();
    MAP.get_or_init(|| {
        let spec = std::env::var("FREEPASS_TEST_MAP").ok()?;
        let entries = spec.split(',').filter_map(|item| {
            let (host, target) = item.split_once('=')?;
            let (ip, port) = target.rsplit_once(':')?;
            let ip: Ipv4Addr = ip.parse().ok().filter(Ipv4Addr::is_loopback)?; // loopback only
            Some((host.trim().to_lowercase(), ip, port.parse().ok()?))
        });
        Some(entries.collect())
    })
    .as_ref()
}

/// Where `host` goes in a test run: `None` when no map is set (normal resolution). With a map,
/// hosts that are not in it fail, so nothing can leave the machine.
pub fn target(host: &str) -> Option<Result<(Ipv4Addr, u16), Failure>> {
    let map = map()?;
    Some(match map.iter().find(|e| e.0 == host.to_lowercase()) {
        Some(e) => Ok((e.1, e.2)),
        None => Err(Failure::Network { stage: "dns", reason: "host not in the test map".into() }),
    })
}

fn option<'a>(args: &'a [&str], name: &str) -> Option<&'a str> {
    args.iter().position(|a| *a == name).and_then(|i| args.get(i + 1)).copied()
}

fn scenario(args: &[&str]) -> i32 {
    let Some((ssid, _portal)) = args.first().and_then(|id| PORTALS.iter().find(|p| p.1 == *id)) else {
        eprintln!("error: unknown portal id");
        return 2;
    };
    if let Some(path) = option(args, "--log") {
        log::set_path(path.into());
    }
    NO_BROWSER.store(true, Ordering::SeqCst);
    // Same path as a real join: a change is queued from another thread and picked up by the loop.
    let wake = win::make_wake();
    let guid = GUID::from_u128(0x6672_6565_7061_7373_0000_0000_0000_0001);
    let ssid_bytes = ssid.as_bytes().to_vec();
    std::thread::spawn(move || win::inject(Change::Connected(guid, ssid_bytes, mono_ms())));
    win::wait(wake, 5000);
    let mut ctx = crate::agent::Ctx::new(None);
    let current = |_: &GUID| Some(ssid.as_bytes().to_vec());
    for change in win::take_changes() {
        if let Some(summary) = crate::agent::on_change(&mut ctx, change, &current, &|_| Some(0)) {
            println!("{summary}");
        }
    }
    0
}

fn wlan_info() -> i32 {
    let wlan = match Wlan::open(false) {
        Ok(wlan) => wlan,
        Err(code) => {
            println!("wlan: cannot open (error {code})");
            return 0;
        }
    };
    let interfaces = wlan.interfaces();
    println!("wlan interfaces: {}", interfaces.len());
    for guid in interfaces {
        let state = match wlan.current_ssid(&guid) {
            Some(ssid) => format!("connected, ssid is {} bytes", ssid.len()),
            None => "not connected or ssid not readable".into(),
        };
        println!("  ifindex {}: {state}", win::interface_index(&guid));
    }
    0
}

fn logfill(args: &[&str]) -> i32 {
    let (Some(path), Some(count)) = (args.first(), args.get(1).and_then(|n| n.parse::<u32>().ok())) else {
        eprintln!("usage: logfill <path> <lines>");
        return 2;
    };
    log::set_path((*path).into());
    for _ in 0..count {
        log::Entry::new("stopped", None).str("reason", Some("rotation test")).write();
    }
    0
}

fn json(text: &str) -> String {
    let mut out = String::from("\"");
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out + "\""
}

fn json_pairs<'a>(pairs: impl IntoIterator<Item = (&'a str, &'a str)>) -> String {
    let items: Vec<String> = pairs.into_iter().map(|(k, v)| format!("[{},{}]", json(k), json(v))).collect();
    format!("[{}]", items.join(","))
}

fn json_or_null(value: Option<&str>) -> String {
    value.map_or("null".into(), json)
}

/// One JSON object per file with what each reader finds, for the comparison with the Python
/// `re` versions of the Swift patterns (diff-parse.py).
fn parse(files: &[&str]) -> i32 {
    for file in files {
        let Ok(bytes) = std::fs::read(file) else { return 2 };
        let page = String::from_utf8_lossy(&bytes);
        let block = crate::text::consent_block(&page);
        let form = crate::text::hidden_form(&page)
            .map_or("null".into(), |(action, fields)| format!("[{},{}]", json(&action), json_pairs(fields.iter().map(|f| (f.0.as_str(), f.1.as_str())))));
        println!(
            "{{\"branch\":{},\"cookies\":{},\"form\":{},\"block\":{},\"pairs\":{},\"code\":{}}}",
            json_or_null(crate::text::branch_link(&page)),
            json_pairs(crate::text::script_cookies(&page)),
            form,
            json_or_null(block),
            block.map_or("null".into(), |b| json_pairs(crate::text::consent_pairs(b))),
            json_or_null(crate::text::result_code(&page)),
        );
    }
    0
}

/// Idle cost of the agent: Wlan client, notification subscription and connectivity watcher, with
/// nothing handled. Logs a `resources` event after `seconds`.
fn idle(args: &[&str]) -> i32 {
    let seconds: u64 = args.first().and_then(|s| s.parse().ok()).unwrap_or(60);
    if let Some(path) = option(args, "--log") {
        log::set_path(path.into());
    }
    let wake = win::make_wake();
    let Ok(wlan) = Wlan::open(true) else {
        eprintln!("error: cannot open the Wlan client");
        return 1;
    };
    let _watcher = crate::agent::spawn_connectivity_watcher();
    let _ = wlan.interfaces();
    let end = mono_ms() + seconds as f64 * 1000.0;
    while mono_ms() < end {
        win::wait(wake, ((end - mono_ms()).max(0.0) as u32).saturating_add(1));
        let _ = win::take_changes(); // notifications are drained and ignored
    }
    log::resources(None);
    0
}

/// The per-user mutex and stop event, exercised inside this process only (no agent is started).
fn ipc_selftest(args: &[&str]) -> i32 {
    if args.first() == Some(&"child") {
        println!("child: second acquire {}", if win::acquire_agent().is_none() { "refused" } else { "GRANTED" });
        return 0;
    }
    if win::agent_running() {
        eprintln!("error: an agent is running; not touching its mutex");
        return 1;
    }
    let held = win::acquire_agent();
    println!("acquire: {}", if held.is_some() { "ok" } else { "FAILED" });
    println!("running seen: {}", win::agent_running());
    let child = std::process::Command::new(std::env::current_exe().unwrap_or_default()).args(["ipc-selftest", "child"]).output();
    print!("{}", child.map_or("child failed
".into(), |o| String::from_utf8_lossy(&o.stdout).into_owned()));
    win::create_stop_event();
    println!("stopping before signal: {}", win::stopping());
    println!("signal_stop: {}", win::signal_stop());
    println!("stopping after signal: {}", win::stopping());
    println!("pause returns early: {}", win::pause(2000));
    0
}

/// `Some(exit code)` when the arguments are a test command.
pub fn dispatch(args: &[String]) -> Option<i32> {
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    Some(match args.first().copied()? {
        "on" | "off" | "run" => {
            eprintln!("error: disabled in the test build");
            1
        }
        "scenario" => scenario(&args[1..]),
        "wlan-info" => wlan_info(),
        "ncsi-state" => {
            println!("{}", Connectivity::new().map_or("unavailable", |c| c.state()));
            0
        }
        "logpath" => {
            println!("{}", log::path().display());
            0
        }
        "logfill" => logfill(&args[1..]),
        "parse" => parse(&args[1..]),
        "idle" => idle(&args[1..]),
        "ipc-selftest" => ipc_selftest(&args[1..]),
        _ => return None,
    })
}
