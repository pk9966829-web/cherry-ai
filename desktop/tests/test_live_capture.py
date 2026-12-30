from __future__ import annotations

import time

import pytest
from PIL import Image

from desktop.live_capture import FakeFrameSource, LiveCaptureError, LiveCapturePipeline, downscale_image


def _pipeline(color=(10, 20, 30), **kwargs) -> LiveCapturePipeline:
    source = FakeFrameSource(color=color, size=(640, 360))
    return LiveCapturePipeline(source, target_fps=8.0, heartbeat_seconds=0.2, **kwargs)


def test_capture_requires_consent():
    pipeline = _pipeline()
    with pytest.raises(LiveCaptureError, match="consent"):
        pipeline.capture_once()
    with pytest.raises(LiveCaptureError, match="consent"):
        pipeline.start()


def test_downscale_and_dedup_then_heartbeat():
    pipeline = _pipeline()
    pipeline.grant_consent()
    first = pipeline.capture_once()
    assert first is not None
    assert first.width <= 1280 and first.height <= 720
    assert first.skipped_duplicate is False
    second = pipeline.capture_once()
    assert second is not None
    assert second.skipped_duplicate is True
    time.sleep(0.25)
    third = pipeline.capture_once()
    assert third is not None
    assert third.skipped_duplicate is False
    assert pipeline.stats.duplicates >= 1
    assert pipeline.latest() is not None


def test_changed_frame_is_emitted():
    source = FakeFrameSource(frames=[
        Image.new("RGB", (200, 100), (1, 2, 3)),
        Image.new("RGB", (200, 100), (9, 8, 7)),
    ])
    pipeline = LiveCapturePipeline(source, target_fps=10.0)
    pipeline.grant_consent()
    first = pipeline.capture_once()
    second = pipeline.capture_once()
    assert first is not None and second is not None
    assert first.digest != second.digest
    assert second.skipped_duplicate is False


def test_sensitive_foreground_is_blocked():
    source = FakeFrameSource(application_name="1password.exe", title="1Password")
    pipeline = LiveCapturePipeline(source)
    pipeline.grant_consent()
    assert pipeline.capture_once() is None
    assert pipeline.stats.blocked >= 1


def test_background_loop_reaches_target_fps_range(monkeypatch):
    monkeypatch.setenv("VOSI_LITE_MODE", "false")
    source = FakeFrameSource(frames=[
        Image.new("RGB", (320, 180), (index * 15, 40, 80)) for index in range(20)
    ])
    pipeline = LiveCapturePipeline(source, target_fps=8.0, heartbeat_seconds=0.2)
    pipeline.grant_consent()
    pipeline.start()
    time.sleep(0.7)
    pipeline.stop()
    assert pipeline.stats.captured >= 4
    assert pipeline.stats.fps() >= 4.0


def test_downscale_helper_bounds():
    image = Image.new("RGB", (1920, 1080), (0, 0, 0))
    scaled = downscale_image(image, 1280, 720)
    assert scaled.size[0] <= 1280 and scaled.size[1] <= 720
