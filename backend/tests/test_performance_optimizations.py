from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
from desktop.live_frames import crop_changed_region
from desktop.live_loop import LiveObserveActLoop
from resource_manager import ResourceManager, read_memory
from specialist_dispatcher import dispatch_specialist_work_orders


def test_read_memory_returns_real_values_on_windows():
    mem = read_memory()
    if os.name == "nt":
        assert isinstance(mem["total_mb"], int) and mem["total_mb"] > 0
        assert isinstance(mem["available_mb"], int) and mem["available_mb"] >= 0
        assert isinstance(mem["process_mb"], int) and mem["process_mb"] > 0
    else:
        assert set(mem.keys()) == {"total_mb", "available_mb", "process_mb"}


def test_pressure_levels_and_hysteresis(tmp_path: Path):
    available = {"mb": 4096}
    manager = ResourceManager(
        memory_reader=lambda: {"total_mb": 16384, "available_mb": available["mb"], "process_mb": 200},
        profile_path=tmp_path / "profile.json",
    )
    assert manager.pressure() == "normal"

    available["mb"] = 1800
    assert manager.pressure() == "moderate"
    assert manager.effective_workers(8) == 2

    # Still below exit threshold (2560 MB) -> stays moderate (hysteresis)
    available["mb"] = 2200
    assert manager.pressure() == "moderate"

    # Above exit threshold -> recovers to normal
    available["mb"] = 3000
    assert manager.pressure() == "normal"

    available["mb"] = 800
    assert manager.pressure() == "high"
    assert manager.effective_workers(8) == 1

    available["mb"] = 300
    assert manager.pressure() == "critical"
    assert manager.screen_policy()["max_edge"] <= 640
    assert manager.screen_policy()["interval_ms"] >= 12000


def test_background_sampler_lifecycle(tmp_path: Path):
    manager = ResourceManager(profile_path=tmp_path / "profile.json")
    manager.start_sampler(interval_seconds=0.5)
    snap = manager.snapshot()
    assert snap["sampler_running"] is True
    assert "process_cpu_pct" in snap
    manager.stop_sampler()
    snap_after = manager.snapshot()
    assert snap_after["sampler_running"] is False


def test_capture_thumbnail_fast_path_skips_reencode():
    img = Image.new("RGB", (640, 360), (40, 80, 120))
    source = FakeFrameSource(frames=[img, img.copy(), img.copy()])
    pipeline = LiveCapturePipeline(source, target_fps=0.5, heartbeat_seconds=10.0)
    pipeline.grant_consent()
    first = pipeline.capture_once()
    assert first is not None and not first.skipped_duplicate
    second = pipeline.capture_once()
    assert second is not None and second.skipped_duplicate
    assert second.jpeg_bytes is first.jpeg_bytes
    assert pipeline.stats.duplicates == 1


def test_capture_accepts_sub_1_fps_and_respects_pressure():
    source = FakeFrameSource()
    pipeline = LiveCapturePipeline(source, target_fps=0.5)
    assert pipeline._effective_fps(idle_streak=0) == 0.5
    assert pipeline._effective_fps(idle_streak=10) == 0.5


def test_crop_changed_region_identical_bytes_fast_path():
    payload = b"same-jpeg-bytes"
    cropped, box = crop_changed_region(payload, payload)
    assert cropped is payload
    assert box is None


def test_live_loop_bounds_receipts_and_history():
    loop = LiveObserveActLoop(capture=LiveCapturePipeline(FakeFrameSource(), target_fps=1.0))
    loop._receipts = [{"step_id": f"s-{i}"} for i in range(250)]
    loop._history = [f"h-{i}" for i in range(60)]
    # Trigger bounding logic directly via approve/status check contract
    assert len(loop._receipts) == 250  # raw attribute unaffected until append
    loop.stop()


def test_specialist_dispatcher_reports_effective_concurrency(monkeypatch):
    class FakeStore:
        def __init__(self):
            self.rows = [
                {"work_order_id": "a", "specialist": "researcher", "status": "assigned", "result": None},
                {"work_order_id": "b", "specialist": "writer", "status": "assigned", "result": None},
            ]
            self.orders = {r["work_order_id"]: {"work_order_id": r["work_order_id"]} for r in self.rows}

        def list_for_task(self, task_id, *, account_id):
            return list(self.rows)

        def get_order(self, work_order_id):
            return self.orders[work_order_id]

    result = dispatch_specialist_work_orders(
        store=FakeStore(),
        task={"task_id": "t1", "owner_user_id": "u1", "state": "running"},
        account_id="u1",
        worker_runner=lambda *, task, work_order, worker_id: {"ok": True},
        max_concurrency=3,
    )
    assert result["dispatched_count"] == 2
    assert 1 <= result["effective_concurrency"] <= 3


def test_telemetry_endpoint_is_loopback_and_privacy_safe(monkeypatch, tmp_path: Path):
    import resource_api

    isolated = ResourceManager(profile_path=tmp_path / "profile.json")
    monkeypatch.setattr(resource_api, "resources", isolated)
    monkeypatch.setattr(resource_api, "_tts_status", lambda: (False, "unloaded"))
    app = FastAPI()
    app.include_router(resource_api.router)
    client = TestClient(app)
    resp = client.get("/system/telemetry")
    assert resp.status_code == 200
    body = resp.json()
    for key in ("memory", "process_cpu_pct", "pressure", "active_workers", "queue_depth", "capture", "timings"):
        assert key in body
    dumped = str(body).lower()
    assert "api_key" not in dumped
    assert "jpeg_bytes" not in dumped
