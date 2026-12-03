//! HTTP/1.1 written straight onto a Winsock socket bound to the Wi-Fi interface with
//! IP_UNICAST_IF. No client library: header order and the bound interface are the point.

use std::cell::{Cell, RefCell};
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream, ToSocketAddrs};
use std::os::windows::io::{FromRawSocket, RawSocket};
use std::sync::mpsc;
use std::sync::Once;
use std::time::{Duration, Instant};

use windows::Win32::Networking::WinSock::*;

use crate::log::Entry;
use crate::text::{self, assign, Address, Fields};

pub const PROBE_URL: &str = "http://captive.apple.com/hotspot-detect.html";
const PORTAL_HOST: &str = "first.wifi.olleh.com";
const PORTAL_PATH: &str = "/starbucks/";
const USER_AGENT: &str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15";
const HTTP_TIMEOUT: Duration = Duration::from_secs(8);
const LOOKUP_TIMEOUT: Duration = Duration::from_secs(4);
const MAX_RESPONSE: usize = 4 * 1024 * 1024;

pub enum Failure {
    /// The flow did not have the documented shape; the string is the log `step`.
    Unrecognized(&'static str),
    Network { stage: &'static str, reason: String },
}

fn fail<T>(stage: &'static str, reason: impl Into<String>) -> Result<T, Failure> {
    Err(Failure::Network { stage, reason: reason.into() })
}

fn describe(code: i32) -> String {
    match code {
        10061 => "connection refused".into(),
        10060 | 10035 => "timed out".into(),
        10054 => "connection reset".into(),
        10053 => "connection aborted".into(),
        10051 | 10065 => "network unreachable".into(),
        10048 | 10049 => "address unavailable".into(),
        other => format!("socket error {other}"),
    }
}

fn describe_io(error: &io::Error) -> String {
    match error.kind() {
        io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock => "timed out".into(),
        io::ErrorKind::ConnectionRefused => "connection refused".into(),
        io::ErrorKind::ConnectionReset => "connection reset".into(),
        io::ErrorKind::ConnectionAborted => "connection aborted".into(),
        _ => error.raw_os_error().map_or("i/o error".into(), describe),
    }
}

pub fn in_portal(url: &str) -> bool {
    let target = Address::new(url);
    target.scheme == "http" && target.host.eq_ignore_ascii_case(PORTAL_HOST) && target.path.starts_with(PORTAL_PATH)
}

// ---- connecting -------------------------------------------------------------------------------

fn startup() {
    static ONCE: Once = Once::new();
    ONCE.call_once(|| unsafe {
        let mut data = WSADATA::default();
        WSAStartup(0x0202, &mut data);
    });
}

fn resolve(host: &str) -> Result<Ipv4Addr, Failure> {
    let (sender, receiver) = mpsc::channel();
    let name = host.to_string();
    std::thread::spawn(move || {
        let found = (name.as_str(), 0u16).to_socket_addrs().map(|all| {
            all.filter_map(|a| match a {
                SocketAddr::V4(v4) => Some(*v4.ip()),
                _ => None,
            })
            .next()
        });
        let _ = sender.send(found);
    });
    match receiver.recv_timeout(LOOKUP_TIMEOUT) {
        Ok(Ok(Some(ip))) => Ok(ip),
        Ok(Ok(None)) => fail("dns", "no IPv4 address"),
        Ok(Err(_)) => fail("dns", "lookup failed"),
        Err(_) => fail("dns", "lookup timed out"),
    }
}

/// Bound, connected stream. `bind` false is only used for loopback in the test build.
fn connect_bound(ip: Ipv4Addr, port: u16, ifindex: u32, bind: bool) -> Result<TcpStream, Failure> {
    startup();
    unsafe {
        let Ok(sock) = socket(AF_INET.0 as i32, SOCK_STREAM, IPPROTO_TCP.0) else {
            return fail("connect", describe(WSAGetLastError().0));
        };
        let result = (|| {
            if bind {
                // IP_UNICAST_IF takes the interface index in network byte order (IPv4).
                if setsockopt(sock, IPPROTO_IP.0, IP_UNICAST_IF, Some(&ifindex.to_be().to_ne_bytes())) != 0 {
                    return Err(describe(WSAGetLastError().0));
                }
            }
            let mut nonblocking = 1u32;
            ioctlsocket(sock, FIONBIO, &mut nonblocking);
            let mut address = SOCKADDR_IN { sin_family: AF_INET, sin_port: port.to_be(), ..Default::default() };
            address.sin_addr.S_un.S_addr = u32::from_ne_bytes(ip.octets());
            if connect(sock, (&address as *const SOCKADDR_IN).cast(), size_of::<SOCKADDR_IN>() as i32) != 0 {
                if WSAGetLastError() != WSAEWOULDBLOCK {
                    return Err(describe(WSAGetLastError().0));
                }
                let mut writable = FD_SET { fd_count: 1, ..Default::default() };
                writable.fd_array[0] = sock;
                let mut failed = writable;
                let wait = TIMEVAL { tv_sec: HTTP_TIMEOUT.as_secs() as i32, tv_usec: 0 };
                match select(0, None, Some(&mut writable), Some(&mut failed), Some(&wait)) {
                    0 => return Err("timed out".into()),
                    n if n < 0 => return Err(describe(WSAGetLastError().0)),
                    _ => {}
                }
                let mut code = 0i32;
                let mut size = 4;
                getsockopt(sock, SOL_SOCKET, SO_ERROR, windows::core::PSTR((&mut code as *mut i32).cast()), &mut size);
                if code != 0 {
                    return Err(describe(code));
                }
            }
            nonblocking = 0;
            ioctlsocket(sock, FIONBIO, &mut nonblocking);
            Ok(())
        })();
        match result {
            Ok(()) => {
                let stream = TcpStream::from_raw_socket(sock.0 as RawSocket);
                let _ = stream.set_read_timeout(Some(HTTP_TIMEOUT));
                let _ = stream.set_write_timeout(Some(HTTP_TIMEOUT));
                Ok(stream)
            }
            Err(reason) => {
                closesocket(sock);
                fail("connect", reason)
            }
        }
    }
}

// ---- responses --------------------------------------------------------------------------------

#[derive(Default)]
pub struct Response {
    pub status: u16,
    pub headers: Fields,
    pub body: Vec<u8>,
}

impl Response {
    pub fn header(&self, name: &str) -> Vec<&str> {
        self.headers.iter().filter(|h| h.0.eq_ignore_ascii_case(name)).map(|h| h.1.as_str()).collect()
    }

    pub fn text(&self) -> std::borrow::Cow<'_, str> {
        String::from_utf8_lossy(&self.body)
    }
}

struct Reader {
    stream: TcpStream,
    buffer: Vec<u8>,
    closed: bool,
    first_byte: Option<Instant>,
}

impl Reader {
    fn fill(&mut self) -> Result<(), Failure> {
        let mut chunk = [0u8; 16384];
        match self.stream.read(&mut chunk) {
            Ok(count) => {
                if count > 0 && self.first_byte.is_none() {
                    self.first_byte = Some(Instant::now());
                }
                self.closed = count == 0;
                self.buffer.extend_from_slice(&chunk[..count]);
                if self.buffer.len() > MAX_RESPONSE {
                    return fail("receive", "response too large");
                }
                Ok(())
            }
            Err(error) => fail("receive", describe_io(&error)),
        }
    }

    fn line(&mut self) -> Result<String, Failure> {
        loop {
            if let Some(at) = self.buffer.iter().position(|&b| b == b'\n') {
                let mut raw: Vec<u8> = self.buffer.drain(..=at).collect();
                raw.pop();
                if raw.last() == Some(&b'\r') {
                    raw.pop();
                }
                return Ok(String::from_utf8_lossy(&raw).into_owned());
            }
            if self.closed {
                return fail("receive", "incomplete read");
            }
            self.fill()?;
        }
    }

    fn take(&mut self, count: usize) -> Result<Vec<u8>, Failure> {
        while self.buffer.len() < count {
            if self.closed {
                return fail("receive", "incomplete read");
            }
            self.fill()?;
        }
        Ok(self.buffer.drain(..count).collect())
    }

    fn response(&mut self) -> Result<Response, Failure> {
        let mut response = Response::default();
        let status_line = self.line()?;
        let mut parts = status_line.split(' ').filter(|p| !p.is_empty());
        match (parts.next(), parts.next().and_then(|s| s.parse::<u16>().ok())) {
            (Some(version), Some(status)) if version.starts_with("HTTP/") => response.status = status,
            _ => return fail("receive", "bad status line"),
        }
        loop {
            let header = self.line()?;
            if header.is_empty() {
                break;
            }
            if let Some((name, value)) = header.split_once(':') {
                response.headers.push((name.to_string(), value.trim().to_string()));
            }
        }
        if response.header("Transfer-Encoding").iter().any(|v| v.to_lowercase().contains("chunked")) {
            loop {
                let line = self.line()?;
                let size = line.split(';').next().unwrap_or("").trim();
                let Ok(size) = usize::from_str_radix(size, 16) else { return fail("receive", "incomplete read") };
                if size == 0 {
                    break;
                }
                response.body.extend(self.take(size)?);
                self.line()?;
            }
        } else if let Some(length) = response.header("Content-Length").first().and_then(|v| v.parse::<usize>().ok()) {
            if length > MAX_RESPONSE {
                return fail("receive", "response too large");
            }
            response.body = self.take(length)?;
        } else {
            while !self.closed {
                self.fill()?;
            }
            response.body = std::mem::take(&mut self.buffer);
        }
        Ok(response)
    }
}

// ---- session ------------------------------------------------------------------------------------

/// One Wi-Fi join: its id and the request counter, which runs across retry attempts.
pub struct Join {
    pub id: String,
    pub seq: Cell<u32>,
    pub start_ms: f64,
    pub attempts: Cell<u32>,
    pub auth_start: Cell<Option<f64>>,
    pub auth_end: Cell<Option<f64>>,
    pub open_ms: Cell<Option<f64>>,
    pub code: RefCell<Option<String>>,
}

pub struct Session<'a> {
    ifindex: u32,
    join: &'a Join,
    cookies: Fields,
}

impl<'a> Session<'a> {
    pub fn new(ifindex: u32, join: &'a Join) -> Session<'a> {
        Session { ifindex, join, cookies: Fields::new() }
    }

    /// `step` names the flow object this request fetches; it is what an `Unrecognized` carries
    /// when the address is not one we may send to.
    pub fn request(&mut self, url: &str, data: Option<&Fields>, referer: Option<&str>, scripted: bool, step: &'static str) -> Result<Response, Failure> {
        let target = Address::new(url);
        if target.scheme != "http" || (data.is_some() && !in_portal(url)) {
            return Err(Failure::Unrecognized(step));
        }
        let on_portal = target.host.eq_ignore_ascii_case(PORTAL_HOST);
        let mut headers: Fields = vec![
            ("User-Agent".into(), USER_AGENT.into()),
            ("Accept-Language".into(), "ko-KR,ko;q=0.9".into()),
            ("Connection".into(), "close".into()),
        ];
        if let Some(referer) = referer {
            headers.push(("Referer".into(), referer.into()));
        }
        if on_portal && !self.cookies.is_empty() {
            let cookie: Vec<String> = self.cookies.iter().map(|(k, v)| format!("{k}={v}")).collect();
            headers.push(("Cookie".into(), cookie.join("; ")));
        }
        if data.is_some() {
            headers.push(("Content-Type".into(), "application/x-www-form-urlencoded".into()));
        }
        if scripted {
            assign(&mut headers, "Content-Type", "application/x-www-form-urlencoded; charset=UTF-8");
            headers.push(("Origin".into(), target.root()));
            headers.push(("X-Requested-With".into(), "XMLHttpRequest".into()));
            headers.push(("Accept".into(), "*/*".into()));
        }
        let method = if data.is_none() { "GET" } else { "POST" };
        let path = format!("{}{}{}", if target.path.is_empty() { "/" } else { &target.path }, if target.query.is_empty() { "" } else { "?" }, target.query);
        let body = data.map(text::urlencode);
        let mut message = format!("{method} {path} HTTP/1.1\r\nHost: {}\r\nAccept-Encoding: identity\r\n", target.host);
        if let Some(body) = &body {
            message += &format!("Content-Length: {}\r\n", body.len());
        }
        for (key, value) in &headers {
            message += &format!("{key}: {value}\r\n");
        }
        message += "\r\n";
        message += body.as_deref().unwrap_or("");

        let seq = self.join.seq.get() + 1;
        self.join.seq.set(seq);
        let started = Instant::now();
        let ms = |t: Instant| t.duration_since(started).as_secs_f64() * 1000.0;
        let mut stamps = (0.0, 0.0, 0.0); // dns done, connect done, request sent
        let result = (|| {
            let (ip, port, bind) = destination(&target.host)?;
            stamps.0 = ms(Instant::now());
            let stream = connect_bound(ip, port, self.ifindex, bind)?;
            stamps.1 = ms(Instant::now());
            let mut reader = Reader { stream, buffer: Vec::new(), closed: false, first_byte: None };
            if let Err(error) = reader.stream.write_all(message.as_bytes()) {
                return fail("send", describe_io(&error));
            }
            stamps.2 = ms(Instant::now());
            let response = reader.response()?;
            Ok((response, reader.first_byte.map(ms)))
        })();
        let masked = text::masked(url);
        let (response, first_byte) = match result {
            Ok(done) => done,
            Err(Failure::Network { stage, reason }) => {
                Entry::new("request_failed", Some(&self.join.id))
                    .int("seq", seq as u64)
                    .str("method", Some(method))
                    .str("url", Some(&masked))
                    .str("stage", Some(stage))
                    .str("reason", Some(&reason))
                    .write();
                return Err(Failure::Network { stage, reason });
            }
            Err(other) => return Err(other),
        };
        if on_portal {
            for line in response.header("Set-Cookie") {
                let pair = line.split(';').next().unwrap_or("");
                let (key, value) = pair.split_once('=').unwrap_or((pair, ""));
                assign(&mut self.cookies, key.trim(), value.trim());
            }
            for (key, value) in text::script_cookies(&response.text()) {
                assign(&mut self.cookies, key, value);
            }
        }
        let total = ms(Instant::now());
        Entry::new("request", Some(&self.join.id))
            .int("seq", seq as u64)
            .str("method", Some(method))
            .str("url", Some(&masked))
            .int("status", response.status as u64)
            .int("bytes", response.body.len() as u64)
            .num("dns_ms", Some(stamps.0))
            .num("connect_ms", Some(stamps.1 - stamps.0))
            .num("ttfb_ms", Some(first_byte.unwrap_or(total) - stamps.2))
            .num("total_ms", Some(total))
            .write();
        Ok(response)
    }
}

/// Address to connect to, and whether to bind it to the Wi-Fi interface.
fn destination(host: &str) -> Result<(Ipv4Addr, u16, bool), Failure> {
    #[cfg(feature = "test-hooks")]
    if let Some(mapped) = crate::hooks::target(host) {
        return mapped.map(|(ip, port)| (ip, port, !ip.is_loopback()));
    }
    Ok((resolve(host)?, 80, true))
}
