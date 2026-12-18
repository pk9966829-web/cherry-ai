use tauri::{Manager, PhysicalPosition, PhysicalSize, WebviewWindow};
use tauri_plugin_opener::OpenerExt;
use std::process::Command;

#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! You've been greeted from Rust!", name)
}

/// A single, explicitly requested desktop observation. Image bytes are returned only to the
/// invoking CHERRY AI window; they are never written to disk or application logs.
#[derive(serde::Serialize)]
struct ScreenObservation {
    image_data_url: String,
    captured_at_unix_ms: u128,
    width: u32,
    height: u32,
    monitor_left: i32,
    monitor_top: i32,
    display_width: u32,
    display_height: u32,
    format: &'static str,
}

/// Parse and validate the fixed helper's single-frame response on every platform.
/// Kept separate from PowerShell so metadata and payload limits have portable unit tests.
fn parse_primary_screen_output(
    output_text: &str,
    captured_at_unix_ms: u128,
) -> Result<ScreenObservation, String> {
    use base64::Engine;

    let mut fields = output_text.trim().splitn(7, '|');
    let width: u32 = fields.next().and_then(|v| v.parse().ok())
        .ok_or("Windows screen capture returned invalid image width.")?;
    let height: u32 = fields.next().and_then(|v| v.parse().ok())
        .ok_or("Windows screen capture returned invalid image height.")?;
    let display_width: u32 = fields.next().and_then(|v| v.parse().ok())
        .ok_or("Windows screen capture returned invalid display width.")?;
    let display_height: u32 = fields.next().and_then(|v| v.parse().ok())
        .ok_or("Windows screen capture returned invalid display height.")?;
    let monitor_left: i32 = fields.next().and_then(|v| v.parse().ok())
        .ok_or("Windows screen capture returned invalid monitor origin.")?;
    let monitor_top: i32 = fields.next().and_then(|v| v.parse().ok())
        .ok_or("Windows screen capture returned invalid monitor origin.")?;
    let encoded_image = fields.next().unwrap_or_default().trim();
    if width == 0 || height == 0 || width > 1600 || height > 1000
        || display_width == 0 || display_height == 0
        || encoded_image.is_empty() || encoded_image.len() > 5_500_000 {
        return Err("Screen capture was empty or exceeded the bounded image transport limits.".into());
    }
    let image_bytes = base64::engine::general_purpose::STANDARD
        .decode(encoded_image)
        .map_err(|_| "Windows screen capture returned malformed image data.".to_string())?;
    if image_bytes.len() < 4 || image_bytes.len() > 4_000_000
        || image_bytes[0..2] != [0xFF, 0xD8]
        || image_bytes[image_bytes.len() - 2..] != [0xFF, 0xD9] {
        return Err("Screen capture was not a valid bounded JPEG image.".into());
    }
    Ok(ScreenObservation {
        image_data_url: format!("data:image/jpeg;base64,{encoded_image}"),
        captured_at_unix_ms,
        width,
        height,
        monitor_left,
        monitor_top,
        display_width,
        display_height,
        format: "jpeg",
    })
}

/// Capture the primary Windows display once. This is deliberately not a background recorder:
/// each call captures exactly one frame after the UI has explicitly requested an observation.
#[tauri::command]
fn capture_primary_screen() -> Result<ScreenObservation, String> {
    #[cfg(target_os = "windows")]
    {
        use base64::Engine;
        use std::process::Stdio;
        use std::thread;
        use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

        // Fixed PowerShell source: no user-provided strings are interpolated or executed.
        // Capture the primary monitor only, downscale to at most 1600x1000, and encode JPEG.
        let script = r#"
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
public delegate bool VosiEnumWindowsProc(IntPtr hWnd, IntPtr lParam);
public static class VosiCaptureWindow {
  [DllImport("user32.dll")] public static extern bool EnumWindows(VosiEnumWindowsProc callback, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
  public static string[] GetVisibleWindowDetails() {
    var results = new List<string>();
    EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
      if (!IsWindowVisible(hWnd)) return true;
      var title = new StringBuilder(512);
      GetWindowText(hWnd, title, title.Capacity);
      uint processId = 0;
      GetWindowThreadProcessId(hWnd, out processId);
      string processName = "";
      try { processName = Process.GetProcessById((int)processId).ProcessName; } catch { }
      results.Add(processName + "\t" + title.ToString());
      return true;
    }, IntPtr.Zero);
    return results.ToArray();
  }
}
'@
$sensitiveProcessPattern = '(?i)^(1password|bitwarden|keepass|keepassxc|lastpass|dashlane|nordpass|protonpass|authy|keeper|enpass|roboform|winlogon|logonui|consent|credentialuibroker)$'
$sensitiveTitlePattern = '(?i)(password|passphrase|recovery code|verification code|one.?time code|\botp\b|private key|seed phrase|secret key|credit card|debit card|payment|checkout|banking|wallet|sign.?in|log.?in|login|authentication|authenticator|windows security|credential|incognito|inprivate)'
foreach ($detail in [VosiCaptureWindow]::GetVisibleWindowDetails()) {
  $parts = $detail.Split([char]9, 2)
  $windowProcess = if ($parts.Length -gt 0) { $parts[0] } else { "" }
  $windowTitle = if ($parts.Length -gt 1) { $parts[1] } else { "" }
  if ($windowProcess -match $sensitiveProcessPattern -or $windowTitle -match $sensitiveTitlePattern) {
    throw 'Screen capture blocked because a visible window appears to contain credentials, payment details, private information, or a protected Windows security prompt. Close or hide it and try again.'
  }
}
$bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
if ($bounds.Width -lt 1 -or $bounds.Height -lt 1) { throw 'Primary display geometry is unavailable.' }
$source = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
$graphics = [System.Drawing.Graphics]::FromImage($source)
try {
  $graphics.CopyFromScreen($bounds.Left, $bounds.Top, 0, 0, $source.Size)
  $scale = [Math]::Min(1.0, [Math]::Min(1600.0 / $source.Width, 1000.0 / $source.Height))
  $width = [Math]::Max(1, [int][Math]::Floor($source.Width * $scale))
  $height = [Math]::Max(1, [int][Math]::Floor($source.Height * $scale))
  $output = New-Object System.Drawing.Bitmap($width, $height)
  $outGraphics = [System.Drawing.Graphics]::FromImage($output)
  try {
    $outGraphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $outGraphics.DrawImage($source, 0, 0, $width, $height)
    $stream = New-Object System.IO.MemoryStream
    try {
      $encoder = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1
      $parameters = New-Object System.Drawing.Imaging.EncoderParameters(1)
      $parameters.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]65)
      $output.Save($stream, $encoder, $parameters)
      [Console]::Out.WriteLine("$width|$height|$($bounds.Width)|$($bounds.Height)|$($bounds.Left)|$($bounds.Top)|$([Convert]::ToBase64String($stream.ToArray()))")
    } finally { $stream.Dispose() }
  } finally { $outGraphics.Dispose(); $output.Dispose() }
} finally { $graphics.Dispose(); $source.Dispose() }
"#;
        let encoded_script = base64::engine::general_purpose::STANDARD.encode(
            script.encode_utf16().flat_map(|unit| unit.to_le_bytes()).collect::<Vec<u8>>()
        );
        let mut child = Command::new("powershell.exe")
            .args(["-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", &encoded_script])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("Could not start the Windows screen capture helper: {error}"))?;

        // Drain both pipes while PowerShell runs. Waiting for process exit before
        // reading stdout can deadlock when the base64 JPEG exceeds the OS pipe buffer.
        let stdout = child.stdout.take()
            .ok_or("Windows screen capture stdout pipe was unavailable.")?;
        let stderr = child.stderr.take()
            .ok_or("Windows screen capture stderr pipe was unavailable.")?;
        let stdout_reader = thread::spawn(move || {
            use std::io::Read;
            let mut bytes = Vec::new();
            stdout.take(5_500_001).read_to_end(&mut bytes).map(|_| bytes)
        });
        let stderr_reader = thread::spawn(move || {
            use std::io::Read;
            let mut bytes = Vec::new();
            stderr.take(64 * 1024 + 1).read_to_end(&mut bytes).map(|_| bytes)
        });

        let deadline = Instant::now() + Duration::from_secs(15);
        let status = loop {
            match child.try_wait() {
                Ok(Some(status)) => break status,
                Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
                Ok(None) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = stdout_reader.join();
                    let _ = stderr_reader.join();
                    return Err("Windows screen capture timed out after 15 seconds; the helper was stopped.".into());
                }
                Err(error) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = stdout_reader.join();
                    let _ = stderr_reader.join();
                    return Err(format!("Could not monitor the Windows screen capture helper: {error}"));
                }
            }
        };
        let stdout = stdout_reader.join()
            .map_err(|_| "Windows screen capture stdout reader stopped unexpectedly.")?
            .map_err(|error| format!("Could not read Windows screen capture output: {error}"))?;
        let stderr = stderr_reader.join()
            .map_err(|_| "Windows screen capture stderr reader stopped unexpectedly.")?
            .map_err(|error| format!("Could not read Windows screen capture errors: {error}"))?;
        if stdout.len() > 5_500_000 || stderr.len() > 64 * 1024 {
            return Err("Windows screen capture helper exceeded its output limits.".into());
        }
        if !status.success() {
            let detail = String::from_utf8_lossy(&stderr);
            return Err(format!("Windows screen capture failed: {}", detail.trim().chars().take(400).collect::<String>()));
        }
        let captured_at_unix_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|error| format!("System clock is unavailable: {error}"))?
            .as_millis();
        let output_text = String::from_utf8(output.stdout)
            .map_err(|_| "Windows screen capture returned invalid output.".to_string())?;
        parse_primary_screen_output(&output_text, captured_at_unix_ms)
    }
    #[cfg(not(target_os = "windows"))]
    {
        Err("Live screen observation is currently available only in the Windows desktop app.".into())
    }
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


/// Perform one tightly bounded mouse action in the current foreground Windows application.
#[tauri::command]
fn perform_mouse_action(action: String, x: i32, y: i32, direction: String, notches: i32) -> Result<String, String> {
    if action != "click" && action != "scroll" {
        return Err("Mouse action must be click or scroll.".into());
    }
    if action == "click" && (x < 0 || y < 0) {
        return Err("Click coordinates must be non-negative screen pixels.".into());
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
        const MOUSEEVENTF_ABSOLUTE: u32 = 0x8000;
        const MOUSEEVENTF_WHEEL: u32 = 0x0800;
        const SM_CXSCREEN: i32 = 0;
        const SM_CYSCREEN: i32 = 1;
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
        let prompt = if action == "click" {
            let width = unsafe { GetSystemMetrics(SM_CXSCREEN) };
            let height = unsafe { GetSystemMetrics(SM_CYSCREEN) };
            if width <= 0 || height <= 0 || x >= width || y >= height {
                return Err(format!("Click must be within the primary display ({}×{} pixels).", width, height));
            }
            let point = Point { x, y };
            let under_point = unsafe { WindowFromPoint(point) };
            if under_point.is_null() || unsafe { GetAncestor(under_point, GA_ROOT) } != hwnd {
                return Err("The requested click point is not inside the approved foreground application.".into());
            }
            format!("CHERRY AI requests one LEFT click at screen position ({}, {}) in foreground app \"{}\". This may activate controls or change content. Continue?", x, y, title)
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
        if action == "click" {
            let width = unsafe { GetSystemMetrics(SM_CXSCREEN) };
            let height = unsafe { GetSystemMetrics(SM_CYSCREEN) };
            if width <= 0 || height <= 0 || x >= width || y >= height {
                return Err("Display geometry changed after approval; click cancelled.".into());
            }
            let point = Point { x, y };
            let under_point = unsafe { WindowFromPoint(point) };
            if under_point.is_null() || unsafe { GetAncestor(under_point, GA_ROOT) } != hwnd {
                return Err("The click point no longer belongs to the approved foreground app; click cancelled.".into());
            }
            let dx = ((x as i64 * 65535) / (width as i64 - 1).max(1)) as i32;
            let dy = ((y as i64 * 65535) / (height as i64 - 1).max(1)) as i32;
            for flags in [MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP] {
                inputs.push(Input { input_type: INPUT_MOUSE, data: InputUnion { mi: MouseInput { dx, dy, mouse_data: 0, dw_flags: flags, time: 0, dw_extra_info: 0 } } });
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
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<Input>() as i32) };
        if sent != inputs.len() as u32 {
            return Err(format!("Windows accepted only {sent} of {} mouse events. Action may be incomplete.", inputs.len()));
        }
        return Ok(if action == "click" {
            format!("Windows accepted one left-click at ({}, {}) for foreground app \"{}\". Application response is not verified.", x, y, title)
        } else {
            format!("Windows accepted a {}-notch {} scroll for foreground app \"{}\". Application response is not verified.", notches, direction, title)
        });
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (action, x, y, direction, notches);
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


/// Store the paired desktop device credential in Windows Credential Manager.
#[cfg(target_os = "windows")]
#[tauri::command]
fn save_agent_device_credential(credential: String) -> Result<(), String> {
    if credential.is_empty() || credential.len() > 2048 {
        return Err("Invalid desktop device credential.".into());
    }
    let entry = keyring::Entry::new("com.pb7.vosi", "agent-device-credential")
        .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
    entry.set_password(&credential)
        .map_err(|error| format!("Could not save the VOSI credential securely: {error}"))
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn save_agent_device_credential(_credential: String) -> Result<(), String> {
    Err("Secure desktop pairing is currently supported in the Windows VOSI app.".into())
}

/// Read the paired credential from Windows Credential Manager; never from web storage.
#[cfg(target_os = "windows")]
#[tauri::command]
fn load_agent_device_credential() -> Result<Option<String>, String> {
    let entry = keyring::Entry::new("com.pb7.vosi", "agent-device-credential")
        .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
    match entry.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(error) => Err(format!("Could not read the VOSI credential securely: {error}")),
    }
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn load_agent_device_credential() -> Result<Option<String>, String> {
    Err("Secure desktop pairing is currently supported in the Windows VOSI app.".into())
}

#[cfg(target_os = "windows")]
#[tauri::command]
fn clear_agent_device_credential() -> Result<(), String> {
    let entry = keyring::Entry::new("com.pb7.vosi", "agent-device-credential")
        .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
    match entry.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(error) => Err(format!("Could not clear the VOSI credential: {error}")),
    }
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn clear_agent_device_credential() -> Result<(), String> {
    Err("Secure desktop pairing is currently supported in the Windows VOSI app.".into())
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![greet, open_device_target, open_approved_url, search_device_web, play_youtube_video, launch_device_app, open_known_user_folder, wait_for_foreground_app, control_volume, set_alarm, set_timer, lock_pc, shutdown_pc, restart_pc, show_companion, hide_companion, show_guide, hide_guide, show_voice_companion, hide_voice_companion, send_approved_shortcut, type_text_into_foreground, perform_mouse_action, capture_primary_screen, save_agent_device_credential, load_agent_device_credential, clear_agent_device_credential])
        .setup(|app| {
            #[cfg(desktop)]
            {
                let _ = app.handle().plugin(tauri_plugin_autostart::init(
                    tauri_plugin_autostart::MacosLauncher::LaunchAgent,
                    None,
                ));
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
                let _ = window.show();
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}


#[cfg(test)]
mod screen_capture_tests {
    use super::parse_primary_screen_output;
    use base64::Engine;

    fn helper_output(image: &[u8]) -> String {
        let encoded = base64::engine::general_purpose::STANDARD.encode(image);
        format!("800|600|1920|1080|-1920|0|{encoded}")
    }

    #[test]
    fn accepts_valid_bounded_jpeg_and_preserves_display_geometry() {
        let observation = parse_primary_screen_output(&helper_output(&[0xFF, 0xD8, 0x01, 0x02, 0xFF, 0xD9]), 1234)
            .expect("valid helper response");
        assert_eq!(observation.width, 800);
        assert_eq!(observation.height, 600);
        assert_eq!(observation.display_width, 1920);
        assert_eq!(observation.display_height, 1080);
        assert_eq!(observation.monitor_left, -1920);
        assert_eq!(observation.monitor_top, 0);
        assert_eq!(observation.captured_at_unix_ms, 1234);
        assert!(observation.image_data_url.starts_with("data:image/jpeg;base64,"));
    }

    #[test]
    fn rejects_missing_or_malformed_metadata() {
        assert!(parse_primary_screen_output("not|valid", 1).is_err());
        assert!(parse_primary_screen_output("0|600|1920|1080|0|0|/w==", 1).is_err());
        assert!(parse_primary_screen_output("1601|600|1920|1080|0|0|/w==", 1).is_err());
        assert!(parse_primary_screen_output("800|600|0|1080|0|0|/w==", 1).is_err());
    }

    #[test]
    fn rejects_non_jpeg_and_truncated_jpeg_payloads() {
        let png_like = helper_output(&[0x89, 0x50, 0x4E, 0x47, 0x00, 0x00]);
        let truncated = helper_output(&[0xFF, 0xD8, 0x01, 0x02]);
        assert!(parse_primary_screen_output(&png_like, 1).is_err());
        assert!(parse_primary_screen_output(&truncated, 1).is_err());
    }

    #[test]
    fn rejects_invalid_base64() {
        assert!(parse_primary_screen_output("800|600|1920|1080|0|0|not-base64!", 1).is_err());
    }

    #[test]
    fn rejects_encoded_payload_over_transport_limit() {
        let huge = "A".repeat(5_500_001);
        let response = format!("800|600|1920|1080|0|0|{huge}");
        assert!(parse_primary_screen_output(&response, 1).is_err());
    }
}

$sensitiveTitle = $titleText -match '(?i)(password manager|password vault|credential manager|payment details|checkout|banking sign.?in|enter.*(password|passcode|otp)|one.?time password|verification code|windows security|user account control|incognito|inprivate)'
if ($sensitiveProcess -or $sensitiveTitle) { throw 'Screen capture blocked because the foreground window appears to contain credentials, payment details, or a protected Windows security prompt. Close it and try again.' }
$bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
if ($bounds.Width -lt 1 -or $bounds.Height -lt 1) { throw 'Primary display geometry is unavailable.' }
$source = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
$graphics = [System.Drawing.Graphics]::FromImage($source)
try {
  $graphics.CopyFromScreen($bounds.Left, $bounds.Top, 0, 0, $source.Size)
  $scale = [Math]::Min(1.0, [Math]::Min(1600.0 / $source.Width, 1000.0 / $source.Height))
  $width = [Math]::Max(1, [int][Math]::Floor($source.Width * $scale))
  $height = [Math]::Max(1, [int][Math]::Floor($source.Height * $scale))
  $output = New-Object System.Drawing.Bitmap($width, $height)
  $outGraphics = [System.Drawing.Graphics]::FromImage($output)
  try {
    $outGraphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $outGraphics.DrawImage($source, 0, 0, $width, $height)
    $stream = New-Object System.IO.MemoryStream
    try {
      $encoder = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1
      $parameters = New-Object System.Drawing.Imaging.EncoderParameters(1)
      $parameters.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]65)
      $output.Save($stream, $encoder, $parameters)
      [Console]::Out.WriteLine("$width|$height|$($bounds.Width)|$($bounds.Height)|$($bounds.Left)|$($bounds.Top)|$([Convert]::ToBase64String($stream.ToArray()))")
    } finally { $stream.Dispose() }
  } finally { $outGraphics.Dispose(); $output.Dispose() }
} finally { $graphics.Dispose(); $source.Dispose() }
"#;
        let encoded_script = base64::engine::general_purpose::STANDARD.encode(
            script.encode_utf16().flat_map(|unit| unit.to_le_bytes()).collect::<Vec<u8>>()
        );
        let mut child = Command::new("powershell.exe")
            .args(["-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", &encoded_script])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("Could not start the Windows screen capture helper: {error}"))?;
        let deadline = Instant::now() + Duration::from_secs(15);
        loop {
            match child.try_wait() {
                Ok(Some(_)) => break,
                Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
                Ok(None) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("Windows screen capture timed out after 15 seconds; the helper was stopped.".into());
                }
                Err(error) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(format!("Could not monitor the Windows screen capture helper: {error}"));
                }
            }
        }
        let output = child.wait_with_output()
            .map_err(|error| format!("Could not collect the Windows screen capture result: {error}"))?;
        if !output.status.success() {
            let detail = String::from_utf8_lossy(&output.stderr);
            return Err(format!("Windows screen capture failed: {}", detail.trim().chars().take(400).collect::<String>()));
        }
        let captured_at_unix_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|error| format!("System clock is unavailable: {error}"))?
            .as_millis();
        let output_text = String::from_utf8(output.stdout)
            .map_err(|_| "Windows screen capture returned invalid output.".to_string())?;
        parse_primary_screen_output(&output_text, captured_at_unix_ms)
    }
    #[cfg(not(target_os = "windows"))]
    {
        Err("Live screen observation is currently available only in the Windows desktop app.".into())
    }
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


/// Perform one tightly bounded mouse action in the current foreground Windows application.
#[tauri::command]
fn perform_mouse_action(action: String, x: i32, y: i32, direction: String, notches: i32) -> Result<String, String> {
    if action != "click" && action != "scroll" {
        return Err("Mouse action must be click or scroll.".into());
    }
    if action == "click" && (x < 0 || y < 0) {
        return Err("Click coordinates must be non-negative screen pixels.".into());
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
        const MOUSEEVENTF_ABSOLUTE: u32 = 0x8000;
        const MOUSEEVENTF_WHEEL: u32 = 0x0800;
        const SM_CXSCREEN: i32 = 0;
        const SM_CYSCREEN: i32 = 1;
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
        let prompt = if action == "click" {
            let width = unsafe { GetSystemMetrics(SM_CXSCREEN) };
            let height = unsafe { GetSystemMetrics(SM_CYSCREEN) };
            if width <= 0 || height <= 0 || x >= width || y >= height {
                return Err(format!("Click must be within the primary display ({}×{} pixels).", width, height));
            }
            let point = Point { x, y };
            let under_point = unsafe { WindowFromPoint(point) };
            if under_point.is_null() || unsafe { GetAncestor(under_point, GA_ROOT) } != hwnd {
                return Err("The requested click point is not inside the approved foreground application.".into());
            }
            format!("CHERRY AI requests one LEFT click at screen position ({}, {}) in foreground app \"{}\". This may activate controls or change content. Continue?", x, y, title)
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
        if action == "click" {
            let width = unsafe { GetSystemMetrics(SM_CXSCREEN) };
            let height = unsafe { GetSystemMetrics(SM_CYSCREEN) };
            if width <= 0 || height <= 0 || x >= width || y >= height {
                return Err("Display geometry changed after approval; click cancelled.".into());
            }
            let point = Point { x, y };
            let under_point = unsafe { WindowFromPoint(point) };
            if under_point.is_null() || unsafe { GetAncestor(under_point, GA_ROOT) } != hwnd {
                return Err("The click point no longer belongs to the approved foreground app; click cancelled.".into());
            }
            let dx = ((x as i64 * 65535) / (width as i64 - 1).max(1)) as i32;
            let dy = ((y as i64 * 65535) / (height as i64 - 1).max(1)) as i32;
            for flags in [MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP] {
                inputs.push(Input { input_type: INPUT_MOUSE, data: InputUnion { mi: MouseInput { dx, dy, mouse_data: 0, dw_flags: flags, time: 0, dw_extra_info: 0 } } });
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
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<Input>() as i32) };
        if sent != inputs.len() as u32 {
            return Err(format!("Windows accepted only {sent} of {} mouse events. Action may be incomplete.", inputs.len()));
        }
        return Ok(if action == "click" {
            format!("Windows accepted one left-click at ({}, {}) for foreground app \"{}\". Application response is not verified.", x, y, title)
        } else {
            format!("Windows accepted a {}-notch {} scroll for foreground app \"{}\". Application response is not verified.", notches, direction, title)
        });
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (action, x, y, direction, notches);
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


/// Store the paired desktop device credential in Windows Credential Manager.
#[cfg(target_os = "windows")]
#[tauri::command]
fn save_agent_device_credential(credential: String) -> Result<(), String> {
    if credential.is_empty() || credential.len() > 2048 {
        return Err("Invalid desktop device credential.".into());
    }
    let entry = keyring::Entry::new("com.pb7.vosi", "agent-device-credential")
        .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
    entry.set_password(&credential)
        .map_err(|error| format!("Could not save the VOSI credential securely: {error}"))
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn save_agent_device_credential(_credential: String) -> Result<(), String> {
    Err("Secure desktop pairing is currently supported in the Windows VOSI app.".into())
}

/// Read the paired credential from Windows Credential Manager; never from web storage.
#[cfg(target_os = "windows")]
#[tauri::command]
fn load_agent_device_credential() -> Result<Option<String>, String> {
    let entry = keyring::Entry::new("com.pb7.vosi", "agent-device-credential")
        .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
    match entry.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(error) => Err(format!("Could not read the VOSI credential securely: {error}")),
    }
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn load_agent_device_credential() -> Result<Option<String>, String> {
    Err("Secure desktop pairing is currently supported in the Windows VOSI app.".into())
}

#[cfg(target_os = "windows")]
#[tauri::command]
fn clear_agent_device_credential() -> Result<(), String> {
    let entry = keyring::Entry::new("com.pb7.vosi", "agent-device-credential")
        .map_err(|error| format!("Windows Credential Manager is unavailable: {error}"))?;
    match entry.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(error) => Err(format!("Could not clear the VOSI credential: {error}")),
    }
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
fn clear_agent_device_credential() -> Result<(), String> {
    Err("Secure desktop pairing is currently supported in the Windows VOSI app.".into())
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![greet, open_device_target, open_approved_url, search_device_web, play_youtube_video, launch_device_app, open_known_user_folder, wait_for_foreground_app, control_volume, set_alarm, set_timer, lock_pc, shutdown_pc, restart_pc, show_companion, hide_companion, show_guide, hide_guide, show_voice_companion, hide_voice_companion, send_approved_shortcut, type_text_into_foreground, perform_mouse_action, capture_primary_screen, save_agent_device_credential, load_agent_device_credential, clear_agent_device_credential])
        .setup(|app| {
            #[cfg(desktop)]
            {
                let _ = app.handle().plugin(tauri_plugin_autostart::init(
                    tauri_plugin_autostart::MacosLauncher::LaunchAgent,
                    None,
                ));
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
                let _ = window.show();
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}


#[cfg(test)]
mod screen_capture_tests {
    use super::parse_primary_screen_output;
    use base64::Engine;

    fn helper_output(image: &[u8]) -> String {
        let encoded = base64::engine::general_purpose::STANDARD.encode(image);
        format!("800|600|1920|1080|-1920|0|{encoded}")
    }

    #[test]
    fn accepts_valid_bounded_jpeg_and_preserves_display_geometry() {
        let observation = parse_primary_screen_output(&helper_output(&[0xFF, 0xD8, 0x01, 0x02, 0xFF, 0xD9]), 1234)
            .expect("valid helper response");
        assert_eq!(observation.width, 800);
        assert_eq!(observation.height, 600);
        assert_eq!(observation.display_width, 1920);
        assert_eq!(observation.display_height, 1080);
        assert_eq!(observation.monitor_left, -1920);
        assert_eq!(observation.monitor_top, 0);
        assert_eq!(observation.captured_at_unix_ms, 1234);
        assert!(observation.image_data_url.starts_with("data:image/jpeg;base64,"));
    }

    #[test]
    fn rejects_missing_or_malformed_metadata() {
        assert!(parse_primary_screen_output("not|valid", 1).is_err());
        assert!(parse_primary_screen_output("0|600|1920|1080|0|0|/w==", 1).is_err());
        assert!(parse_primary_screen_output("1601|600|1920|1080|0|0|/w==", 1).is_err());
        assert!(parse_primary_screen_output("800|600|0|1080|0|0|/w==", 1).is_err());
    }

    #[test]
    fn rejects_non_jpeg_and_truncated_jpeg_payloads() {
        let png_like = helper_output(&[0x89, 0x50, 0x4E, 0x47, 0x00, 0x00]);
        let truncated = helper_output(&[0xFF, 0xD8, 0x01, 0x02]);
        assert!(parse_primary_screen_output(&png_like, 1).is_err());
        assert!(parse_primary_screen_output(&truncated, 1).is_err());
    }

    #[test]
    fn rejects_invalid_base64() {
        assert!(parse_primary_screen_output("800|600|1920|1080|0|0|not-base64!", 1).is_err());
    }

    #[test]
    fn rejects_encoded_payload_over_transport_limit() {
        let huge = "A".repeat(5_500_001);
        let response = format!("800|600|1920|1080|0|0|{huge}");
        assert!(parse_primary_screen_output(&response, 1).is_err());
    }
}
