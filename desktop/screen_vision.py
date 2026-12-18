"""Consent-gated, foreground-window-only OCR for Windows screen understanding."""
from __future__ import annotations

import ctypes
import os
import re
from typing import Any


class ScreenVisionError(RuntimeError):
    pass


_SENSITIVE_OCR_PATTERNS = (
    re.compile(r"(?i)\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16})\b"),
    re.compile(r"(?i)\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b(?:private key|seed phrase|recovery phrase|secret key)\b"),
    re.compile(r"(?i)\b(?:one[- ]time password|one[- ]time code|verification code|security code|otp)\s*[:#-]?\s*[0-9]{4,8}\b"),
    re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    re.compile(r"(?i)\b(?:password|passcode|passphrase|pin)\s*[:=]\s*[^\s,;]{3,}"),
    re.compile(r"(?i)\b(?:api[_ -]?key|access[_ -]?token|client[_ -]?secret)\s*[:=]\s*[A-Za-z0-9._~+/-]{12,}"),
)


def contains_sensitive_ocr_content(value: str) -> bool:
    """Detect high-confidence secret/token patterns before OCR text leaves the PC."""
    if not isinstance(value, str) or not value:
        return False
    if any(pattern.search(value) for pattern in _SENSITIVE_OCR_PATTERNS):
        return True

    # Payment card candidates are accepted only when the Luhn checksum matches.
    for candidate in re.findall(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", value):
        digits = re.sub(r"\D", "", candidate)
        if not 13 <= len(digits) <= 19:
            continue
        checksum = 0
        parity = len(digits) % 2
        for index, char in enumerate(digits):
            number = int(char)
            if index % 2 == parity:
                number *= 2
                if number > 9:
                    number -= 9
            checksum += number
        if checksum % 10 == 0:
            return True
    return False


def parse_ocr_data(
    data: dict[str, Any],
    scale: float = 1.0,
    max_chars: int = 4000,
    max_regions: int = 30,
    min_confidence: float = 35.0,
) -> tuple[str, list[dict[str, Any]]]:
    """Normalize Tesseract word boxes, filter low-confidence noise and bound output."""
    if scale <= 0 or max_chars < 1 or max_regions < 1:
        raise ValueError("OCR output bounds and scale must be positive.")
    regions: list[dict[str, Any]] = []
    words: list[str] = []
    total = 0
    texts = data.get("text", [])
    confidences = data.get("conf", [])
    for index, raw in enumerate(texts):
        word = str(raw).strip()[:64]
        try:
            confidence = float(confidences[index])
            x, y, width, height = (
                int(round(int(data[key][index]) / scale))
                for key in ("left", "top", "width", "height")
            )
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if not word or confidence < min_confidence or total + len(word) > max_chars:
            continue
        if width <= 0 or height <= 0:
            continue
        regions.append({
            "text": word,
            "confidence": round(max(0.0, min(100.0, confidence)), 1),
            "bounds": {"left": x, "top": y, "right": x + width, "bottom": y + height},
            "coordinate_space": "window_relative_pixels",
        })
        words.append(word)
        total += len(word) + 1
        if len(regions) >= max_regions:
            break
    return " ".join(words)[:max_chars], regions


def capture_foreground_ocr(app_metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return bounded local OCR for the active window; never persist the screenshot."""
    if os.name != "nt":
        raise ScreenVisionError("Visual screen capture is available only on Windows.")
    try:
        from PIL import Image, ImageGrab, ImageOps
        import csv
        import io
        import subprocess
        from ctypes import wintypes
    except ImportError as exc:
        raise ScreenVisionError(
            "Install the Pillow dependency and the Tesseract OCR engine to use visual understanding."
        ) from exc

    tesseract_command = os.getenv("TESSERACT_CMD", "").strip() or "tesseract"
    try:
        version = subprocess.run(
            [tesseract_command, "--version"], capture_output=True, text=True,
            timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScreenVisionError(
            "Tesseract OCR engine was not found. Install it and add tesseract.exe to PATH, or set TESSERACT_CMD to its full path."
        ) from exc
    if version.returncode != 0:
        raise ScreenVisionError("Tesseract OCR engine failed its startup check.")

    language = os.getenv("TESSERACT_LANG", "eng").strip() or "eng"
    if not re.fullmatch(r"[A-Za-z0-9_+.-]{1,64}", language):
        raise ScreenVisionError("TESSERACT_LANG contains unsupported characters.")
    try:
        language_result = subprocess.run(
            [tesseract_command, "--list-langs"], capture_output=True, text=True,
            timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScreenVisionError("Tesseract language data could not be checked.") from exc
    installed_languages = set(language_result.stdout.splitlines()[1:]) if language_result.returncode == 0 else set()
    missing_languages = [item for item in language.split("+") if item not in installed_languages]
    if missing_languages:
        raise ScreenVisionError(
            "Missing Tesseract language data: " + ", ".join(missing_languages)
            + ". Install the matching traineddata files or choose an installed TESSERACT_LANG."
        )

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        raise ScreenVisionError("No foreground application is available.")
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        raise ScreenVisionError("The foreground window is hidden or minimized; restore it before screen capture.")
    title_buffer = ctypes.create_unicode_buffer(512)
    title_length = user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    title = title_buffer.value[:max(0, title_length)].strip()
    if not title or "cherry ai" in title.casefold() or "vosi" in title.casefold():
        raise ScreenVisionError("Refusing to capture CHERRY AI or an unidentified window.")

    # Conservative local heuristic: known credential/payment windows are not
    # eligible for capture, even if the user would otherwise approve the prompt.
    from desktop.screen_privacy import is_sensitive_foreground_window
    application_name = str((app_metadata or {}).get("application_name") or "")
    if is_sensitive_foreground_window(application_name, title):
        raise ScreenVisionError(
            "Refusing to capture a privacy-sensitive or unidentified foreground window. "
            "Switch to a non-sensitive app and try again."
        )

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ScreenVisionError("Foreground window bounds could not be read.")
    left, top, right, bottom = map(int, (rect.left, rect.top, rect.right, rect.bottom))
    width, height = right - left, bottom - top
    if width < 80 or height < 60 or width > 7680 or height > 4320 or width * height > 20_000_000:
        raise ScreenVisionError("Foreground window dimensions exceed safe capture bounds.")

    metadata_disclosure = ""
    if isinstance(app_metadata, dict) and app_metadata.get("application_name"):
        if str(app_metadata.get("window_title") or "") != title:
            raise ScreenVisionError("Foreground application changed before OCR consent; capture cancelled.")
        metadata_disclosure = (
            f' The app executable name "{str(app_metadata["application_name"])[:128]}" and window bounds '
            "are also included in the returned task context."
        )
    prompt = (
        f'Capture "{title}" temporarily for local OCR? The screenshot is passed to the local OCR engine through stdin and is discarded. '
        "Up to 4,000 OCR characters and 30 text regions are sent to CHERRY AI and retained "
        "in this task receipt for up to one hour."
        + metadata_disclosure
        + " Do not continue if sensitive information is visible."
    )
    flags = 0x00000004 | 0x00000030 | 0x00040000
    if user32.MessageBoxW(hwnd, prompt, "Approve CHERRY AI visual screen understanding", flags) != 6:
        raise ScreenVisionError("Local Windows user declined visual screen capture.")
    if user32.GetForegroundWindow() != hwnd:
        raise ScreenVisionError("Foreground app changed after approval; capture cancelled.")

    image = None
    processed = None
    try:
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        if user32.GetForegroundWindow() != hwnd:
            raise ScreenVisionError("Foreground app changed after capture; screenshot discarded.")
        gray = ImageOps.grayscale(image)
        processed = ImageOps.autocontrast(gray)
        gray.close()
        scale = 1.5 if image.width * image.height <= 8_000_000 else 1.0
        if scale > 1:
            enlarged = processed.resize(
                (int(processed.width * scale), int(processed.height * scale)),
                Image.Resampling.LANCZOS,
            )
            processed.close()
            processed = enlarged
        # Feed PNG bytes through stdin: pytesseract's normal helper writes images
        # to temporary files, so invoke the fixed local Tesseract CLI directly.
        image_buffer = io.BytesIO()
        processed.save(image_buffer, format="PNG")
        completed = subprocess.run(
            [tesseract_command, "stdin", "stdout", "--oem", "3", "--psm", "11", "-l", language, "tsv"],
            input=image_buffer.getvalue(), capture_output=True, timeout=15, check=False,
        )
        image_buffer.close()
        if completed.returncode != 0:
            raise ScreenVisionError("Tesseract OCR failed to process the active window.")
        rows = list(csv.DictReader(
            io.StringIO(completed.stdout.decode("utf-8", errors="replace")), delimiter="\t"
        ))
        # Inspect every OCR token before applying the UI transport limits. A secret
        # near the end of a dense window must not be hidden by the 30-region cap.
        complete_ocr_text = " ".join(str(row.get("text", "")) for row in rows)
        if contains_sensitive_ocr_content(complete_ocr_text):
            raise ScreenVisionError(
                "Screen text appears to contain a credential, one-time code, private key or payment-card number. "
                "OCR results were discarded; close or mask the sensitive content before trying again."
            )
        data = {
            "text": [row.get("text", "") for row in rows],
            "conf": [row.get("conf", "-1") for row in rows],
            "left": [row.get("left", "0") for row in rows],
            "top": [row.get("top", "0") for row in rows],
            "width": [row.get("width", "0") for row in rows],
            "height": [row.get("height", "0") for row in rows],
        }
        text, regions = parse_ocr_data(data, scale=scale, max_chars=4000, max_regions=30, min_confidence=35.0)
        if contains_sensitive_ocr_content(text):
            raise ScreenVisionError(
                "Screen text appears to contain a credential, one-time code, private key or payment-card number. "
                "OCR results were discarded; close or mask the sensitive content before trying again."
            )
        if user32.GetForegroundWindow() != hwnd:
            raise ScreenVisionError("Foreground app changed during OCR; results discarded.")
        return {
            "success": True,
            "observation": {
                "window_title": title[:200],
                "window_bounds": {"left": left, "top": top, "right": right, "bottom": bottom},
                "coordinate_space": "window_relative_pixels",
                "text": text,
                "regions": regions,
                "region_count": len(regions),
                "method": "foreground_window_local_tesseract_ocr",
                "screenshot_retained": False,
                "limitations": "OCR can misread text and does not verify application state. Review observations before acting.",
            },
        }
    finally:
        if processed is not None:
            processed.close()
        if image is not None:
            image.close()
