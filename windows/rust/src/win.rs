//! Windows calls: Wlan notifications and queries, interface index, auto start, named mutex and
//! event, browser, NLM connectivity, process counters. Everything `unsafe` lives here.

use std::collections::VecDeque;
use std::ffi::c_void;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::Mutex;

use windows::core::{w, GUID, PCWSTR};
use windows::Win32::Foundation::{CloseHandle, FILETIME, HANDLE, WAIT_OBJECT_0};
use windows::Win32::NetworkManagement::IpHelper::{ConvertInterfaceGuidToLuid, ConvertInterfaceLuidToIndex};
use windows::Win32::NetworkManagement::Ndis::NET_LUID_LH;
use windows::Win32::NetworkManagement::WiFi::*;
use windows::Win32::Networking::NetworkListManager::{INetworkListManager, NetworkListManager};
use windows::Win32::System::Com::{CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED};
use windows::Win32::System::ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS};
use windows::Win32::System::Registry::*;
use windows::Win32::System::SystemInformation::GetSystemTime;
use windows::Win32::System::Threading::*;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

const RUN_KEY: PCWSTR = w!(r"Software\Microsoft\Windows\CurrentVersion\Run");
const RUN_VALUE: PCWSTR = w!("freepass-wifi");
const MUTEX_NAME: PCWSTR = w!(r"Local\freepass-wifi");
const STOP_NAME: PCWSTR = w!(r"Local\freepass-wifi-stop");

// Raw numbers for the few notification codes used, so the meaning is written next to them.
const ACM_CONNECTION_COMPLETE: u32 = 10;
const ACM_DISCONNECTED: u32 = 21;

pub fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(Some(0)).collect()
}

// ---- time and process counters --------------------------------------------------------------

pub struct Utc {
    pub year: u16,
    pub month: u16,
    pub day: u16,
    pub hour: u16,
    pub minute: u16,
    pub second: u16,
    pub millis: u16,
}

pub fn utc_now() -> Utc {
    let t = unsafe { GetSystemTime() };
    Utc {
        year: t.wYear,
        month: t.wMonth,
        day: t.wDay,
        hour: t.wHour,
        minute: t.wMinute,
        second: t.wSecond,
        millis: t.wMilliseconds,
    }
}

fn filetime_ms(t: &FILETIME) -> f64 {
    (((t.dwHighDateTime as u64) << 32) | t.dwLowDateTime as u64) as f64 / 10_000.0
}

/// (working set in KB, cumulative CPU ms, open handles)
pub fn process_stats() -> (u64, f64, u32) {
    unsafe {
        let me = GetCurrentProcess();
        let mut memory = PROCESS_MEMORY_COUNTERS { cb: size_of::<PROCESS_MEMORY_COUNTERS>() as u32, ..Default::default() };
        let rss = if K32GetProcessMemoryInfo(me, &mut memory, memory.cb).as_bool() { memory.WorkingSetSize as u64 / 1024 } else { 0 };
        let (mut created, mut exited, mut kernel, mut user) = Default::default();
        let cpu = match GetProcessTimes(me, &mut created, &mut exited, &mut kernel, &mut user) {
            Ok(()) => filetime_ms(&kernel) + filetime_ms(&user),
            Err(_) => 0.0,
        };
        let mut handles = 0;
        let _ = GetProcessHandleCount(me, &mut handles);
        (rss, cpu, handles)
    }
}

// ---- registry --------------------------------------------------------------------------------

/// `NNNNN.UBR` from HKLM, for the `started` event.
pub fn os_build() -> String {
    unsafe {
        let mut key = HKEY::default();
        let path = w!(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion");
        if RegOpenKeyExW(HKEY_LOCAL_MACHINE, path, None, KEY_READ, &mut key).0 != 0 {
            return "unknown".into();
        }
        let mut text = [0u16; 32];
        let mut size = (text.len() * 2) as u32;
        let ok = RegQueryValueExW(key, w!("CurrentBuildNumber"), None, None, Some(text.as_mut_ptr().cast()), Some(&mut size)).0 == 0;
        let mut ubr = 0u32;
        let mut ubr_size = 4u32;
        let has_ubr = RegQueryValueExW(key, w!("UBR"), None, None, Some((&mut ubr as *mut u32).cast()), Some(&mut ubr_size)).0 == 0;
        let _ = RegCloseKey(key);
        let build = String::from_utf16_lossy(&text[..(size as usize / 2).min(text.len())]);
        let build = build.trim_end_matches('\0');
        match (ok && !build.is_empty(), has_ubr) {
            (true, true) => format!("{build}.{ubr}"),
            (true, false) => build.to_string(),
            _ => "unknown".into(),
        }
    }
}

pub fn autostart_registered() -> bool {
    unsafe {
        let mut key = HKEY::default();
        if RegOpenKeyExW(HKEY_CURRENT_USER, RUN_KEY, None, KEY_READ, &mut key).0 != 0 {
            return false;
        }
        let found = RegQueryValueExW(key, RUN_VALUE, None, None, None, None).0 == 0;
        let _ = RegCloseKey(key);
        found
    }
}

pub fn set_autostart(command: &str) -> bool {
    unsafe {
        let mut key = HKEY::default();
        if RegOpenKeyExW(HKEY_CURRENT_USER, RUN_KEY, None, KEY_WRITE, &mut key).0 != 0 {
            return false;
        }
        let data = wide(command);
        let bytes = std::slice::from_raw_parts(data.as_ptr().cast::<u8>(), data.len() * 2);
        let ok = RegSetValueExW(key, RUN_VALUE, None, REG_SZ, Some(bytes)).0 == 0;
        let _ = RegCloseKey(key);
        ok
    }
}

pub fn clear_autostart() -> bool {
    unsafe {
        let mut key = HKEY::default();
        if RegOpenKeyExW(HKEY_CURRENT_USER, RUN_KEY, None, KEY_WRITE, &mut key).0 != 0 {
            return true; // no Run key, nothing registered
        }
        let code = RegDeleteValueW(key, RUN_VALUE).0;
        let _ = RegCloseKey(key);
        code == 0 || code == 2 // 2: ERROR_FILE_NOT_FOUND
    }
}

// ---- one agent per user: mutex and stop event --------------------------------------------------

pub fn agent_running() -> bool {
    unsafe {
        match OpenMutexW(SYNCHRONIZATION_ACCESS_RIGHTS(0x0010_0000), false, MUTEX_NAME) {
            Ok(handle) => {
                let _ = CloseHandle(handle);
                true
            }
            Err(_) => false,
        }
    }
}

/// Takes the per-user mutex. `None` when another agent holds it. The handle stays open for the
/// life of the process.
pub fn acquire_agent() -> Option<HANDLE> {
    unsafe {
        let handle = CreateMutexW(None, false, MUTEX_NAME).ok()?;
        if windows::Win32::Foundation::GetLastError().0 == 183 {
            // ERROR_ALREADY_EXISTS
            let _ = CloseHandle(handle);
            return None;
        }
        Some(handle)
    }
}

static STOP: AtomicIsize = AtomicIsize::new(0);

/// Creates the stop event (cleared) that `off` and `on` signal.
pub fn create_stop_event() {
    unsafe {
        if let Ok(event) = CreateEventW(None, true, false, STOP_NAME) {
            let _ = ResetEvent(event);
            STOP.store(event.0 as isize, Ordering::SeqCst);
        }
    }
}

pub fn signal_stop() -> bool {
    unsafe {
        match OpenEventW(EVENT_MODIFY_STATE, false, STOP_NAME) {
            Ok(event) => {
                let done = SetEvent(event).is_ok();
                let _ = CloseHandle(event);
                done
            }
            Err(_) => false,
        }
    }
}

pub fn stopping() -> bool {
    let event = STOP.load(Ordering::SeqCst);
    event != 0 && unsafe { WaitForSingleObject(HANDLE(event as *mut c_void), 0) } == WAIT_OBJECT_0
}

/// Sleeps `ms`, returning early (true) when the stop event is signalled.
pub fn pause(ms: u32) -> bool {
    let event = STOP.load(Ordering::SeqCst);
    if event == 0 {
        std::thread::sleep(std::time::Duration::from_millis(ms as u64));
        return false;
    }
    unsafe { WaitForSingleObject(HANDLE(event as *mut c_void), ms) == WAIT_OBJECT_0 }
}

// ---- Wlan --------------------------------------------------------------------------------------

pub enum Change {
    /// ACM connection-complete: interface, SSID bytes from the notification (may be empty), time received.
    Connected(GUID, Vec<u8>, f64),
    Disconnected(GUID),
}

static CHANGES: Mutex<VecDeque<Change>> = Mutex::new(VecDeque::new());
static WAKE: AtomicIsize = AtomicIsize::new(0);

pub fn take_changes() -> Vec<Change> {
    CHANGES.lock().map(|mut q| q.drain(..).collect()).unwrap_or_default()
}

unsafe extern "system" fn on_notification(data: *mut L2_NOTIFICATION_DATA, _context: *mut c_void) {
    let received = crate::log::mono_ms();
    let Some(note) = (unsafe { data.as_ref() }) else { return };
    if note.NotificationSource != WLAN_NOTIFICATION_SOURCE_ACM {
        return;
    }
    let change = match note.NotificationCode {
        ACM_CONNECTION_COMPLETE if !note.pData.is_null() && note.dwDataSize as usize >= size_of::<WLAN_CONNECTION_NOTIFICATION_DATA>() - 2 => {
            let info = unsafe { &*(note.pData as *const WLAN_CONNECTION_NOTIFICATION_DATA) };
            if info.wlanReasonCode != 0 {
                return; // the attempt failed; nothing is connected
            }
            let length = (info.dot11Ssid.uSSIDLength as usize).min(32);
            Change::Connected(note.InterfaceGuid, info.dot11Ssid.ucSSID[..length].to_vec(), received)
        }
        ACM_DISCONNECTED => Change::Disconnected(note.InterfaceGuid),
        _ => return,
    };
    if let Ok(mut queue) = CHANGES.lock() {
        queue.push_back(change);
    }
    let wake = WAKE.load(Ordering::SeqCst);
    if wake != 0 {
        let _ = unsafe { SetEvent(HANDLE(wake as *mut c_void)) };
    }
}

pub struct Wlan {
    handle: HANDLE,
}

/// Auto-reset event the notification callback sets when it queues a change.
pub fn make_wake() -> HANDLE {
    let wake = unsafe { CreateEventW(None, false, false, PCWSTR::null()) }.unwrap_or_default();
    WAKE.store(wake.0 as isize, Ordering::SeqCst);
    wake
}

/// Waits for a queued change or the stop event, at most `ms` (u32::MAX: forever).
pub fn wait(wake: HANDLE, ms: u32) {
    let stop = HANDLE(STOP.load(Ordering::SeqCst) as *mut c_void);
    unsafe {
        if stop.0.is_null() {
            WaitForSingleObject(wake, ms);
        } else {
            WaitForMultipleObjects(&[stop, wake], false, ms);
        }
    }
}

#[cfg(feature = "test-hooks")]
pub fn inject(change: Change) {
    if let Ok(mut queue) = CHANGES.lock() {
        queue.push_back(change);
    }
    let _ = unsafe { SetEvent(HANDLE(WAKE.load(Ordering::SeqCst) as *mut c_void)) };
}

impl Wlan {
    /// Opens the Wlan client and (when `notify`) subscribes to ACM notifications.
    pub fn open(notify: bool) -> Result<Wlan, u32> {
        unsafe {
            let mut negotiated = 0;
            let mut handle = HANDLE::default();
            let code = WlanOpenHandle(2, None, &mut negotiated, &mut handle);
            if code != 0 {
                return Err(code);
            }
            if notify {
                let code = WlanRegisterNotification(handle, WLAN_NOTIFICATION_SOURCE_ACM, true, Some(on_notification), None, None, None);
                if code != 0 {
                    let _ = WlanCloseHandle(handle, None);
                    return Err(code);
                }
            }
            Ok(Wlan { handle })
        }
    }

    pub fn interfaces(&self) -> Vec<GUID> {
        unsafe {
            let mut list: *mut WLAN_INTERFACE_INFO_LIST = std::ptr::null_mut();
            if WlanEnumInterfaces(self.handle, None, &mut list) != 0 || list.is_null() {
                return Vec::new();
            }
            let count = (*list).dwNumberOfItems as usize;
            let first = (*list).InterfaceInfo.as_ptr();
            let found = (0..count).map(|i| (*first.add(i)).InterfaceGuid).collect();
            WlanFreeMemory(list as *const c_void);
            found
        }
    }

    /// SSID of the current connection on `interface`; `None` when not connected or unreadable.
    pub fn current_ssid(&self, interface: &GUID) -> Option<Vec<u8>> {
        unsafe {
            let mut size = 0;
            let mut data: *mut c_void = std::ptr::null_mut();
            let code = WlanQueryInterface(self.handle, interface, wlan_intf_opcode_current_connection, None, &mut size, &mut data, None);
            if code != 0 || data.is_null() {
                return None;
            }
            let info = &*(data as *const WLAN_CONNECTION_ATTRIBUTES);
            let ssid = (info.isState == wlan_interface_state_connected).then(|| {
                let ssid = &info.wlanAssociationAttributes.dot11Ssid;
                ssid.ucSSID[..(ssid.uSSIDLength as usize).min(32)].to_vec()
            });
            WlanFreeMemory(data as *const c_void);
            ssid
        }
    }
}

/// Interface GUID to IPv4 interface index (0 when unknown).
pub fn interface_index(guid: &GUID) -> u32 {
    unsafe {
        let mut luid = NET_LUID_LH::default();
        let mut index = 0;
        if ConvertInterfaceGuidToLuid(guid, &mut luid).0 != 0 || ConvertInterfaceLuidToIndex(&luid, &mut index).0 != 0 {
            return 0;
        }
        index
    }
}

// ---- browser, connectivity, console --------------------------------------------------------------

pub fn open_browser(url: &str) -> bool {
    let target = wide(url);
    unsafe { ShellExecuteW(None, w!("open"), PCWSTR(target.as_ptr()), PCWSTR::null(), PCWSTR::null(), SW_SHOWNORMAL).0 as isize > 32 }
}

pub struct Connectivity(INetworkListManager);

impl Connectivity {
    pub fn new() -> Option<Connectivity> {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
            CoCreateInstance(&NetworkListManager, None, CLSCTX_ALL).ok().map(Connectivity)
        }
    }

    /// Internet state as Windows sees it: internet, local, subnet, disconnected.
    pub fn state(&self) -> &'static str {
        let flags = unsafe { self.0.GetConnectivity() }.map(|f| f.0).unwrap_or(0);
        if flags & 0x440 != 0 {
            "internet"
        } else if flags & 0x220 != 0 {
            "local"
        } else if flags & 0x110 != 0 {
            "subnet"
        } else {
            "disconnected"
        }
    }
}

pub fn detach_console() {
    let _ = unsafe { windows::Win32::System::Console::FreeConsole() };
}
