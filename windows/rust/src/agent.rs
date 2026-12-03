//! The agent (`run`): Wlan notifications in, one `portal::handle` per matching join out.

use std::collections::HashSet;
use std::sync::mpsc;
use std::time::Duration;

use windows::core::GUID;

use crate::log::{self, mono_ms, Entry};
use crate::portal::{self, portal_for};
use crate::win::{self, Change, Connectivity, Wlan};

const NCSI_WATCH_MS: f64 = 120_000.0;
const SAMPLE_AFTER_MS: f64 = 60_000.0;

pub struct Ctx {
    /// Interfaces whose current connection was already handled, until it drops.
    settled: HashSet<u128>,
    /// Deadlines (mono_ms) for the connectivity watcher.
    ncsi: Option<mpsc::Sender<f64>>,
}

impl Ctx {
    pub fn new(ncsi: Option<mpsc::Sender<f64>>) -> Ctx {
        Ctx { settled: HashSet::new(), ncsi }
    }
}

/// Reacts to one Wlan change. `ssid_of` reads the interface's current SSID, `index_of` its IPv4
/// interface index. Returns the summary of the join it handled, if any.
pub fn on_change(ctx: &mut Ctx, change: Change, ssid_of: &dyn Fn(&GUID) -> Option<Vec<u8>>, index_of: &dyn Fn(&GUID) -> Option<u32>) -> Option<String> {
    let (guid, mut ssid, notified) = match change {
        Change::Disconnected(guid) => {
            ctx.settled.remove(&guid.to_u128());
            return None;
        }
        Change::Connected(guid, ssid, notified) => (guid, ssid, notified),
    };
    let key = guid.to_u128();
    if ssid.is_empty() {
        // The notification carried no SSID (location access off?): read it from the interface.
        ssid = ssid_of(&guid)?;
    }
    let Some((name, portal)) = portal_for(&ssid) else {
        ctx.settled.remove(&key);
        return None;
    };
    if ctx.settled.contains(&key) {
        return None;
    }
    let ifindex = index_of(&guid)?;
    if let Some(watcher) = &ctx.ncsi {
        let _ = watcher.send(mono_ms() + NCSI_WATCH_MS);
    }
    let claimed = || !win::stopping() && ssid_of(&guid).as_deref() == Some(&ssid[..]);
    let done = portal::handle(name, portal, notified, ifindex, &claimed);
    if done.keep {
        ctx.settled.insert(key);
    }
    Some(done.summary)
}

/// Logs `ncsi` events while a join is being watched.
pub fn spawn_connectivity_watcher() -> Option<mpsc::Sender<f64>> {
    let (sender, receiver) = mpsc::channel::<f64>();
    std::thread::Builder::new()
        .name("ncsi".into())
        .stack_size(128 * 1024)
        .spawn(move || {
            let Some(connectivity) = Connectivity::new() else { return };
            while let Ok(mut deadline) = receiver.recv() {
                let mut last = connectivity.state();
                while mono_ms() < deadline {
                    match receiver.recv_timeout(Duration::from_millis(250)) {
                        Ok(next) => {
                            deadline = next;
                            last = connectivity.state();
                        }
                        Err(mpsc::RecvTimeoutError::Timeout) => {}
                        Err(mpsc::RecvTimeoutError::Disconnected) => return,
                    }
                    let state = connectivity.state();
                    if state != last {
                        Entry::new("ncsi", None).str("state", Some(state)).write();
                        last = state;
                    }
                }
            }
        })
        .ok()?;
    Some(sender)
}

fn stopped(reason: &str) {
    Entry::new("stopped", None).str("reason", Some(reason)).write();
}

pub fn run() -> i32 {
    let Some(_agent) = win::acquire_agent() else { return 0 }; // another agent runs for this user
    win::detach_console();
    win::create_stop_event();
    Entry::new("started", None).str("os_build", Some(&win::os_build())).write();
    let wake = win::make_wake();
    let wlan = match Wlan::open(true) {
        Ok(wlan) => wlan,
        Err(code) => {
            stopped(&format!("cannot open the Wlan client (error {code})"));
            return 1;
        }
    };
    let mut ctx = Ctx::new(spawn_connectivity_watcher());
    let ssid_of = |guid: &GUID| wlan.current_ssid(guid);
    let index_of = |guid: &GUID| Some(win::interface_index(guid)).filter(|&i| i != 0);
    // Already connected when the agent starts.
    let mut pending: Vec<Change> = wlan.interfaces().into_iter().filter_map(|g| ssid_of(&g).map(|s| Change::Connected(g, s, mono_ms()))).collect();
    let mut sampled = false;
    while !win::stopping() {
        pending.extend(win::take_changes());
        for change in std::mem::take(&mut pending) {
            if win::stopping() {
                break;
            }
            on_change(&mut ctx, change, &ssid_of, &index_of);
        }
        if !sampled && mono_ms() >= SAMPLE_AFTER_MS {
            log::resources(None);
            sampled = true;
        }
        let wait = if sampled { u32::MAX } else { (SAMPLE_AFTER_MS - mono_ms()).max(0.0) as u32 + 1 };
        win::wait(wake, wait);
    }
    stopped("stop requested");
    0
}
