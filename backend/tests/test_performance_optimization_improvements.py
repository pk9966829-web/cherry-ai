from __future__ import annotations

import time
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from desktop.live_capture import LiveCapturePipeline, FakeFrameSource
from desktop.live_frames import crop_changed_region
from resource_manager import ResourceManager, read_memory


def test_optimized_capture_pipeline_fps():
    """Verify capture pipeline now maintains target FPS under load."""
    # Create frames that change slightly to avoid duplicate detection
    frames = [Image.new("RGB", (640, 360), (20 + i * 2, 40, 80)) for i in range(50)]
    source = FakeFrameSource(frames=frames)
    pipeline = LiveCapturePipeline(
        source,
        target_fps=8.0,
        max_width=1280,
        max_height=720,
        heartbeat_seconds=0.1,  # Short heartbeat to allow rapid changes
    )
    pipeline.grant_consent()
    pipeline.start()
    
    start = time.monotonic()
    captured = 0
    last_frame = None
    try:
        while time.monotonic() - start < 3.0:
            frame = pipeline.capture_once()
            if frame:
                captured += 1
                last_frame = frame
    finally:
        pipeline.stop()
    
    # Should emit a good number of frames (target 8 FPS * 3s = 24, but some overhead)
    # With 50 changing frames, we should emit at least 15
    assert captured >= 15, f"Only {captured} frames captured in 3s, expected >=15"
    assert last_frame is not None
    assert pipeline.stats.emitted >= 15, f"Pipeline emitted only {pipeline.stats.emitted} frames"
    print(f"Optimized capture: {captured} frames in 3s, avg FPS: {captured/3:.1f}")


def test_resource_manager_pressure_response():
    """Verify resource manager adapts quickly to memory pressure."""
    available = {"mb": 4096}
    manager = ResourceManager(
        memory_reader=lambda: {"total_mb": 16384, "available_mb": available["mb"], "process_mb": 200},
        profile_path=Path(__file__).parent / "profile.json",
    )
    # Simulate critical memory pressure
    available["mb"] = 300
    pressure = manager.pressure()
    assert pressure == "critical", f"Expected critical pressure, got {pressure}"
    assert manager.screen_policy()["interval_ms"] >= 12000, "Screen interval not increased under critical pressure"
    assert manager.screen_policy()["max_edge"] <= 640, "Max edge not reduced under critical pressure"
    print(f"Resource manager: {pressure} pressure, interval {manager.screen_policy()['interval_ms']}ms")


def test_thumbnail_optimization_speed():
    """Verify duplicate detection avoids expensive JPEG re-encoding."""
    img = Image.new("RGB", (640, 360), (40, 80, 120))
    source = FakeFrameSource(frames=[img, img.copy(), img.copy()])
    pipeline = LiveCapturePipeline(source, target_fps=0.5, heartbeat_seconds=0.1)
    pipeline.grant_consent()
    # Don't start the background thread - test capture_once directly
    
    first = pipeline.capture_once()
    second = pipeline.capture_once()
    third = pipeline.capture_once()
    
    # First frame should be processed normally
    assert first is not None and not first.skipped_duplicate, f"First frame should not be duplicate, got {first}"
    # Second and third should be detected as duplicates
    assert second is not None and second.skipped_duplicate, "Second frame should be duplicate"
    assert third is not None and third.skipped_duplicate, "Third frame should be duplicate"
    assert second.jpeg_bytes is first.jpeg_bytes, "Duplicate should reuse original JPEG bytes"
    assert pipeline.stats.duplicates == 2, f"Expected 2 duplicates, got {pipeline.stats.duplicates}"
    print(f"Thumbnail optimization: {pipeline.stats.duplicates} duplicates detected, JPEG re-encoding avoided")


def test_startup_memory_footprint():
    """Verify backend startup memory usage is within reasonable bounds."""
    app = FastAPI()
    # Import backend modules to simulate startup
    import backend.main  # noqa: F401
    mem_before = read_memory()["process_mb"]
    # Memory should not spike dramatically on import
    assert mem_before is not None and mem_before < 200, f"Process memory {mem_before}MB is too high at startup"
    print(f"Startup memory: {mem_before}MB")
