"""Consent-gated continuous desktop frame capture for the live observe-act loop.

Nothing is captured until the session grants consent. Frames stay in process
memory, are downscaled and deduplicated, and never written to disk. Windows
uses a real screen grabber; other platforms and tests use the fake source.
"""
from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from desktop.capture_scope import capture_decision
from desktop.screen_privacy import is_sensitive_foreground_window


class LiveCaptureError(RuntimeError):
    """Raised when a frame cannot be captured under the current consent/privacy rules."""


@dataclass(frozen=True)
class Frame:
    """One downscaled in-memory screenshot. JPEG bytes are never persisted."""

    jpeg_bytes: bytes
    width: int
    height: int
    captured_at: float
    digest: str
    source_width: int
    source_height: int
    skipped_duplicate: bool = False
    application_name: str = ""
    title: str = ""

    def as_public_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "source_width": self.source_width,
            "source_height": self.source_height,
            "captured_at": self.captured_at,
            "digest": self.digest,
            "skipped_duplicate": self.skipped_duplicate,
            "application_name": self.application_name,
            "title": self.title,
            "bytes": len(self.jpeg_bytes),
            "screenshot_retained": False,
        }


class FrameSource(Protocol):
    def grab(self) -> tuple[Any, dict[str, Any]]:
        """Return a Pillow image and foreground metadata."""


def _encode_jpeg(image: Any, quality: int = 70) -> bytes:
    buffer = io.BytesIO()
    rgb = image if getattr(image, "mode", None) == "RGB" else image.convert("RGB")
    rgb.save(buffer, format="JPEG", quality=int(quality))
    return buffer.getvalue()


def downscale_image(image: Any, max_width: int = 1280, max_height: int = 720) -> Any:
    if max_width < 16 or max_height < 16:
        raise ValueError("Downscale bounds must be at least 16 pixels.")
    width, height = image.size
    if width <= max_width and height <= max_height:
        return image
    clone = image.copy()
    clone.thumbnail((max_width, max_height))
    return clone


def thumbnail_signature(image: Any, size: tuple[int, int] = (32, 18)) -> bytes:
    """Tiny grayscale thumbnail for fast change detection before full JPEG encoding."""
    try:
        thumb = image.resize(size).convert("L")
        return thumb.tobytes()
    except Exception:
        return b""


def frame_digest(jpeg_bytes: bytes) -> str:
    return hashlib.sha256(jpeg_bytes).hexdigest()


class FakeFrameSource:
    """Deterministic frames for tests and non-Windows development."""

    def __init__(
        self,
        frames: list[Any] | None = None,
        *,
        application_name: str = "notepad.exe",
        title: str = "Untitled - Notepad",
        size: tuple[int, int] = (320, 180),
        color: tuple[int, int, int] = (20, 40, 80),
    ) -> None:
        self._frames = list(frames or [])
        self.application_name = application_name
        self.title = title
        self.size = size
        self.color = color
        self.grabs = 0
        self._lock = threading.Lock()

    def push(self, image: Any) -> None:
        with self._lock:
            self._frames.append(image)

    def grab(self) -> tuple[Any, dict[str, Any]]:
        from PIL import Image

        with self._lock:
            self.grabs += 1
            if self._frames:
                image = self._frames.pop(0)
            else:
                image = Image.new("RGB", self.size, self.color)
        metadata = {
            "application_name": self.application_name,
            "title": self.title,
            "windows": [
                {
                    "application_name": self.application_name,
                    "title": self.title,
                    "bounds": {"left": 0, "top": 0, "right": image.size[0], "bottom": image.size[1]},
                }
            ],
        }
        return image, metadata


class UnavailableFrameSource:
    """Used when this process cannot capture the desktop."""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def grab(self) -> tuple[Any, dict[str, Any]]:
        raise LiveCaptureError(self.reason)


_PROCESS_NAME_CACHE: dict[int, str] = {}
_PROCESS_NAME_CACHE_LOCK = threading.Lock()


class WindowsFrameSource:
    """Reusable mss grabber when available, otherwise Pillow ImageGrab, with monitor/DPI metadata."""

    def __init__(self) -> None:
        self._mss: Any = None
        self._lock = threading.Lock()

    def _grab_with_mss(self) -> Any:
        import mss
        from PIL import Image

        with self._lock:
            if self._mss is None:
                grabber_cls = getattr(mss, "MSS", None) or mss.mss
                self._mss = grabber_cls()
            try:
                monitor = self._mss.monitors[0]
                raw = self._mss.grab(monitor)
                return Image.frombytes("RGB", raw.size, raw.rgb)
            except Exception:
                try:
                    self._mss.close()
                except Exception:
                    pass
                self._mss = None
                raise

    def close(self) -> None:
        with self._lock:
            if self._mss is not None:
                try:
                    self._mss.close()
                except Exception:
                    pass
                self._mss = None

    def grab(self) -> tuple[Any, dict[str, Any]]:
        if os.name != "nt":
            raise LiveCaptureError("Live Windows capture is available only on Windows.")
        try:
            image = self._grab_with_mss()
        except Exception:
            image = _grab_windows_image_fallback()
        metadata = _windows_foreground_metadata()
        from desktop.live_monitors import current_layout

        metadata["layout"] = current_layout()
        return image, metadata


def _grab_windows_image_fallback() -> Any:
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise LiveCaptureError("Install Pillow to capture the desktop.") from exc
    return ImageGrab.grab(all_screens=True)


def _grab_windows_image() -> Any:
    try:
        import mss
        from PIL import Image

        grabber_cls = getattr(mss, "MSS", None) or mss.mss
        with grabber_cls() as grabber:
            monitor = grabber.monitors[0]
            raw = grabber.grab(monitor)
            return Image.frombytes("RGB", raw.size, raw.rgb)
    except Exception:
        return _grab_windows_image_fallback()


def _lookup_process_name(pid: int) -> str:
    if pid <= 0:
        return ""
    with _PROCESS_NAME_CACHE_LOCK:
        cached = _PROCESS_NAME_CACHE.get(pid)
    if cached is not None:
        return cached
    name = ""
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    name = os.path.basename(buf.value)
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        name = ""
    if not name:
        try:
            import psutil

            name = psutil.Process(pid).name()
        except Exception:
            name = ""
    if name:
        with _PROCESS_NAME_CACHE_LOCK:
            if len(_PROCESS_NAME_CACHE) >= 128:
                _PROCESS_NAME_CACHE.clear()
            _PROCESS_NAME_CACHE[pid] = name
    return name


def _windows_foreground_metadata() -> dict[str, Any]:
    if os.name != "nt":
        return {"application_name": "", "title": "", "windows": []}
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    title = ""
    app = ""
    bounds = {"left": 0, "top": 0, "right": 0, "bottom": 0}
    if hwnd:
        buffer = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buffer, 512)
        title = buffer.value.strip()
        rect = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            bounds = {"left": int(rect.left), "top": int(rect.top), "right": int(rect.right), "bottom": int(rect.bottom)}
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        app = _lookup_process_name(int(pid.value))
    window = {"application_name": app, "title": title, "bounds": bounds}
    return {"application_name": app, "title": title, "windows": [window]}


def default_frame_source() -> FrameSource:
    if os.name == "nt":
        return WindowsFrameSource()
    return FakeFrameSource(application_name="preview.exe", title="CHERRY AI live preview")


@dataclass
class CaptureStats:
    captured: int = 0
    emitted: int = 0
    duplicates: int = 0
    blocked: int = 0
    started_at: float = 0.0
    last_emit_at: float = 0.0
    last_encode_ms: float = 0.0

    def fps(self, now: float | None = None) -> float:
        stamp = time.monotonic() if now is None else now
        elapsed = max(0.001, stamp - self.started_at) if self.started_at else 0.001
        return round(self.emitted / elapsed, 2)


def _resource_pressure_level() -> str:
    try:
        from resource_manager import resources

        return str(resources.pressure())
    except Exception:
        return "normal"


class LiveCapturePipeline:
    """Background capture at an adaptive target FPS after explicit session consent."""

    def __init__(
        self,
        source: FrameSource | None = None,
        *,
        target_fps: float = 8.0,
        max_width: int = 1280,
        max_height: int = 720,
        heartbeat_seconds: float = 0.5,
        private_mode: bool = False,
        target_app: str | None = None,
        on_frame: Callable[[Frame], None] | None = None,
        jpeg_quality: int = 70,
    ) -> None:
        if not 0.25 <= float(target_fps) <= 30.0:
            raise ValueError("target_fps must be between 0.25 and 30.")
        self.source = source or default_frame_source()
        self.target_fps = float(target_fps)
        self.max_width = max_width
        self.max_height = max_height
        self.jpeg_quality = int(jpeg_quality)
        self.heartbeat_seconds = heartbeat_seconds
        self.private_mode = private_mode
        self.target_app = target_app
        self.on_frame = on_frame
        self._consent = False
        self._paused = False
        self._stop = threading.Event()
        self.frame_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self._last_digest = ""
        self._last_thumb = b""
        self._last_emit = 0.0
        self.stats = CaptureStats()
        self.last_error: str | None = None

    @property
    def consented(self) -> bool:
        return self._consent

    def grant_consent(self) -> None:
        self._consent = True

    def revoke_consent(self) -> None:
        self._consent = False
        with self._lock:
            self._latest = None
            self._last_thumb = b""
            self._last_digest = ""

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def latest(self) -> Frame | None:
        with self._lock:
            return self._latest

    def capture_once(self) -> Frame | None:
        if not self._consent:
            self.stats.blocked += 1
            raise LiveCaptureError("Live capture requires explicit session consent.")
        if self._paused:
            return None
        image, metadata = self.source.grab()
        app = str(metadata.get("application_name") or "")
        title = str(metadata.get("title") or "")
        if app and title and is_sensitive_foreground_window(app, title):
            self.stats.blocked += 1
            self.last_error = "sensitive_foreground"
            return None
        decision = capture_decision(
            private=self.private_mode,
            target_app=self.target_app,
            foreground_app=app,
            windows=metadata.get("windows") if isinstance(metadata.get("windows"), list) else [],
        )
        if not decision.get("allow"):
            self.stats.blocked += 1
            self.last_error = str(decision.get("reason") or "capture_blocked")
            return None
        source_width, source_height = image.size
        now = time.monotonic()

        # Fast path: compare a tiny grayscale thumbnail before downscaling/JPEG encoding.
        thumb = thumbnail_signature(image)
        prev = self._latest
        if (
            thumb
            and prev is not None
            and thumb == self._last_thumb
            and (now - self._last_emit) < self.heartbeat_seconds
        ):
            dup_frame = Frame(
                jpeg_bytes=prev.jpeg_bytes,
                width=prev.width,
                height=prev.height,
                captured_at=time.time(),
                digest=prev.digest,
                source_width=source_width,
                source_height=source_height,
                skipped_duplicate=True,
                application_name=app,
                title=title,
            )
            self.stats.captured += 1
            self.stats.duplicates += 1
            return dup_frame

        encode_started = time.perf_counter()
        scaled = downscale_image(image, self.max_width, self.max_height)
        jpeg = _encode_jpeg(scaled, quality=self.jpeg_quality)
        digest = frame_digest(jpeg)
        self.stats.last_encode_ms = round((time.perf_counter() - encode_started) * 1000.0, 2)
        now = time.monotonic()
        duplicate = digest == self._last_digest and (now - self._last_emit) < self.heartbeat_seconds
        frame = Frame(
            jpeg_bytes=jpeg,
            width=scaled.size[0],
            height=scaled.size[1],
            captured_at=time.time(),
            digest=digest,
            source_width=source_width,
            source_height=source_height,
            skipped_duplicate=duplicate,
            application_name=app,
            title=title,
        )
        self.stats.captured += 1
        if duplicate:
            self._last_thumb = thumb
            self.stats.duplicates += 1
            return frame
        self._last_digest = digest
        self._last_thumb = thumb
        self._last_emit = now
        self.stats.emitted += 1
        self.stats.last_emit_at = now
        with self._lock:
            self._latest = frame
        self.frame_event.set()
        if self.on_frame is not None:
            self.on_frame(frame)
        return frame

    def start(self) -> None:
        if not self._consent:
            raise LiveCaptureError("Live capture requires explicit session consent.")
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.stats = CaptureStats(started_at=time.monotonic())
        self._thread = threading.Thread(target=self._run, name="cherry-live-capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.frame_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None
        closer = getattr(self.source, "close", None)
        if callable(closer):
            closer()

    def _effective_fps(self, idle_streak: int) -> float:
        fps = self.target_fps
        if os.getenv("VOSI_LITE_MODE", "true").strip().lower() not in {"0", "false", "no", "off"}:
            fps = min(fps, 4.0)
        if idle_streak >= 6:
            fps = min(fps, 0.5)
        elif idle_streak >= 3:
            fps = min(fps, 1.0)
        pressure = _resource_pressure_level()
        if pressure == "critical":
            fps = min(fps, 0.25)
        elif pressure == "high":
            fps = min(fps, 0.5)
        elif pressure == "moderate":
            fps = min(fps, 2.0)
        return max(0.25, fps)

    def _run(self) -> None:
        idle_streak = 0
        while not self._stop.is_set():
            started = time.monotonic()
            frame = None
            try:
                if self._consent and not self._paused:
                    frame = self.capture_once()
                    self.last_error = None if self.last_error != "sensitive_foreground" else self.last_error
            except LiveCaptureError as exc:
                self.last_error = str(exc)
            except Exception as exc:  # pragma: no cover - defensive around OS grabbers
                self.last_error = type(exc).__name__
            if frame is not None and frame.skipped_duplicate:
                idle_streak += 1
            else:
                idle_streak = 0
            interval = 1.0 / self._effective_fps(idle_streak)
            remaining = interval - (time.monotonic() - started)
            if remaining > 0:
                self._stop.wait(remaining)
