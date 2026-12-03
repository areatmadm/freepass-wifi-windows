//! JSON Lines log (spec/log-schema.json, schema version 1).

use std::collections::hash_map::RandomState;
use std::fs;
use std::hash::{BuildHasher, Hasher};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::Instant;

use crate::win;

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
const MAX_BYTES: u64 = 1024 * 1024;
const FILES: u32 = 3; // freepass-wifi.log, .1, .2

static START: OnceLock<Instant> = OnceLock::new();
static RUN: OnceLock<String> = OnceLock::new();
static PATH: OnceLock<PathBuf> = OnceLock::new();
static SINK: Mutex<Option<Sink>> = Mutex::new(None);

/// Call first thing in `main`: `mono_ms` counts from here.
pub fn start_clock() {
    START.get_or_init(Instant::now);
}

pub fn mono_ms() -> f64 {
    START.get_or_init(Instant::now).elapsed().as_secs_f64() * 1000.0
}

/// 16 hex digits from the OS-seeded hasher.
pub fn new_id() -> String {
    let mut hasher = RandomState::new().build_hasher();
    hasher.write_u128(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_nanos()));
    format!("{:016x}", hasher.finish())
}

pub fn run_id() -> &'static str {
    RUN.get_or_init(new_id)
}

pub fn path() -> &'static PathBuf {
    PATH.get_or_init(|| {
        let base = std::env::var_os("LOCALAPPDATA").map(PathBuf::from).unwrap_or_else(std::env::temp_dir);
        base.join("freepass-wifi").join("freepass-wifi.log")
    })
}

#[cfg(feature = "test-hooks")]
pub fn set_path(path: PathBuf) {
    let _ = PATH.set(path);
}

/// One event, built field by field.
pub struct Entry(String);

fn number(value: f64) -> String {
    format!("{value:.1}")
}

fn escape(out: &mut String, text: &str) {
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

impl Entry {
    pub fn new(event: &str, join: Option<&str>) -> Entry {
        let t = win::utc_now();
        let mut line = format!(
            "{{\"v\":1,\"ts\":\"{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:03}Z\",\"mono_ms\":{},\"impl\":\"rust\",\"ver\":\"{}\",\"run\":\"{}\"",
            t.year, t.month, t.day, t.hour, t.minute, t.second, t.millis, number(mono_ms()), VERSION, run_id()
        );
        if let Some(join) = join {
            line.push_str(&format!(",\"join\":\"{join}\""));
        }
        line.push_str(&format!(",\"event\":\"{event}\""));
        Entry(line)
    }

    pub fn str(mut self, name: &str, value: Option<&str>) -> Entry {
        self.0.push_str(&format!(",\"{name}\":"));
        match value {
            Some(text) => escape(&mut self.0, text),
            None => self.0.push_str("null"),
        }
        self
    }

    pub fn int(mut self, name: &str, value: u64) -> Entry {
        self.0.push_str(&format!(",\"{name}\":{value}"));
        self
    }

    pub fn num(mut self, name: &str, value: Option<f64>) -> Entry {
        let text = value.map_or("null".to_string(), number);
        self.0.push_str(&format!(",\"{name}\":{text}"));
        self
    }

    pub fn bool(mut self, name: &str, value: bool) -> Entry {
        self.0.push_str(&format!(",\"{name}\":{value}"));
        self
    }

    pub fn write(mut self) {
        self.0.push_str("}\n");
        append(&self.0);
    }
}

fn rotate(path: &Path) {
    let numbered = |n: u32| PathBuf::from(format!("{}.{n}", path.display()));
    for i in (1..FILES).rev() {
        let from = if i == 1 { path.to_path_buf() } else { numbered(i - 1) };
        let _ = fs::remove_file(numbered(i));
        let _ = fs::rename(from, numbered(i));
    }
}

/// The open log file and its size. Kept open between lines (one handle) so a line costs one write.
struct Sink {
    file: fs::File,
    size: u64,
}

/// Logging never takes the program down: every error is ignored.
pub fn append(line: &str) {
    let Ok(mut sink) = SINK.lock() else { return };
    let path = path();
    if sink.as_ref().is_some_and(|s| s.size + line.len() as u64 > MAX_BYTES) {
        *sink = None; // close before renaming
        rotate(path);
    }
    if sink.is_none() {
        if let Some(dir) = path.parent() {
            let _ = fs::create_dir_all(dir);
        }
        let size = fs::metadata(path).map_or(0, |m| m.len());
        if size + line.len() as u64 > MAX_BYTES {
            rotate(path);
        }
        let size = fs::metadata(path).map_or(0, |m| m.len());
        *sink = fs::OpenOptions::new().create(true).append(true).open(path).ok().map(|file| Sink { file, size });
    }
    if let Some(open) = sink.as_mut() {
        match open.file.write_all(line.as_bytes()) {
            Ok(()) => open.size += line.len() as u64,
            Err(_) => *sink = None,
        }
    }
}

pub fn resources(join: Option<&str>) {
    let (rss_kb, cpu_ms, handles) = win::process_stats();
    Entry::new("resources", join).int("rss_kb", rss_kb).num("cpu_ms", Some(cpu_ms)).int("handles", handles as u64).write();
}
