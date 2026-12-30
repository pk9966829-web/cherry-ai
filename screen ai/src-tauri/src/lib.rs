use tauri::{Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_opener::OpenerExt;
use std::io::Write;
use std::net::{TcpListener, TcpStream};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;

static ISLAND_MONITOR: Mutex<String> = Mutex::new(String::new());
static USER_EXIT: AtomicBool = AtomicBool::new(false);
const ISLAND_PORT: u16 = 47631;

fn island_size_allowed(width: f64, height: f64) -> bool {
    (180.0..=640.0).contains(&width) && (56.0..=560.0).contains(&height)
}

/// Offset from the monitor origin to the island's top-center, in physical pixels.
fn island_top_center(monitor_width: u32, window_width: i32, scale: f64) -> (i32, i32) {
    let x = (monitor_width as i32 - window_width) / 2;
    let y = (16.0 * scale) as i32;
    (x, y)
}

#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! You've been greeted from Rust!", name)
}

/// Open one of VOSI's explicitly supported sites or Windows settings pages.
/// The target is a fixed allow-list so voice input cannot pass arbitrary URLs or commands.
#[tauri::command]
fn open_device_target(app: tauri::AppHandle, target: String) -> Result<(), String> {
    let url = match target.as_str() {
        "youtube" => "https://www.youtube.com/",
        "google" => "https://www.google.com/",
        "gmail" => "https://mail.google.com/",
        "github" => "https://github.com/",
        "outlook" => "https://outlook.office.com/",
        "calendar" => "https://calendar.google.com/",
        "google-sign-in" => "https://accounts.google.com/",
        "microsoft-sign-in" => "https://login.microsoftonline.com/",
        "github-sign-in" => "https://github.com/login",
        "windows-settings" => "ms-settings:",
        "wifi-settings" => "ms-settings:network-wifi",
        "network-settings" => "ms-settings:network",
        "sound-settings" => "ms-settings:sound",
        "display-settings" => "ms-settings:display",
        "bluetooth-settings" => "ms-settings:bluetooth",
        "privacy-settings" => "ms-settings:privacy",
        "microphone-settings" => "ms-settings:privacy-microphone",
        "camera-settings" => "ms-settings:privacy-webcam",
        "notifications-settings" => "ms-settings:notifications",
        "accessibility-settings" => "ms-settings:easeofaccess",
        "apps-settings" => "ms-settings:appsfeatures",
        "accounts-settings" => "ms-settings:yourinfo",
        "personalization-settings" => "ms-settings:personalization",
        "storage-settings" => "ms-settings:storagesense",
        "time-settings" => "ms-settings:dateandtime",
        "keyboard-settings" => "ms-settings:typing",
        "mouse-settings" => "ms-settings:mousetouchpad",
        "power-settings" => "ms-settings:powersleep",
        "update-settings" => "ms-settings:windowsupdate",
        "screenshot" => "ms-screenclip:",
        _ => return Err("That device action is not supported yet.".into()),
    };

    #[cfg(not(target_os = "windows"))]
    if target.ends_with("-settings") {
        return Err("These Windows settings shortcuts are available in the Windows app.".into());
    }

    app.opener()
        .open_url(url, None::<&str>)
        .map_err(|error| format!("Could not open the requested page: {error}"))
}

/// Open a validated HTTPS URL requested by the user. Credentials and non-HTTPS schemes are rejected.
#[tauri::command]
fn open_approved_url(app: tauri::AppHandle, url: String) -> Result<String, String> {
    let value = url.trim();
    if value.len() > 2048 || value.chars().any(|ch| ch.is_control() || ch.is_whitespace()) {
        return Err("The requested URL is invalid or too long.".into());
    }
    let rest = value.strip_prefix("https://").ok_or("Only HTTPS pages can be opened by a desktop task.")?;
    let authority = rest.split('/').next().unwrap_or_default();
    if authority.is_empty() || authority.contains('@') || authority.starts_with('.') || authority.ends_with('.')
        || !authority.chars().all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '-' | ':')) {
        return Err("The requested HTTPS host is invalid.".into());
    }
    app.opener().open_url(value, None::<&str>)
        .map_err(|error| format!("Could not open the requested page: {error}"))?;
    Ok(format!("Opened {value} in the default browser."))
}

/// Search a fixed, trusted provider. The query is treated only as encoded URL data.
#[tauri::command]
fn search_device_web(app: tauri::AppHandle, provider: String, query: String) -> Result<(), String> {
    let query = query.trim();
    if query.is_empty() || query.chars().count() > 200 {
        return Err("Please use a search phrase between 1 and 200 characters.".into());
    }
    let base = match provider.as_str() {
        "google" => "https://www.google.com/search?q=",
        "youtube" => "https://www.youtube.com/results?search_query=",
        "bing" => "https://www.bing.com/search?q=",
        _ => return Err("That search provider is not supported.".into()),
    };
    let encoded: String = query
        .bytes()
        .map(|byte| match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                (byte as char).to_string()
            }
            _ => format!("%{byte:02X}"),
        })
        .collect();
    app.opener()
        .open_url(format!("{base}{encoded}"), None::<&str>)
        .map_err(|error| format!("Could not open search results: {error}"))
}

/// Open a public YouTube watch page for a validated video ID returned by backend search.
#[tauri::command]
fn play_youtube_video(app: tauri::AppHandle, video_id: String) -> Result<(), String> {
    if video_id.len() != 11 || !video_id.chars().all(|ch| ch.is_ascii_alphanumeric() || ch == '_' || ch == '-') {
        return Err("YouTube returned an invalid video ID.".into());
    }
    app.opener()
        .open_url(format!("https://www.youtube.com/watch?v={video_id}&autoplay=1"), None::<&str>)
        .map_err(|error| format!("Could not open the YouTube video: {error}"))
}

/// Launch a small allow-list of built-in Windows apps without invoking a shell.
#[tauri::command]
fn launch_device_app(target: String) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    {
        let executable = match target.as_str() {
            "calculator" => "calc.exe",
            "notepad" => "notepad.exe",
            "file-explorer" => "explorer.exe",
            "task-manager" => "taskmgr.exe",
            "paint" => "mspaint.exe",
            "edge" => "msedge.exe",
            "chrome" => "chrome.exe",
            "word" => "winword.exe",
            "excel" => "excel.exe",
            "powerpoint" => "powerpnt.exe",
            "outlook-app" => "outlook.exe",
            _ => return Err("That app is not supported yet.".into()),
        };
        Command::new(executable)
            .spawn()
            .map(|_| ())
            .map_err(|error| format!("Could not launch the requested app: {error}"))
    }

    #[cfg(not(target_os = "windows"))]
    {
        let _ = target;
        Err("Built-in app shortcuts are available in the Windows VOSI app.".into())
    }
}

/// Open one fixed Windows user folder in File Explorer without invoking a shell command.
#[tauri::command]
fn open_known_user_folder(folder: String) -> Result<String, String> {
    #[cfg(target_os = "windows")]
    {
        let shell_location = match folder.as_str() {
            "desktop" => "shell:Desktop",
            "documents" => "shell:Personal",
            "downloads" => "shell:Downloads",
            "pictures" => "shell:My Pictures",
            "music" => "shell:My Music",
            "videos" => "shell:My Video",
            _ => return Err("That Windows user folder is not on the approved list.".into()),
        };
        Command::new("explorer.exe")
            .arg(shell_location)
            .spawn()
            .map(|_| format!("Opened the Windows {} folder in File Explorer.", folder))
            .map_err(|error| format!("Could not open the requested user folder: {error}"))
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = folder;
        Err("Known-folder navigation is available only in the Windows desktop app.".into())
    }
}

/// Wait for a specific built-in Windows app to become the foreground window.
/// This is a bounded observation only: it does not steal focus or send input.
#[tauri::command]
async fn wait_for_foreground_app(target: String, timeout_seconds: u64) -> Result<String, String> {
    if !(1..=15).contains(&timeout_seconds) {
        return Err("Foreground wait timeout must be between 1 and 15 seconds.".into());
    }
    #[cfg(target_os = "windows")]
    {
        type Hwnd = *mut std::ffi::c_void;
        #[link(name = "user32")]
        extern "system" {
            fn GetForegroundWindow() -> Hwnd;
            fn GetWindowTextW(hwnd: Hwnd, text: *mut u16, max_count: i32) -> i32;
            fn GetClassNameW(hwnd: Hwnd, class_name: *mut u16, max_count: i32) -> i32;
        }
        let started = std::time::Instant::now();
        loop {
            let hwnd = unsafe { GetForegroundWindow() };
            if !hwnd.is_null() {
                let mut title_buffer = [0u16; 512];
                let title_len = unsafe { GetWindowTextW(hwnd, title_buffer.as_mut_ptr(), title_buffer.len() as i32) };
                let title = String::from_utf16_lossy(&title_buffer[..title_len.max(0) as usize]);
                let mut class_buffer = [0u16; 256];
                let class_len = unsafe { GetClassNameW(hwnd, class_buffer.as_mut_ptr(), class_buffer.len() as i32) };
                let class_name = String::from_utf16_lossy(&class_buffer[..class_len.max(0) as usize]);
                let title_lower = title.to_ascii_lowercase();
                let class_lower = class_name.to_ascii_lowercase();
                let matches = match target.as_str() {
                    "notepad" => title_lower.contains("notepad") || class_lower == "notepad",
                    "calculator" => title_lower.contains("calculator"),
                    "file-explorer" => class_lower == "cabinetwclass",
                    _ => return Err("Foreground waiting currently supports Notepad, Calculator, and File Explorer only.".into()),
                };
                if matches {
                    return Ok(format!("Confirmed {} is the foreground window: {}", target, if title.is_empty() { class_name } else { title }));
                }
            }
            if started.elapsed() >= std::time::Duration::from_secs(timeout_seconds) {
                return Err(format!("Timed out after {timeout_seconds} seconds waiting for {} to become the foreground app. No input was sent.", target));
            }
            std::thread::sleep(std::time::Duration::from_millis(150));
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (target, timeout_seconds);
        Err("Foreground app checks are available only in the Windows desktop app.".into())
    }
}

/// Send one fixed, allow-listed keyboard shortcut to the foreground Windows app after local approval.
#[tauri::command]
fn send_approved_shortcut(shortcut: String) -> Result<String, String> {
    let (modifiers, key): (Vec<u16>, u16) = match shortcut.as_str() {
        "CTRL+A" => (vec![0x11], 0x41),
        "CTRL+C" => (vec![0x11], 0x43),
        "CTRL+V" => (vec![0x11], 0x56),
        "CTRL+X" => (vec![0x11], 0x58),
        "CTRL+Z" => (vec![0x11], 0x5A),
        "CTRL+Y" => (vec![0x11], 0x59),
        "CTRL+S" => (vec![0x11], 0x53),
        "CTRL+F" => (vec![0x11], 0x46),
        "CTRL+L" => (vec![0x11], 0x4C),
        "CTRL+W" => (vec![0x11], 0x57),
        "CTRL+SHIFT+T" => (vec![0x11, 0x10], 0x54),
        "ESC" => (vec![], 0x1B),
        "TAB" => (vec![], 0x09),
        "BACKSPACE" => (vec![], 0x08),
        _ => return Err("Shortcut is not on CHERRY AI's fixed allow-list.".into()),
    };

    #[cfg(target_os = "windows")]
    {
        use std::mem::size_of;
        type Hwnd = *mut std::ffi::c_void;
        #[repr(C)]
        #[derive(Clone, Copy)]
        struct KeybdInput { w_vk: u16, w_scan: u16, dw_flags: u32, time: u32, dw_extra_info: usize }
        #[repr(C)]
        union InputUnion { ki: KeybdInput, #[cfg(target_pointer_width = "64")] padding: [usize; 4], #[cfg(target_pointer_width = "32")] padding: [usize; 6] }
        #[repr(C)]
        struct Input { input_type: u32, data: InputUnion }
        const INPUT_KEYBOARD: u32 = 1;
        const KEYEVENTF_KEYUP: u32 = 0x0002;
        const MB_YESNO: u32 = 0x00000004;
        const MB_ICONWARNING: u32 = 0x00000030;
        const MB_TOPMOST: u32 = 0x00040000;
        const IDYES: i32 = 6;
        #[link(name = "user32")]
        extern "system" {
            fn GetForegroundWindow() -> Hwnd;
            fn GetWindowTextW(hwnd: Hwnd, text: *mut u16, max_count: i32) -> i32;
            fn SendInput(count: u32, inputs: *const Input, size: i32) -> u32;
            fn SetForegroundWindow(hwnd: Hwnd) -> i32;
            fn MessageBoxW(hwnd: Hwnd, text: *const u16, caption: *const u16, flags: u32) -> i32;
        }
        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.is_null() { return Err("No foreground window is available.".into()); }
        let mut title_buffer = [0u16; 512];
        let title_len = unsafe { GetWindowTextW(hwnd, title_buffer.as_mut_ptr(), title_buffer.len() as i32) };
        let title = String::from_utf16_lossy(&title_buffer[..title_len.max(0) as usize]);
        if title.trim().is_empty() || title.to_ascii_lowercase().contains("cherry ai") || title.to_ascii_lowercase().contains("vosi") {
            return Err("Refusing to send a shortcut to CHERRY AI or an unidentified window. Focus the destination app.".into());
        }
        let prompt = format!("CHERRY AI wants to send shortcut {} to foreground window \"{}\". This may change or close content in that app. Continue?", shortcut, title);
        let prompt_w: Vec<u16> = prompt.encode_utf16().chain(std::iter::once(0)).collect();
        let caption_w: Vec<u16> = "Approve CHERRY AI keyboard shortcut".encode_utf16().chain(std::iter::once(0)).collect();
        if unsafe { MessageBoxW(hwnd, prompt_w.as_ptr(), caption_w.as_ptr(), MB_YESNO | MB_ICONWARNING | MB_TOPMOST) } != IDYES {
            return Err("User declined the keyboard shortcut.".into());
        }
        if unsafe { SetForegroundWindow(hwnd) } == 0 || unsafe { GetForegroundWindow() } != hwnd {
            return Err("Could not restore the target app after approval; shortcut not sent.".into());
        }
        let mut inputs: Vec<Input> = Vec::with_capacity((modifiers.len() + 1) * 2);
        for vk in &modifiers {
            inputs.push(Input { input_type: INPUT_KEYBOARD, data: InputUnion { ki: KeybdInput { w_vk: *vk, w_scan: 0, dw_flags: 0, time: 0, dw_extra_info: 0 } } });
        }
        inputs.push(Input { input_type: INPUT_KEYBOARD, data: InputUnion { ki: KeybdInput { w_vk: key, w_scan: 0, dw_flags: 0, time: 0, dw_extra_info: 0 } } });
        inputs.push(Input { input_type: INPUT_KEYBOARD, data: InputUnion { ki: KeybdInput { w_vk: key, w_scan: 0, dw_flags: KEYEVENTF_KEYUP, time: 0, dw_extra_info: 0 } } });
        for vk in modifiers.iter().rev() {
            inputs.push(Input { input_type: INPUT_KEYBOARD, data: InputUnion { ki: KeybdInput { w_vk: *vk, w_scan: 0, dw_flags: KEYEVENTF_KEYUP, time: 0, dw_extra_info: 0 } } });
        }
        if unsafe { GetForegroundWindow() } != hwnd { return Err("Target focus changed; shortcut not sent.".into()); }
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<Input>() as i32) };
        if sent != inputs.len() as u32 {
            let release_inputs: Vec<Input> = std::iter::once(key).chain(modifiers.iter().copied()).map(|vk| Input {
                input_type: INPUT_KEYBOARD,
                data: InputUnion { ki: KeybdInput { w_vk: vk, w_scan: 0, dw_flags: KEYEVENTF_KEYUP, time: 0, dw_extra_info: 0 } },
            }).collect();
            let _ = unsafe { SendInput(release_inputs.len() as u32, release_inputs.as_ptr(), size_of::<Input>() as i32) };
            return Err(format!("Windows accepted only {sent} of {} shortcut events. Key release cleanup was attempted.", inputs.len()));
        }
        return Ok(format!("Windows accepted all {} events for {} in \"{}\". App outcome is not verified.", sent, shortcut, title));
    }
    #[cfg(not(target_os = "windows"))]
    { let _ = shortcut; Err("Keyboard shortcuts are available only in the Windows desktop app.".into()) }
}

/// Type bounded plain text into the foreground Windows app after an OS-level local approval prompt.
#[tauri::command]
fn type_text_into_foreground(text: String) -> Result<String, String> {
    if text.is_empty() || text.chars().count() > 500 || text.encode_utf16().count() > 1000 {
        return Err("Text input must contain 1–500 characters (maximum 1,000 UTF-16 units).".into());
    }
    if text.chars().any(|ch| ch.is_control()) {
        return Err("Text input cannot contain control characters, tabs, or line breaks.".into());
    }

    #[cfg(target_os = "windows")]
    {
        use std::mem::size_of;
        type Hwnd = *mut std::ffi::c_void;
        #[repr(C)]
        #[derive(Clone, Copy)]
        struct KeybdInput { w_vk: u16, w_scan: u16, dw_flags: u32, time: u32, dw_extra_info: usize }
        #[repr(C)]
        union InputUnion { ki: KeybdInput, #[cfg(target_pointer_width = "64")] padding: [usize; 4], #[cfg(target_pointer_width = "32")] padding: [usize; 6] }
        #[repr(C)]
        struct Input { input_type: u32, data: InputUnion }

        const INPUT_KEYBOARD: u32 = 1;
        const KEYEVENTF_UNICODE: u32 = 0x0004;
        const KEYEVENTF_KEYUP: u32 = 0x0002;
        const MB_YESNO: u32 = 0x00000004;
        const MB_ICONWARNING: u32 = 0x00000030;
        const MB_TOPMOST: u32 = 0x00040000;
        const IDYES: i32 = 6;

        #[link(name = "user32")]
        extern "system" {
            fn GetForegroundWindow() -> Hwnd;
            fn GetWindowTextW(hwnd: Hwnd, text: *mut u16, max_count: i32) -> i32;
            fn SendInput(count: u32, inputs: *const Input, size: i32) -> u32;
            fn SetForegroundWindow(hwnd: Hwnd) -> i32;
            fn MessageBoxW(hwnd: Hwnd, text: *const u16, caption: *const u16, flags: u32) -> i32;
        }

        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.is_null() {
            return Err("No foreground application is available. Focus the destination app and retry.".into());
        }
        let mut title_buffer = [0u16; 512];
        let title_len = unsafe { GetWindowTextW(hwnd, title_buffer.as_mut_ptr(), title_buffer.len() as i32) };
        let title = String::from_utf16_lossy(&title_buffer[..title_len.max(0) as usize]);
        if title.trim().is_empty() {
            return Err("The foreground window has no readable title; refusing to type.".into());
        }
        if title.to_ascii_lowercase().contains("cherry ai") || title.to_ascii_lowercase().contains("vosi") {
            return Err("Refusing to type into CHERRY AI itself. Focus the destination app first.".into());
        }

        let prompt = format!("CHERRY AI wants to type the following plain text into the foreground window:\n\nTarget: {}\n\nText preview:\n{}\n\nOnly plain text will be typed. No Enter, Tab, or shortcuts will be sent. Continue?", title, text);
        let prompt_w: Vec<u16> = prompt.encode_utf16().chain(std::iter::once(0)).collect();
        let caption_w: Vec<u16> = "Approve CHERRY AI text entry".encode_utf16().chain(std::iter::once(0)).collect();
        let decision = unsafe { MessageBoxW(hwnd, prompt_w.as_ptr(), caption_w.as_ptr(), MB_YESNO | MB_ICONWARNING | MB_TOPMOST) };
        if decision != IDYES {
            return Err("User declined text entry. Nothing was typed.".into());
        }
        if unsafe { SetForegroundWindow(hwnd) } == 0 || unsafe { GetForegroundWindow() } != hwnd {
            return Err("Could not safely restore the target app after approval. Nothing was typed.".into());
        }

        let mut inputs: Vec<Input> = Vec::with_capacity(text.encode_utf16().count() * 2);
        for unit in text.encode_utf16() {
            inputs.push(Input { input_type: INPUT_KEYBOARD, data: InputUnion { ki: KeybdInput {
                w_vk: 0, w_scan: unit, dw_flags: KEYEVENTF_UNICODE, time: 0, dw_extra_info: 0
            } } });
            inputs.push(Input { input_type: INPUT_KEYBOARD, data: InputUnion { ki: KeybdInput {
                w_vk: 0, w_scan: unit, dw_flags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time: 0, dw_extra_info: 0
            } } });
        }
        if unsafe { GetForegroundWindow() } != hwnd {
            return Err("The foreground app changed after approval. Nothing was typed.".into());
        }
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<Input>() as i32) };
        if sent != inputs.len() as u32 {
            let release_inputs: Vec<Input> = text.encode_utf16().map(|unit| Input {
                input_type: INPUT_KEYBOARD,
                data: InputUnion { ki: KeybdInput {
                    w_vk: 0, w_scan: unit, dw_flags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time: 0, dw_extra_info: 0
                } },
            }).collect();
            let _ = unsafe { SendInput(release_inputs.len() as u32, release_inputs.as_ptr(), size_of::<Input>() as i32) };
            return Err(format!("Windows accepted only {sent} of {} keyboard events. Input may be incomplete; key-release cleanup was attempted.", inputs.len()));
        }
        return Ok(format!("Windows accepted all {sent} Unicode keyboard events for the foreground window \"{}\" after local approval. This verifies input delivery only, not application processing or saving.", title));
    }

    #[cfg(not(target_os = "windows"))]
    {
        let _ = text;
        Err("Foreground text entry is available only in the Windows desktop app.".into())
    }
}

static MOUSE_AUTOMATION_STOPPED: AtomicBool = AtomicBool::new(false);

#[tauri::command]
fn stop_mouse_automation() -> &'static str {
    MOUSE_AUTOMATION_STOPPED.store(true, Ordering::SeqCst);
    "Mouse automation is stopped. No further click or scroll will be sent until it is resumed."
}

#[tauri::command]
fn resume_mouse_automation() -> &'static str {
    MOUSE_AUTOMATION_STOPPED.store(false, Ordering::SeqCst);
    "Mouse automation can run again. Each action still needs approval."
}

fn show_cursor_feedback(app: &tauri::AppHandle, x: i32, y: i32, kind: &str) {
    let Some(window) = app.get_webview_window("cursor") else { return };
    let _ = window.set_position(PhysicalPosition::new(x - 36, y - 36));
    let _ = window.set_ignore_cursor_events(true);
    let _ = window.emit("cursor-click", serde_json::json!({
        "kind": kind,
        "x": x,
        "y": y,
        "status": "completed"
    }));
    let _ = window.show();
}

/// Perform one tightly bounded mouse action in the current foreground Windows application.
#[tauri::command]
fn perform_mouse_action(app: tauri::AppHandle, action: String, x: i32, y: i32, direction: String, notches: i32) -> Result<String, String> {
    if action != "click" && action != "right_click" && action != "double_click" && action != "scroll" {
        return Err("Mouse action must be left click, right click, double click, or scroll.".into());
    }
    if action != "scroll" && !(x >= -32000 && y >= -32000 && x <= 32000 && y <= 32000) {
        return Err("Click coordinates are outside the supported virtual desktop.".into());
    }
    if action == "scroll" && (!matches!(direction.as_str(), "up" | "down") || !(1..=3).contains(&notches)) {
        return Err("Scroll direction must be up/down and amount must be 1–3 notches.".into());
    }

    #[cfg(target_os = "windows")]
    {
        use std::mem::size_of;
        type Hwnd = *mut std::ffi::c_void;
        #[repr(C)]
        #[derive(Clone, Copy)]
        struct MouseInput { dx: i32, dy: i32, mouse_data: u32, dw_flags: u32, time: u32, dw_extra_info: usize }
        #[repr(C)]
        #[derive(Clone, Copy)]
        struct KeybdInput { w_vk: u16, w_scan: u16, dw_flags: u32, time: u32, dw_extra_info: usize }
        #[repr(C)]
        union InputUnion {
            mi: MouseInput,
            ki: KeybdInput,
            #[cfg(target_pointer_width = "64")] padding: [usize; 4],
            #[cfg(target_pointer_width = "32")] padding: [usize; 6],
        }
        #[repr(C)]
        struct Input { input_type: u32, data: InputUnion }
        const INPUT_MOUSE: u32 = 0;
        const MOUSEEVENTF_MOVE: u32 = 0x0001;
        const MOUSEEVENTF_LEFTDOWN: u32 = 0x0002;
        const MOUSEEVENTF_LEFTUP: u32 = 0x0004;
        const MOUSEEVENTF_RIGHTDOWN: u32 = 0x0008;
        const MOUSEEVENTF_RIGHTUP: u32 = 0x0010;
        const MOUSEEVENTF_ABSOLUTE: u32 = 0x8000;
        const MOUSEEVENTF_VIRTUALDESK: u32 = 0x4000;
        const MOUSEEVENTF_WHEEL: u32 = 0x0800;
        const SM_XVIRTUALSCREEN: i32 = 76;
        const SM_YVIRTUALSCREEN: i32 = 77;
        const SM_CXVIRTUALSCREEN: i32 = 78;
        const SM_CYVIRTUALSCREEN: i32 = 79;
        const MB_YESNO: u32 = 0x00000004;
        const MB_ICONWARNING: u32 = 0x00000030;
        const MB_TOPMOST: u32 = 0x00040000;
        const IDYES: i32 = 6;
        const GA_ROOT: u32 = 2;
        #[repr(C)]
        struct Point { x: i32, y: i32 }
        #[link(name = "user32")]
        extern "system" {
            fn GetForegroundWindow() -> Hwnd;
            fn GetWindowTextW(hwnd: Hwnd, text: *mut u16, max_count: i32) -> i32;
            fn GetCursorPos(point: *mut Point) -> i32;
            fn WindowFromPoint(point: Point) -> Hwnd;
            fn GetAncestor(hwnd: Hwnd, flags: u32) -> Hwnd;
            fn GetSystemMetrics(index: i32) -> i32;
            fn SendInput(count: u32, inputs: *const Input, size: i32) -> u32;
            fn SetForegroundWindow(hwnd: Hwnd) -> i32;
            fn MessageBoxW(hwnd: Hwnd, text: *const u16, caption: *const u16, flags: u32) -> i32;
        }
        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.is_null() { return Err("No foreground application is available.".into()); }
        let mut title_buffer = [0u16; 512];
        let title_len = unsafe { GetWindowTextW(hwnd, title_buffer.as_mut_ptr(), title_buffer.len() as i32) };
        let title = String::from_utf16_lossy(&title_buffer[..title_len.max(0) as usize]);
        let lowered = title.to_ascii_lowercase();
        if title.trim().is_empty() || lowered.contains("cherry ai") || lowered.contains("vosi") {
            return Err("Refusing mouse input on CHERRY AI or an unidentified window.".into());
        }
        if action == "scroll" {
            let mut cursor = Point { x: 0, y: 0 };
            if unsafe { GetCursorPos(&mut cursor) } == 0 {
                return Err("Could not verify the current mouse pointer position; scroll cancelled.".into());
            }
            let under_pointer = unsafe { WindowFromPoint(cursor) };
            if under_pointer.is_null() || unsafe { GetAncestor(under_pointer, GA_ROOT) } != hwnd {
                return Err("Move the mouse pointer inside the foreground app before requesting a scroll.".into());
            }
        }
        let prompt = if action != "scroll" {
            let origin_x = unsafe { GetSystemMetrics(SM_XVIRTUALSCREEN) };
            let origin_y = unsafe { GetSystemMetrics(SM_YVIRTUALSCREEN) };
            let width = unsafe { GetSystemMetrics(SM_CXVIRTUALSCREEN) };
            let height = unsafe { GetSystemMetrics(SM_CYVIRTUALSCREEN) };
            if width <= 1 || height <= 1 || x < origin_x || y < origin_y || x >= origin_x + width || y >= origin_y + height {
                return Err(format!("Click must be inside the virtual desktop (origin {}, {}, size {}×{}).", origin_x, origin_y, width, height));
            }
            let point = Point { x, y };
            let under_point = unsafe { WindowFromPoint(point) };
            if under_point.is_null() || unsafe { GetAncestor(under_point, GA_ROOT) } != hwnd {
                return Err("The requested click point is not inside the approved foreground application.".into());
            }
            let label = match action.as_str() { "right_click" => "RIGHT", "double_click" => "DOUBLE", _ => "LEFT" };
            format!("CHERRY AI requests one {label} click at screen position ({x}, {y}) in foreground app \"{title}\". This may activate controls or change content. Continue?")
        } else {
            format!("CHERRY AI requests scrolling {} by {} notch(es) in foreground app \"{}\". Continue?", direction, notches, title)
        };
        let prompt_w: Vec<u16> = prompt.encode_utf16().chain(std::iter::once(0)).collect();
        let caption_w: Vec<u16> = "Approve CHERRY AI mouse action".encode_utf16().chain(std::iter::once(0)).collect();
        if unsafe { MessageBoxW(hwnd, prompt_w.as_ptr(), caption_w.as_ptr(), MB_YESNO | MB_ICONWARNING | MB_TOPMOST) } != IDYES {
            return Err("User declined the mouse action.".into());
        }
        if unsafe { SetForegroundWindow(hwnd) } == 0 || unsafe { GetForegroundWindow() } != hwnd {
            return Err("Could not restore the target app after approval; mouse action not sent.".into());
        }
        let mut inputs: Vec<Input> = Vec::new();
        if action != "scroll" {
            let origin_x = unsafe { GetSystemMetrics(SM_XVIRTUALSCREEN) };
            let origin_y = unsafe { GetSystemMetrics(SM_YVIRTUALSCREEN) };
            let width = unsafe { GetSystemMetrics(SM_CXVIRTUALSCREEN) };
            let height = unsafe { GetSystemMetrics(SM_CYVIRTUALSCREEN) };
            if width <= 1 || height <= 1 || x < origin_x || y < origin_y || x >= origin_x + width || y >= origin_y + height {
                return Err("Display geometry changed after approval; click cancelled.".into());
            }
            let point = Point { x, y };
            let under_point = unsafe { WindowFromPoint(point) };
            if under_point.is_null() || unsafe { GetAncestor(under_point, GA_ROOT) } != hwnd {
                return Err("The click point no longer belongs to the approved foreground app; click cancelled.".into());
            }
            let dx = (((x - origin_x) as i64 * 65535) / (width as i64 - 1)) as i32;
            let dy = (((y - origin_y) as i64 * 65535) / (height as i64 - 1)) as i32;
            let move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
            let (down, up) = if action == "right_click" { (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) } else { (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP) };
            let presses = if action == "double_click" { 2 } else { 1 };
            inputs.push(Input { input_type: INPUT_MOUSE, data: InputUnion { mi: MouseInput { dx, dy, mouse_data: 0, dw_flags: move_flags, time: 0, dw_extra_info: 0 } } });
            for _ in 0..presses {
                inputs.push(Input { input_type: INPUT_MOUSE, data: InputUnion { mi: MouseInput { dx, dy, mouse_data: 0, dw_flags: down, time: 0, dw_extra_info: 0 } } });
                inputs.push(Input { input_type: INPUT_MOUSE, data: InputUnion { mi: MouseInput { dx, dy, mouse_data: 0, dw_flags: up, time: 0, dw_extra_info: 0 } } });
            }
        } else {
            let delta = if direction == "up" { 120i32 } else { -120i32 } * notches;
            inputs.push(Input { input_type: INPUT_MOUSE, data: InputUnion { mi: MouseInput { dx: 0, dy: 0, mouse_data: delta as u32, dw_flags: MOUSEEVENTF_WHEEL, time: 0, dw_extra_info: 0 } } });
        }
        if unsafe { GetForegroundWindow() } != hwnd { return Err("Foreground app changed after approval; mouse action cancelled.".into()); }
        if action == "scroll" {
            let mut cursor = Point { x: 0, y: 0 };
            if unsafe { GetCursorPos(&mut cursor) } == 0 {
                return Err("Could not recheck the mouse pointer; scroll cancelled.".into());
            }
            let under_pointer = unsafe { WindowFromPoint(cursor) };
            if under_pointer.is_null() || unsafe { GetAncestor(under_pointer, GA_ROOT) } != hwnd {
                return Err("Mouse pointer left the foreground app after approval; scroll cancelled.".into());
            }
        }
        if MOUSE_AUTOMATION_STOPPED.load(Ordering::SeqCst) {
            return Err("Mouse automation is stopped. No click or scroll was sent.".into());
        }
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<Input>() as i32) };
        if sent != inputs.len() as u32 {
            return Err(format!("Windows accepted only {sent} of {} mouse events. The action was not reported as complete.", inputs.len()));
        }
        let label = match action.as_str() { "right_click" => "right-click", "double_click" => "double-click", "scroll" => "scroll", _ => "left-click" };
        if action != "scroll" {
            show_cursor_feedback(&app, x, y, label);
        }
        return Ok(if action != "scroll" {
            format!("Windows accepted one {label} at ({x}, {y}) for foreground app \"{title}\". Application response is not verified.")
        } else {
            format!("Windows accepted a {notches}-notch {direction} scroll for foreground app \"{title}\". Application response is not verified.")
        });
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (app, action, x, y, direction, notches);
        Err("Mouse control is available only in the Windows desktop app.".into())
    }
}

/// Adjust Windows master volume or toggle mute using the standard media keys.
#[tauri::command]
fn control_volume(action: String) -> Result<String,String> {
    #[cfg(target_os = "windows")]
    {
        let key = match action.as_str() { "up" => 0xAFu16, "down" => 0xAEu16, "mute" => 0xADu16, "unmute" => 0xAFu16, _ => return Err("Choose volume up, down, mute, or unmute.".into()) };
        let script = if action == "mute" || action == "unmute" {
            format!("$w=New-Object -ComObject WScript.Shell; $w.SendKeys([char]{key})")
        } else {
            format!("$w=New-Object -ComObject WScript.Shell; 1..5 | ForEach-Object {{ $w.SendKeys([char]{key}); Start-Sleep -Milliseconds 80 }}")
        };
        let output = Command::new("powershell.exe")
            .args(["-NoProfile", "-WindowStyle", "Hidden", "-Command", &script])
            .output()
            .map_err(|error| format!("Could not adjust volume: {error}"))?;
        if !output.status.success() {
            return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());
        }
        return Ok(match action.as_str() {
            "up" => "Windows volume-up key action completed.",
            "down" => "Windows volume-down key action completed.",
            "mute" => "Windows mute key action completed.",
            _ => "Windows unmute key action completed.",
        }.into());
    }
    #[cfg(not(target_os = "windows"))] { let _=action; Err("Volume controls are supported in the Windows VOSI app.".into()) }
}

/// Schedule a one-time Windows alarm through Task Scheduler.
#[tauri::command]
fn set_alarm(hour: u32, minute: u32) -> Result<String, String> {
    #[cfg(target_os = "windows")]
    {
        use chrono::{Local, Duration};
        if hour > 23 || minute > 59 { return Err("Please provide a valid time.".into()); }
        let now = Local::now();
        let mut alarm = now.date_naive().and_hms_opt(hour, minute, 0).ok_or("Invalid alarm time")?;
        if alarm <= now.naive_local() { alarm += Duration::days(1); }
        let date=alarm.format("%m/%d/%Y").to_string(); let time=alarm.format("%H:%M").to_string();
        let task_name=format!("VOSI_Alarm_{}",alarm.format("%Y%m%d_%H%M"));
        let script="Add-Type -AssemblyName System.Windows.Forms; 1..8 | ForEach-Object { [System.Media.SystemSounds]::Exclamation.Play(); Start-Sleep -Milliseconds 700 }; [System.Windows.Forms.MessageBox]::Show('Your VOSI alarm is ringing.','VOSI Alarm') | Out-Null";
        use base64::Engine;
        let encoded=base64::engine::general_purpose::STANDARD.encode(script.encode_utf16().flat_map(|c|c.to_le_bytes()).collect::<Vec<u8>>());
        let action=format!("powershell.exe -NoProfile -WindowStyle Hidden -EncodedCommand {encoded}");
        let output=Command::new("schtasks.exe").args(["/Create","/F","/SC","ONCE","/SD",&date,"/ST",&time,"/TN",&task_name,"/TR",&action,"/IT"]).output().map_err(|e|format!("Could not create alarm: {e}"))?;
        if !output.status.success(){return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());}
        return Ok(format!("Alarm set for {}. Windows will trigger it while your account is signed in and the computer is awake.",alarm.format("%-I:%M %p")));
    }
    #[cfg(not(target_os = "windows"))] { let _=(hour,minute); Err("VOSI alarms are supported on Windows.".into()) }
}
#[tauri::command]
fn set_timer(seconds: u64) -> Result<String,String> {
    if seconds == 0 || seconds > 86400 {
        return Err("Choose a timer between 1 second and 24 hours.".into());
    }
    #[cfg(target_os = "windows")]
    {
        use chrono::{Duration, Local, Timelike};
        let target = Local::now() + Duration::seconds(seconds as i64);
        // schtasks accepts minute precision; round upward so a timer never fires early.
        let due = target + Duration::seconds((60 - target.second() as i64) % 60);
        let date = due.format("%m/%d/%Y").to_string();
        let time = due.format("%H:%M").to_string();
        let task_name = format!("VOSI_Timer_{}", due.format("%Y%m%d_%H%M%S"));
        let script = "Add-Type -AssemblyName System.Windows.Forms; 1..5 | ForEach-Object { [System.Media.SystemSounds]::Asterisk.Play(); Start-Sleep -Milliseconds 600 }; [System.Windows.Forms.MessageBox]::Show('Your VOSI timer is complete.','VOSI Timer') | Out-Null";
        use base64::Engine;
        let encoded = base64::engine::general_purpose::STANDARD.encode(
            script.encode_utf16().flat_map(|c| c.to_le_bytes()).collect::<Vec<u8>>()
        );
        let action = format!("powershell.exe -NoProfile -WindowStyle Hidden -EncodedCommand {encoded}");
        let output = Command::new("schtasks.exe")
            .args(["/Create", "/F", "/SC", "ONCE", "/SD", &date, "/ST", &time, "/TN", &task_name, "/TR", &action, "/IT"])
            .output()
            .map_err(|error| format!("Could not schedule timer: {error}"))?;
        if !output.status.success() {
            return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());
        }
        return Ok(format!(
            "Timer scheduled for {}. Windows will trigger it while your account is signed in and the computer is awake.",
            due.format("%-I:%M %p")
        ));
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = seconds;
        Err("VOSI timers are supported in the Windows VOSI app.".into())
    }
}
#[tauri::command]
fn lock_pc()->Result<String,String>{#[cfg(target_os="windows")]{Command::new("rundll32.exe").args(["user32.dll,LockWorkStation"]).spawn().map_err(|e|e.to_string())?;return Ok("Locking your Windows device.".into());}#[cfg(not(target_os="windows"))]{Err("Locking is supported in the Windows VOSI app.".into())}}
#[tauri::command]
fn shutdown_pc(confirmed: bool)->Result<String,String>{if !confirmed{return Err("Shutdown requires explicit user confirmation.".into());}#[cfg(target_os="windows")]{Command::new("shutdown.exe").args(["/s","/t","10"]).spawn().map_err(|e|e.to_string())?;return Ok("Windows will shut down in 10 seconds. Run shutdown /a to cancel.".into());}#[cfg(not(target_os="windows"))]{Err("Shutdown is supported in Windows.".into())}}
#[tauri::command]
fn restart_pc(confirmed: bool)->Result<String,String>{if !confirmed{return Err("Restart requires explicit user confirmation.".into());}#[cfg(target_os="windows")]{Command::new("shutdown.exe").args(["/r","/t","10"]).spawn().map_err(|e|e.to_string())?;return Ok("Windows will restart in 10 seconds. Run shutdown /a to cancel.".into());}#[cfg(not(target_os="windows"))]{Err("Restart is supported in Windows.".into())}}

/// Force the floating companion character to appear on top of everything
#[tauri::command]
async fn show_companion(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(window) = app.get_webview_window("companion") {
        window.show().map_err(|e| e.to_string())?;
        window.set_always_on_top(true).map_err(|e| e.to_string())?;
        let _ = window.set_focus();
        // Bring to front
        let _ = window.set_ignore_cursor_events(false);
        Ok(())
    } else {
        Err("Companion window not found".into())
    }
}

/// Hide the floating companion
#[tauri::command]
async fn hide_companion(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(window) = app.get_webview_window("companion") {
        window.hide().map_err(|e| e.to_string())?;
        Ok(())
    } else {
        Err("Companion window not found".into())
    }
}

/// Show a transparent, click-through overlay aligned to the primary display.
#[tauri::command]
async fn show_guide(app: tauri::AppHandle) -> Result<(), String> {
    let window = app.get_webview_window("guide").ok_or("Guide window not found")?;
    if let Some(monitor) = app
        .get_webview_window("main")
        .and_then(|main| main.primary_monitor().ok().flatten())
    {
        let position = monitor.position();
        let size = monitor.size();
        window
            .set_position(PhysicalPosition::new(position.x, position.y))
            .map_err(|e| e.to_string())?;
        window
            .set_size(PhysicalSize::new(size.width, size.height))
            .map_err(|e| e.to_string())?;
    }
    window.set_always_on_top(true).map_err(|e| e.to_string())?;
    window.set_ignore_cursor_events(true).map_err(|e| e.to_string())?;
    window.show().map_err(|e| e.to_string())?;
    Ok(())
}

/// Show the floating live-loop control panel.
#[tauri::command]
async fn show_live_panel(app: tauri::AppHandle) -> Result<(), String> {
    let window = app.get_webview_window("live-panel").ok_or("Live panel window not found")?;
    window.set_always_on_top(true).map_err(|e| e.to_string())?;
    window.show().map_err(|e| e.to_string())?;
    Ok(())
}

/// Hide the floating live-loop control panel.
#[tauri::command]
async fn hide_live_panel(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(window) = app.get_webview_window("live-panel") {
        window.hide().map_err(|e| e.to_string())?;
        Ok(())
    } else {
        Err("Live panel window not found".into())
    }
}

/// Show a click-through overlay for live watching and pending targets.
#[tauri::command]
async fn show_live_overlay(app: tauri::AppHandle) -> Result<(), String> {
    let window = app.get_webview_window("live-overlay").ok_or("Live overlay window not found")?;
    if let Some(monitor) = app
        .get_webview_window("main")
        .and_then(|main| main.primary_monitor().ok().flatten())
    {
        let position = monitor.position();
        let size = monitor.size();
        window
            .set_position(PhysicalPosition::new(position.x, position.y))
            .map_err(|e| e.to_string())?;
        window
            .set_size(PhysicalSize::new(size.width, size.height))
            .map_err(|e| e.to_string())?;
    }
    window.set_always_on_top(true).map_err(|e| e.to_string())?;
    window.set_ignore_cursor_events(true).map_err(|e| e.to_string())?;
    window.show().map_err(|e| e.to_string())?;
    Ok(())
}

/// Hide the live watching overlay.
#[tauri::command]
async fn hide_live_overlay(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(window) = app.get_webview_window("live-overlay") {
        window.hide().map_err(|e| e.to_string())?;
        Ok(())
    } else {
        Err("Live overlay window not found".into())
    }
}

/// Hide the click guide overlay.
#[tauri::command]
async fn hide_guide(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(window) = app.get_webview_window("guide") {
        window.hide().map_err(|e| e.to_string())?;
        Ok(())
    } else {
        Err("Guide window not found".into())
    }
}


/// Credential names shared with desktop/executor.py (Python keyring).
const DESKTOP_CREDENTIAL_SERVICE: &str = "CHERRY_AI_DESKTOP_EXECUTOR";
const DESKTOP_TOKEN_ACCOUNT: &str = "device_token";
const DESKTOP_DEVICE_ID_ACCOUNT: &str = "device_id";
const DESKTOP_SIGNING_KEY_ACCOUNT: &str = "device_signing_private_key";
const LEGACY_CREDENTIAL_SERVICE: &str = "com.pb7.vosi";
const LEGACY_CREDENTIAL_ACCOUNT: &str = "agent-device-credential";

/// Read credential metadata only. The private key is never returned to JavaScript.
#[cfg(target_os = "windows")]
#[tauri::command]
fn load_agent_device_credential() -> Result<Option<String>, String> {
    let read = |account: &str| -> Result<Option<String>, String> {
        let entry = keyring::Entry::new(DESKTOP_CREDENTIAL_SERVICE, account)
            .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
        match entry.get_password() {
            Ok(value) => Ok(Some(value)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(error) => Err(format!("Could not read desktop credentials securely: {error}")),
        }
    };
    let token = read(DESKTOP_TOKEN_ACCOUNT)?;
    let device_id = read(DESKTOP_DEVICE_ID_ACCOUNT)?;
    let signing_key = read(DESKTOP_SIGNING_KEY_ACCOUNT)?;
    if token.is_none() && device_id.is_none() && signing_key.is_none() {
        // Read the former WebView-only credential so an owner can revoke it
        // during migration. It is never treated as secure executor pairing.
        let legacy = keyring::Entry::new(LEGACY_CREDENTIAL_SERVICE, LEGACY_CREDENTIAL_ACCOUNT)
            .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
        match legacy.get_password() {
            Ok(raw) => {
                let parsed: serde_json::Value = serde_json::from_str(&raw)
                    .map_err(|_| "Legacy desktop credential is malformed; clear it from Windows Credential Manager.".to_string())?;
                let value = serde_json::json!({
                    "device_token": parsed.get("device_token").and_then(|v| v.as_str()),
                    "device_id": parsed.get("device_id").and_then(|v| v.as_str()),
                    "signing_key_ready": false,
                    "legacy_credential": true
                });
                return Ok(Some(value.to_string()));
            }
            Err(keyring::Error::NoEntry) => return Ok(None),
            Err(error) => return Err(format!("Could not read legacy desktop credentials: {error}")),
        }
    }
    let value = serde_json::json!({
        "device_token": token,
        "device_id": device_id,
        "signing_key_ready": signing_key.is_some()
    });
    Ok(Some(value.to_string()))
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn load_agent_device_credential() -> Result<Option<String>, String> {
    Err("Secure desktop pairing is currently supported in the Windows CHERRY AI app.".into())
}

/// Revoke local token, device identity and signing key entries together.
#[cfg(target_os = "windows")]
#[tauri::command]
fn clear_agent_device_credential() -> Result<(), String> {
    for (service, account) in [
        (DESKTOP_CREDENTIAL_SERVICE, DESKTOP_TOKEN_ACCOUNT),
        (DESKTOP_CREDENTIAL_SERVICE, DESKTOP_DEVICE_ID_ACCOUNT),
        (DESKTOP_CREDENTIAL_SERVICE, DESKTOP_SIGNING_KEY_ACCOUNT),
        (LEGACY_CREDENTIAL_SERVICE, LEGACY_CREDENTIAL_ACCOUNT),
    ] {
        let entry = keyring::Entry::new(service, account)
            .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
        match entry.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => {}
            Err(error) => return Err(format!("Could not clear desktop credentials securely: {error}")),
        }
    }
    Ok(())
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn clear_agent_device_credential() -> Result<(), String> {
    Err("Secure desktop pairing is currently supported in the Windows CHERRY AI app.".into())
}


/// Open the dedicated Windows voice companion panel.
#[tauri::command]
async fn show_voice_companion(app: tauri::AppHandle) -> Result<(), String> {
    let window = app.get_webview_window("voice").ok_or("Voice companion window not found")?;
    window.show().map_err(|e| e.to_string())?;
    window.set_always_on_top(true).map_err(|e| e.to_string())?;
    window.set_focus().map_err(|e| e.to_string())?;
    Ok(())
}

/// Hide the dedicated Windows voice companion panel.
#[tauri::command]
async fn hide_voice_companion(app: tauri::AppHandle) -> Result<(), String> {
    let window = app.get_webview_window("voice").ok_or("Voice companion window not found")?;
    window.hide().map_err(|e| e.to_string())?;
    Ok(())
}

fn monitor_signature(monitor: &tauri::Monitor) -> String {
    let position = monitor.position();
    let size = monitor.size();
    format!(
        "{}:{}:{}:{}:{}",
        monitor.name().cloned().unwrap_or_default(),
        position.x,
        position.y,
        size.width,
        size.height
    )
}

/// Keep one Island centered on the primary display.
/// `force` recenters immediately. A passive call recenters only when that display changes.
#[tauri::command]
fn place_dynamic_island(app: tauri::AppHandle, force: bool) -> Result<(), String> {
    let window = app
        .get_webview_window("island")
        .ok_or("Dynamic Island window not found")?;
    let monitor = window
        .primary_monitor()
        .ok()
        .flatten()
        .or_else(|| app.primary_monitor().ok().flatten());
    let Some(monitor) = monitor else {
        return Ok(());
    };
    let signature = monitor_signature(&monitor);
    if !force {
        if let Ok(previous) = ISLAND_MONITOR.lock() {
            if *previous == signature {
                return Ok(());
            }
        }
    }
    if let Ok(mut previous) = ISLAND_MONITOR.lock() {
        *previous = signature;
    }
    let position = monitor.position();
    let size = monitor.size();
    let scale = monitor.scale_factor();
    let outer = window.outer_size().unwrap_or(PhysicalSize::new(
        (280.0 * scale) as u32,
        (72.0 * scale) as u32,
    ));
    let width = if outer.width == 0 { (280.0 * scale) as i32 } else { outer.width as i32 };
    let (x_offset, y_offset) = island_top_center(size.width, width, scale);
    let x = position.x + x_offset;
    let y = position.y + y_offset;
    window
        .set_position(PhysicalPosition::new(x, y))
        .map_err(|error| error.to_string())?;
    window
        .set_always_on_top(true)
        .map_err(|error| error.to_string())?;
    Ok(())
}

#[tauri::command]
fn set_dynamic_island_size(app: tauri::AppHandle, width: f64, height: f64) -> Result<(), String> {
    if !island_size_allowed(width, height) {
        return Err("Island size is outside the supported range.".into());
    }
    let window = app
        .get_webview_window("island")
        .ok_or("Dynamic Island window not found")?;
    window
        .set_size(tauri::Size::Logical(tauri::LogicalSize::new(width, height)))
        .map_err(|error| error.to_string())?;
    place_dynamic_island(app, true)
}

/// Show the existing Island. This never creates a second Island window.
#[tauri::command]
fn show_dynamic_island(app: tauri::AppHandle) -> Result<(), String> {
    ensure_dynamic_island(app)
}

#[tauri::command]
fn hide_dynamic_island(app: tauri::AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window("island")
        .ok_or("Dynamic Island window not found")?;
    window.hide().map_err(|error| error.to_string())?;
    Ok(())
}

/// Let the expanded island accept typed instructions without creating another window.
#[tauri::command]
fn focus_dynamic_island(app: tauri::AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window("island")
        .ok_or("Dynamic Island window not found")?;
    window.set_focus().map_err(|error| error.to_string())?;
    Ok(())
}

/// Close the desktop app, including the Island. Hiding the Island does not do this.
#[tauri::command]
fn exit_cherry_ai(app: tauri::AppHandle) {
    USER_EXIT.store(true, Ordering::SeqCst);
    app.exit(0);
}

fn ensure_dynamic_island(app: tauri::AppHandle) -> Result<(), String> {
    if app.get_webview_window("island").is_none() {
        WebviewWindowBuilder::new(&app, "island", WebviewUrl::App("island.html".into()))
            .title("CHERRY AI")
            .inner_size(280.0, 72.0)
            .resizable(false)
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .always_on_top(true)
            .skip_taskbar(true)
            .visible(false)
            .focused(false)
            .maximizable(false)
            .minimizable(false)
            .closable(false)
            .build()
            .map_err(|error| error.to_string())?;
    }
    let window = app
        .get_webview_window("island")
        .ok_or("Dynamic Island window not found")?;
    place_dynamic_island(app, true)?;
    window.show().map_err(|error| error.to_string())?;
    Ok(())
}

fn listen_for_existing_instance(listener: TcpListener, app: tauri::AppHandle) {
    std::thread::spawn(move || {
        for incoming in listener.incoming() {
            if incoming.is_err() {
                continue;
            }
            let app = app.clone();
            let _ = show_dynamic_island(app.clone());
            if let Some(main) = app.get_webview_window("main") {
                let _ = main.unminimize();
                let _ = main.show();
            }
        }
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let instance_listener = match TcpListener::bind(("127.0.0.1", ISLAND_PORT)) {
        Ok(listener) => Some(listener),
        Err(error) => {
            let signaled = TcpStream::connect_timeout(
                &std::net::SocketAddr::from(([127, 0, 0, 1], ISLAND_PORT)),
                Duration::from_millis(400),
            )
            .and_then(|mut stream| stream.write_all(b"cherry-show\n"))
            .is_ok();
            if signaled {
                return;
            }
            eprintln!("CHERRY AI continued without the single-instance lock: {error}");
            None
        }
    };
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![greet, open_device_target, open_approved_url, search_device_web, play_youtube_video, launch_device_app, open_known_user_folder, wait_for_foreground_app, control_volume, set_alarm, set_timer, lock_pc, shutdown_pc, restart_pc, show_companion, hide_companion, show_guide, hide_guide, show_live_panel, hide_live_panel, show_live_overlay, hide_live_overlay, show_voice_companion, hide_voice_companion, place_dynamic_island, set_dynamic_island_size, show_dynamic_island, hide_dynamic_island, focus_dynamic_island, exit_cherry_ai, send_approved_shortcut, type_text_into_foreground, perform_mouse_action, stop_mouse_automation, resume_mouse_automation, load_agent_device_credential, clear_agent_device_credential])
        .setup(move |app| {
            #[cfg(desktop)]
            {
                let _ = app.handle().plugin(tauri_plugin_autostart::init(
                    tauri_plugin_autostart::MacosLauncher::LaunchAgent,
                    None,
                ));
            }
            if let Some(listener) = instance_listener {
                listen_for_existing_instance(listener, app.handle().clone());
            }
            if let Some(window) = app.get_webview_window("voice") {
                let _ = window.hide();
                let _ = window.set_always_on_top(true);
            }
            // Companion starts hidden (see tauri.conf.json).
            // It will be shown when the user clicks "Start observing".
            if let Some(window) = app.get_webview_window("companion") {
                let _ = window.hide();
                let _ = window.set_always_on_top(true);
            }
            if let Some(window) = app.get_webview_window("guide") {
                // Keep the transparent overlay loaded so its event listener is ready
                // before VOSI emits the first click-guidance event.
                let _ = window.set_always_on_top(true);
                let _ = window.set_ignore_cursor_events(true);
                let _ = window.hide();
            }
            if let Some(window) = app.get_webview_window("live-panel") {
                // The floating control box is replaced by the Dynamic Island.
                // Observation overlay commands stay registered for the main app.
                let _ = window.hide();
            }
            if let Some(window) = app.get_webview_window("live-overlay") {
                let _ = window.hide();
                let _ = window.set_ignore_cursor_events(true);
            }
            // The Island is part of normal startup. A failure here must not stop the main window.
            if let Err(error) = ensure_dynamic_island(app.handle().clone()) {
                eprintln!("CHERRY AI Dynamic Island did not start: {error}");
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while running tauri application")
        .run(|app, event| {
            if let tauri::RunEvent::ExitRequested { api, code, .. } = event {
                // Closing the main window is not application exit while the Island is alive.
                if code.is_none()
                    && !USER_EXIT.load(Ordering::SeqCst)
                    && app.get_webview_window("island").is_some()
                {
                    api.prevent_exit();
                }
            }
        });
}

#[cfg(test)]
mod island_window_tests {
    use super::{island_size_allowed, island_top_center};

    #[test]
    fn compact_and_expanded_sizes_match_the_island_contract() {
        assert!(island_size_allowed(300.0, 72.0));
        assert!(island_size_allowed(460.0, 360.0));
        assert!(island_size_allowed(280.0, 72.0));
        assert!(!island_size_allowed(100.0, 72.0));
        assert!(!island_size_allowed(900.0, 72.0));
        assert!(!island_size_allowed(300.0, 40.0));
        assert!(!island_size_allowed(300.0, 800.0));
    }

    #[test]
    fn island_stays_centered_near_the_top_of_the_primary_monitor() {
        let (x, y) = island_top_center(1920, 300, 1.0);
        assert_eq!(x, (1920 - 300) / 2);
        assert_eq!(y, 16);
        let (x_scaled, y_scaled) = island_top_center(2560, 460, 1.5);
        assert_eq!(x_scaled, (2560 - 460) / 2);
        assert_eq!(y_scaled, 24);
    }
}
