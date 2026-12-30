# CHERRY AI lightweight performance

Measured on this Linux cloud VM, not on the owner's Windows PC. Capture here uses the fake frame source. Windows capture, Tauri windows, and a local GPU can change the numbers.

## What was slow

| Check | Before |
| --- | --- |
| Backend import of `main` | 3289 ms, about 100 MB RSS |
| Backend ready on port 8001 | 3575 ms |
| Idle backend CPU / RSS | 0.40% CPU, 113296 KB, 2 threads |
| Live loop CPU / RSS | 2.20% CPU, 113316 KB, 5 threads |
| `GET /live/status` | 8–42 ms, and each call probed the model endpoint |
| Live panel polling | two status requests every 400 ms, including while stopped |
| Overlay polling | every 200 ms |
| `index.html` | 236885 bytes, plus the Tailwind CDN script |
| Guide overlay | shown at Tauri startup |

Backend idle CPU was already low. The hang risk was the always-visible live panel probing the model on every status poll, plus capture and planner retries while the loop was running.

## What changed

- Lite mode is the default (`VOSI_LITE_MODE=true`). Live start defaults to 4 FPS, and capture drops to 2 FPS after the screen stays unchanged.
- Model reachability is cached for 8 seconds, so status polls do not hit the provider every time.
- The live panel makes one status request, every 1600 ms while stopped and every 700 ms while running.
- The overlay polls every 500 ms.
- The planner waits at least 1 second after a degraded model result.
- The click-guide overlay stays hidden until guidance asks for it.
- `scripts/start-live.ps1` and `scripts/start-lite.ps1` start uvicorn without `--reload`.
- `scripts/perf_benchmark.py` records startup, idle CPU, RSS, and live CPU. CI runs it through `backend/tests/test_perf_benchmark.py`.

## After

Fresh backend process from `scripts/perf_benchmark.py`:

| Check | After |
| --- | --- |
| Backend ready | 2721.6 ms |
| Idle CPU / RSS | 0.0% CPU, 106892 KB |
| Live loop CPU / RSS | 1.5% CPU, 110048 KB |
| `index.html` | 236885 bytes |

Idle CPU moved from 0.40% to 0.0% on this VM. Live-loop CPU moved from 2.20% to 1.5%. Startup moved from 3575 ms to 2721.6 ms. The before startup sample and the after sample were separate process starts, so treat the startup change as indicative.

## Windows check

On the owner's PC, start with `scripts/start-lite.ps1`, leave the live loop stopped, and confirm Task Manager stays near idle. Then start the live loop and confirm capture slows when the screen is still. Toggle Lite mode off only if the owner wants the higher capture rate.
