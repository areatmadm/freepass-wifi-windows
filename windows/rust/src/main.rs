//! freepass-wifi for Windows: sends the KT_starbucks captive portal consent request on each join.

mod agent;
mod http;
mod log;
mod portal;
mod text;
mod win;

#[cfg(feature = "test-hooks")]
mod hooks;

use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const USAGE: &str = "usage: freepass-wifi {on,off,status}

  on      start sending the portal consent on each join
  off     stop sending it
  status  show whether it is on";

fn fail(message: &str) -> i32 {
    eprintln!("error: {message}");
    1
}

fn report() -> i32 {
    println!(
        "{}",
        if win::agent_running() {
            "freepass-wifi is on"
        } else if win::autostart_registered() {
            "freepass-wifi is on but not running"
        } else {
            "freepass-wifi is off"
        }
    );
    0
}

fn wait_until(limit: Duration, done: impl Fn() -> bool) -> bool {
    let start = Instant::now();
    while !done() {
        if start.elapsed() > limit {
            return false;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    true
}

fn stop_agent() -> bool {
    !win::agent_running() || (win::signal_stop() && wait_until(Duration::from_secs(10), || !win::agent_running()))
}

fn command_on() -> i32 {
    let Ok(exe) = std::env::current_exe() else { return fail("cannot find the program path") };
    if !win::set_autostart(&format!("\"{}\" run", exe.display())) {
        return fail("cannot register autostart");
    }
    if !stop_agent() {
        return fail("cannot stop the running agent");
    }
    // DETACHED_PROCESS | CREATE_NO_WINDOW
    let started = Command::new(&exe).arg("run").stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).creation_flags(0x0800_0008).spawn();
    if started.is_err() {
        return fail("cannot start the agent");
    }
    if !wait_until(Duration::from_secs(5), win::agent_running) {
        return fail("the agent did not start (see the log)");
    }
    report()
}

fn command_off() -> i32 {
    if !win::clear_autostart() {
        return fail("cannot remove autostart");
    }
    if !stop_agent() {
        return fail("cannot stop the agent");
    }
    report()
}

fn main() {
    log::start_clock();
    let args: Vec<String> = std::env::args().skip(1).collect();
    #[cfg(feature = "test-hooks")]
    if let Some(code) = hooks::dispatch(&args) {
        std::process::exit(code);
    }
    let code = match args.iter().map(String::as_str).collect::<Vec<_>>()[..] {
        ["on"] => command_on(),
        ["off"] => command_off(),
        ["status"] => report(),
        ["run"] => agent::run(),
        ["-h"] | ["--help"] => {
            println!("{USAGE}");
            0
        }
        _ => {
            eprintln!("{USAGE}");
            2
        }
    };
    std::process::exit(code);
}
