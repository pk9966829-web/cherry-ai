"""Crop planner images to the changed region when a previous frame exists."""
from __future__ import annotations

import io
from typing import Any


def crop_changed_region(previous_jpeg: bytes | None, current_jpeg: bytes, *, pad: int = 24) -> tuple[bytes, dict[str, int] | None]:
    if not previous_jpeg or not current_jpeg or previous_jpeg == current_jpeg:
        return current_jpeg, None
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return current_jpeg, None
    try:
        with Image.open(io.BytesIO(previous_jpeg)) as prev_raw, Image.open(io.BytesIO(current_jpeg)) as curr_raw:
            if prev_raw.size != curr_raw.size:
                return current_jpeg, None
            before = prev_raw if prev_raw.mode == "RGB" else prev_raw.convert("RGB")
            after = curr_raw if curr_raw.mode == "RGB" else curr_raw.convert("RGB")
            diff = ImageChops.difference(before, after)
            bbox = diff.getbbox()
            if not bbox:
                return current_jpeg, None
            left = max(0, bbox[0] - pad)
            top = max(0, bbox[1] - pad)
            right = min(after.size[0], bbox[2] + pad)
            bottom = min(after.size[1], bbox[3] + pad)
            area = (right - left) * (bottom - top)
            full = after.size[0] * after.size[1]
            if area <= 0 or area > full * 0.72:
                return current_jpeg, None
            crop = after.crop((left, top, right, bottom))
            out = io.BytesIO()
            crop.save(out, format="JPEG", quality=70)
            return out.getvalue(), {"left": left, "top": top, "right": right, "bottom": bottom}
    except Exception:
        return current_jpeg, None
