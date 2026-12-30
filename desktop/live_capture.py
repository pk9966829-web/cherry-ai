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
    rgb = image.convert("RGB")
    rgb.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def downscale_image(image: Any, max_width: int = 1280, max_height: int = 720) -> Any:
    if max_width < 16 or max_height < 16:
        raise ValueError("Downscale bounds must be at least 16 pixels.")
    clone = image.copy()
    clone.thumbnail((max_width, max_height))
    return clone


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


class WindowsFrameSource:
    """mss when available, otherwise Pillow ImageGrab, with monitor/DPI metadata."""

    def grab(self) -> tuple[Any, dict[str, Any]]:
        if os.name != "nt":
            raise LiveCaptureError("Live Windows capture is available only on Windows.")
        image = _grab_windows_image()
        metadata = _windows_foreground_metadata()
        from desktop.live_monitors import current_layout

        metadata["layout"] = current_layout()
        return image, metadata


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
        try:
            from PIL import ImageGrab
        except ImportError as exc:
            raise LiveCaptureError("Install Pillow to capture the desktop.") from exc
        return ImageGrab.grab(all_screens=True)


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
        try:
            import psutil

            app = psutil.Process(int(pid.value)).name()
        except Exception:
            app = ""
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

    def fps(self, now: float | None = None) -> float:
        stamp = time.monotonic() if now is None else now
        elapsed = max(0.001, stamp - self.started_at) if self.started_at else 0.001
        return round(self.emitted / elapsed, 2)


class LiveCapturePipeline:
    """Background capture at a target FPS after explicit session consent."""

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
    ) -> None:
        if not 1.0 <= float(target_fps) <= 30.0:
            raise ValueError("target_fps must be between 1 and 30.")
        self.source = source or default_frame_source()
        self.target_fps = float(target_fps)
        self.max_width = max_width
        self.max_height = max_height
        self.heartbeat_seconds = heartbeat_seconds
        self.private_mode = private_mode
        self.target_app = target_app
        self.on_frame = on_frame
        self._consent = False
        self._paused = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self._last_digest = ""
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
        scaled = downscale_image(image, self.max_width, self.max_height)
        jpeg = _encode_jpeg(scaled)
        digest = frame_digest(jpeg)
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
            self.stats.duplicates += 1
            return frame
        self._last_digest = digest
        self._last_emit = now
        self.stats.emitted += 1
        self.stats.last_emit_at = now
        with self._lock:
            self._latest = frame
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
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None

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
            fps = self.target_fps
            if os.getenv("VOSI_LITE_MODE", "true").strip().lower() not in {"0", "false", "no", "off"}:
                fps = min(fps, 4.0)
            if idle_streak >= 3:
                fps = min(fps, 2.0)
            interval = 1.0 / max(1.0, fps)
            remaining = interval - (time.monotonic() - started)
            if remaining > 0:
                self._stop.wait(remaining)
