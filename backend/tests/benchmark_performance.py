#!/usr/bin/env python3
"""
Performance benchmark script for CHERRY AI.
Measures key performance metrics to quantify optimization improvements.
"""
import asyncio
import time
import psutil
import os
import sys
import statistics
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from desktop.live_capture import LiveCapturePipeline
from backend.resource_manager import ResourceManager


async def benchmark_capture_pipeline():
    """Benchmark screen capture pipeline FPS and latency."""
    print("\n=== Screen Capture Pipeline Benchmark ===")
    
    pipeline = LiveCapturePipeline(monitor_index=0)
    await pipeline.start()
    
    # Warm up
    for _ in range(5):
        await pipeline.capture_once()
        await asyncio.sleep(0.1)
    
    # Measure FPS under load
    frames_captured = 0
    latencies = []
    start_time = time.perf_counter()
    test_duration = 5.0  # seconds
    
    while time.perf_counter() - start_time < test_duration:
        frame_start = time.perf_counter()
        frame = await pipeline.capture_once()
        frame_end = time.perf_counter()
        
        if frame:
            frames_captured += 1
            latencies.append((frame_end - frame_start) * 1000)  # ms
        
        await asyncio.sleep(0.01)  # Small delay to not overwhelm
    
    elapsed = time.perf_counter() - start_time
    fps = frames_captured / elapsed if elapsed > 0 else 0
    
    await pipeline.stop()
    
    print(f"  Frames captured: {frames_captured}")
    print(f"  Elapsed time: {elapsed:.2f}s")
    print(f"  Average FPS: {fps:.2f}")
    if latencies:
        print(f"  Latency (ms) - min: {min(latencies):.2f}, max: {max(latencies):.2f}, avg: {statistics.mean(latencies):.2f}, p95: {statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else max(latencies):.2f}")
    
    return {
        "fps": fps,
        "latency_avg_ms": statistics.mean(latencies) if latencies else 0,
        "latency_p95_ms": statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else (max(latencies) if latencies else 0),
    }


async def benchmark_resource_manager():
    """Benchmark resource manager pressure response."""
    print("\n=== Resource Manager Pressure Response Benchmark ===")
    
    rm = ResourceManager()
    await rm.start()
    
    # Test adaptive FPS under different pressure levels
    results = {}
    
    # Simulate memory pressure by adjusting available memory calculation
    # We'll test the policy calculation directly
    
    # Test 1: Low pressure (plenty of memory)
    policy = rm.screen_policy()
    results["low_pressure"] = {
        "interval_sec": policy.interval_sec,
        "quality": policy.quality,
        "max_fps": policy.max_fps,
    }
    print(f"  Low pressure policy: interval={policy.interval_sec:.3f}s, quality={policy.quality}, max_fps={policy.max_fps}")
    
    await rm.stop()
    return results


async def benchmark_startup_time():
    """Benchmark backend startup time."""
    print("\n=== Backend Startup Time Benchmark ===")
    
    import subprocess
    
    # Measure cold start
    start = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-c", "from backend.main import app; print('OK')"],
        cwd=str(Path(__file__).parent.parent),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout, stderr = proc.communicate()
    elapsed = time.perf_counter() - start
    
    print(f"  Cold start time: {elapsed:.3f}s")
    if proc.returncode != 0:
        print(f"  Warning: Non-zero exit code {proc.returncode}")
        print(f"  stderr: {stderr.decode()[:200]}")
    
    return {"cold_start_sec": elapsed}


async def benchmark_memory_usage():
    """Benchmark memory usage at idle and under load."""
    print("\n=== Memory Usage Benchmark ===")
    
    process = psutil.Process(os.getpid())
    
    # Baseline memory
    process.memory_info()  # Prime the pump
    await asyncio.sleep(0.1)
    baseline = process.memory_info().rss / (1024 * 1024)  # MB
    
    # Simulate load - create capture pipeline
    pipeline = LiveCapturePipeline(monitor_index=0)
    await pipeline.start()
    
    # Capture some frames
    for _ in range(20):
        await pipeline.capture_once()
        await asyncio.sleep(0.05)
    
    under_load = process.memory_info().rss / (1024 * 1024)  # MB
    
    await pipeline.stop()
    await asyncio.sleep(0.2)
    
    after_cleanup = process.memory_info().rss / (1024 * 1024)  # MB
    
    print(f"  Baseline memory: {baseline:.1f} MB")
    print(f"  Under load: {under_load:.1f} MB")
    print(f"  After cleanup: {after_cleanup:.1f} MB")
    print(f"  Load delta: {under_load - baseline:.1f} MB")
    print(f"  Cleanup effectiveness: {under_load - after_cleanup:.1f} MB freed")
    
    return {
        "baseline_mb": baseline,
        "under_load_mb": under_load,
        "after_cleanup_mb": after_cleanup,
        "load_delta_mb": under_load - baseline,
        "cleanup_freed_mb": under_load - after_cleanup,
    }


async def benchmark_thumbnail_dedup():
    """Benchmark thumbnail deduplication speed."""
    print("\n=== Thumbnail Deduplication Benchmark ===")
    
    pipeline = LiveCapturePipeline(monitor_index=0)
    await pipeline.start()
    
    # First capture (always processed)
    start = time.perf_counter()
    frame1 = await pipeline.capture_once()
    first_capture_ms = (time.perf_counter() - start) * 1000
    
    # Capture identical frame (should be detected as duplicate)
    start = time.perf_counter()
    frame2 = await pipeline.capture_once()
    duplicate_capture_ms = (time.perf_counter() - start) * 1000
    
    # Capture different frame (force different by waiting)
    await asyncio.sleep(0.5)
    start = time.perf_counter()
    frame3 = await pipeline.capture_once()
    different_capture_ms = (time.perf_counter() - start) * 1000
    
    await pipeline.stop()
    
    is_duplicate = frame2 is None  # Duplicate frames return None
    
    print(f"  First capture: {first_capture_ms:.2f} ms")
    print(f"  Duplicate detection: {duplicate_capture_ms:.2f} ms (is_duplicate={is_duplicate})")
    print(f"  Different frame: {different_capture_ms:.2f} ms")
    print(f"  Speedup from dedup: {first_capture_ms / duplicate_capture_ms:.1f}x" if duplicate_capture_ms > 0 else "N/A")
    
    return {
        "first_capture_ms": first_capture_ms,
        "duplicate_capture_ms": duplicate_capture_ms,
        "different_capture_ms": different_capture_ms,
        "dedup_speedup": first_capture_ms / duplicate_capture_ms if duplicate_capture_ms > 0 else 0,
        "duplicate_detected": is_duplicate,
    }


async def run_all_benchmarks():
    """Run all benchmarks and return results."""
    print("=" * 60)
    print("CHERRY AI Performance Benchmark")
    print("=" * 60)
    
    results = {}
    
    try:
        results["capture_pipeline"] = await benchmark_capture_pipeline()
    except Exception as e:
        print(f"  ERROR in capture pipeline benchmark: {e}")
        results["capture_pipeline"] = {"error": str(e)}
    
    try:
        results["resource_manager"] = await benchmark_resource_manager()
    except Exception as e:
        print(f"  ERROR in resource manager benchmark: {e}")
        results["resource_manager"] = {"error": str(e)}
    
    try:
        results["startup_time"] = await benchmark_startup_time()
    except Exception as e:
        print(f"  ERROR in startup time benchmark: {e}")
        results["startup_time"] = {"error": str(e)}
    
    try:
        results["memory_usage"] = await benchmark_memory_usage()
    except Exception as e:
        print(f"  ERROR in memory usage benchmark: {e}")
        results["memory_usage"] = {"error": str(e)}
    
    try:
        results["thumbnail_dedup"] = await benchmark_thumbnail_dedup()
    except Exception as e:
        print(f"  ERROR in thumbnail dedup benchmark: {e}")
        results["thumbnail_dedup"] = {"error": str(e)}
    
    # Summary
    print("\n" + "=" * 60)
    print("BENCHMARK SUMMARY")
    print("=" * 60)
    
    for category, data in results.items():
        if "error" in data:
            print(f"  {category}: FAILED - {data['error']}")
        else:
            print(f"  {category}: OK")
            for key, value in data.items():
                if isinstance(value, float):
                    print(f"    {key}: {value:.3f}")
                else:
                    print(f"    {key}: {value}")
    
    return results


if __name__ == "__main__":
    asyncio.run(run_all_benchmarks())