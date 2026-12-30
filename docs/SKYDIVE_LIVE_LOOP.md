# CHERRY AI live observe-act loop

This slice moves CHERRY AI toward a continuously watching computer-use assistant. A local NVIDIA Nemotron multimodal model is the planner. Existing safety contracts stay in force: capability allow-list, `plan_guard`, risk classification, observation barriers, approvals, native consent on the Windows executor, and signed receipts.

The live loop is a vertical slice. It does not replace the paired desktop executor. Preview mode records gated actions and never posts OS input. Drive-mode OS input still has to go through `DesktopExecutor.execute_step`.

## Architecture

```
Windows desktop / fake frame source
        │  consent required
        ▼
LiveCapturePipeline  (5–10+ FPS, downscale, JPEG, digest dedup, privacy masks)
        │
        ├── latest frame ──► overlay / panel status
        │
        ▼
Nemotron OpenAI-compatible planner  (or degrade with no invented actions)
        │  JSON watching + incremental steps
        ▼
live_safety.gate_live_steps
  allow-list → insert_observation_barriers → plan_guard → risk → approval hold
        │
        ├── held HIGH/CRITICAL steps wait for the floating panel
        ▼
ActionSink
  preview: RecordingActionSink (default)
  drive:   ExecutorActionSink → DesktopExecutor.execute_step
        │
        ▼
hashed or P-256 signed receipt  (screenshots never retained)
```

Capture, planning, and action run on separate threads. Capture keeps producing frames while the planner is waiting on the model and while an action is in flight.

Streaming voice is a transcript, not a second executor. The panel posts partial and final text to `/live/transcript`. The planner can start from a partial utterance once it is long enough to be useful.

The planner requests OpenAI-compatible SSE (`stream: true`) from the VOSI provider chain: NVIDIA first, then Groq, then local. Complete step objects are parsed as tokens arrive and still pass `gate_live_steps` before they can run. Partial or invalid JSON is ignored until a step object closes. Barge-in and Stop cancel the stream. If the endpoint returns ordinary JSON instead of SSE, the client reads that reply. 429/503 still back off.

## Audio input

NVIDIA's hosted chat schema for `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` lists `audio_url` and `input_audio` "when supported by the model schema", and SSE streaming on the same endpoint. This environment has no `VOSI_NVIDIA_API_KEY`, so a live hosted request was not sent. Direct audio stays off unless `VOSI_NVIDIA_AUDIO=true`. The default path remains transcript streaming through `/live/transcript` and `/live/audio` ASR.

## Model choice

Researched servable Nemotron multimodal models (late 2026):

| Model | Why it was considered | Fit for a local Windows brain |
| --- | --- | --- |
| **Nemotron 3 Nano Omni 30B-A3B** | Text, image, video, and audio in one model; OpenAI-compatible NIM/vLLM; workstation GPUs | **Default.** Omnimodal and practical to serve locally. |
| Nemotron 3.5 Super VL 120B-A12B | Stronger VL/agent accuracy, NIM + vLLM | Optional. Needs H200 / DGX Spark / multi-GPU class hardware. |
| Nemotron 3.5 Bolt 74B-A9B 24GB | Local VLM quantized for 24 GB | Optional if the PC has a 24 GB NVIDIA GPU and a Bolt-capable runtime. |
| Nemotron 3.5 Bolt E4B 4GB | Small conversational model | Not used as the vision brain; it is text-oriented. |

Default served name: `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`  
vLLM weight id: `nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-BF16`

Hosted NVIDIA API Catalog (`GET https://integrate.api.nvidia.com/v1/models`) currently lists both vision/omni ids:

- `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` (default)
- `nvidia/nemotron-3.5-super-vl-120b-a12b`

`nvidia/nemotron-3.5-bolt-e4b` is on the catalog but is not used as the vision brain.

The live loop reuses the existing VOSI provider chain. A working owner `.env` can stay unchanged:

```
VOSI_PROVIDER_CHAIN=nvidia,groq
VOSI_NVIDIA_API_KEY=
VOSI_NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
VOSI_NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
```

`nvidia/nemotron-3.5-lightning-30b-a3b` is text-only. Frames therefore use optional `VOSI_NVIDIA_VISION_MODEL`, which defaults to `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`. If that vision model is unavailable, the loop runs local OCR and sends the text to Lightning, then Groq. Put real keys only in `backend/.env`. Status never returns a key. Hosted calls sample and resize frames and retry 429/503 with backoff. If every planner is down, the loop invents no desktop actions.

## Serving Nemotron locally

### NVIDIA NIM

Requires an NVIDIA GPU, current driver, Docker, and NGC_API_KEY.

```powershell
docker run -it --rm --gpus all --shm-size=32GB `
  -e NGC_API_KEY=$Env:NGC_API_KEY `
  -p 8000:8000 `
  nvcr.io/nim/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:latest
```

Point `CHERRY_NEMOTRON_BASE_URL` at `http://127.0.0.1:8000/v1`.

### vLLM

Nano Omni needs a recent vLLM with audio extras (project notes currently cite vLLM 0.20+ / 0.28 depending on the cookbook). Example:

```bash
python3 -m vllm.entrypoints.openai.api_server \
  --model nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-BF16 \
  --served-model-name nvidia/nemotron-3-nano-omni-30b-a3b-reasoning \
  --trust-remote-code \
  --host 127.0.0.1 \
  --port 8000
```

Supported GPU families named by NVIDIA for Nano Omni include A100, H100, H200, L40S, RTX 6000, B200, and DGX Spark. BF16 30B-A3B is the practical local default; FP8/NVFP4 reduce memory.

### Ollama / TensorRT-LLM

Ollama can run some Nemotron 3 text builds. Vision GGUF support has lagged because multimodal projector files are separate; llama.cpp or vLLM/NIM is the reliable vision path. TensorRT-LLM is supported by NVIDIA for Nano Omni on the same GPU families as NIM.

This repository's tests use `backend/nemotron_mock_server.py`. No GPU is required for CI.

## Run on a Windows PC

The helper `scripts/start-live.ps1` (or `scripts/start-live.bat`) checks Python 3.12 and Node, creates `backend/.venv`, installs backend and desktop requirements, confirms `backend/.env` contains `VOSI_NVIDIA_API_KEY`, `VOSI_NVIDIA_BASE_URL`, and `VOSI_NVIDIA_MODEL` without printing secret values, starts the backend on port 8001, and starts the Tauri app.

1. Keep the existing `VOSI_PROVIDER_CHAIN=nvidia,groq` settings in `backend/.env`, or start a local Nemotron server as above.
2. Optionally set `VOSI_NVIDIA_VISION_MODEL` if Lightning should not use the default Nano Omni vision model.
3. Or start the backend on port 8001 manually:

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8001
```

4. Start the Tauri app:

```powershell
cd "screen ai"
npm.cmd ci
npm.cmd run tauri dev
```

5. The floating **CHERRY AI live loop** panel appears. Click **Start with consent** for preview. Capture does not begin before that click.
6. Pair the Windows executor first, then click **Start drive**. Drive mode re-checks the allow-list, plan_guard, risk, observation barriers, and approvals before `DesktopExecutor.execute_step`. Pause and Stop interrupt immediately.

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.live_loop --consent --seconds 5
```

Linux/macOS development uses a fake frame source. Real `ImageGrab` capture is Windows-only.

## Safety

- Session consent is mandatory. Pause and Stop revoke acting immediately; Stop also revokes capture consent.
- Sensitive foreground windows (password managers, credential titles) block frames.
- Unknown capabilities never reach an action sink.
- Four input actions without observation fail `plan_guard`.
- HIGH/CRITICAL steps stay held until the panel Approve button.
- MEDIUM input still requires a fresh observation before more input.
- Receipts hash arguments; a device P-256 key signs them when present.
- Screenshots are not written to disk.

## HTTP

| Route | Purpose |
| --- | --- |
| `GET /live/status` | Loop, capture FPS, transcript, Nemotron reachability |
| `POST /live/start` | `{ "consent": true, "fps": 8 }` |
| `POST /live/pause` `/resume` `/stop` | Session control |
| `POST /live/approve` | `{ "step_id": "..." }` |
| `POST /live/transcript` | `{ "text": "...", "final": false }` |
| `GET /live/overlay` | Watching boxes and pending target |
| `GET /live/selfcheck` | Model latency, vision model, capture FPS, executor pairing, ASR, and TTS |

## Gap analysis

Cherry AI can now watch, accept speech, plan, and drive gated actions. A fluid watch-talk-act assistant still needs:

| Gap | Why it matters | This phase |
| --- | --- | --- |
| End-to-end latency is unmeasured | The owner cannot see whether capture, model, safety, or execution is slow | Timing fields on `/live/status` and the panel |
| Full frames on every plan | Hosted vision calls stay large | Changed-region crops when the diff is local |
| New HTTP client per plan | Extra connection setup | Keep-alive client cache on the provider chain |
| One action at a time without a goal | Spoken tasks do not run to completion | Goal/subgoal tracker, retries, give-up reason, model-visible history |
| Silent acting | The user cannot hear what the assistant is doing | Panel plays `cherry_tts` or browser speech; mute and barge-in stop playback |
| Full reply before the first action | Hosted planning waited for the complete JSON | SSE token stream; first gated step can start while tokens are still arriving |
| Coordinate-only clicks | Vision coordinates miss small controls | UI Automation match when a unique name exists, else coordinates |
| No CI task score | Regressions are invisible | Scripted eval harness with fake executor and recorded frames |

Safety checks stay mandatory. Cached gate results are reused only for an identical step, allow-list, approval set, and observation debt.

## Phase 5 additions

The live loop can now propose allow-listed window, clipboard, dialog, and find-on-page skills. Each skill still passes the capability allow-list, `plan_guard`, risk classification, observation rules, and approvals. Clipboard, dialog, and file-dialog steps are HIGH risk and wait for the panel.

After an action, recovery checks for an unchanged frame, an unexpected dialog phrase, or a wrong foreground title. It can replan or ask the user. It does not execute recovery actions by itself. Undo hints are text only.

The panel shows a session timeline of plans, approvals, recovery decisions, and receipts, and can export that timeline. Settings can change the provider chain, model names, ASR, TTS device, and FPS. API keys are never displayed or accepted by that form.

The CI eval harness runs 10 scripted scenarios and reports success rate and latency.

## Phase 6 additions

The planner can read non-sensitive companion memories. If the user has not asked for anything, the loop may suggest what it sees and returns no executable steps. A request that names two apps gets separate subgoals. Partial speech waits for a short pause before acting. A hosted stream that ends before a complete reply is treated as a failure and falls back instead of acting on a truncated plan. Hosted ASR retries once on timeout or 429/503.

The Tauri desktop app always uses `http://127.0.0.1:8001` and replaces a stale saved `cherry_api_base`. Browser builds keep a configurable URL. Network/CORS failures, HTTP errors, and invalid JSON are reported separately.

## What this slice does not finish

- Real Windows capture FPS, DPI alignment, drive clicks, window focus, clipboard, dialogs, and paired-executor receipts still need the owner's PC
- Already paired desktops must refresh capabilities after this change, because the executor allow-list grew
- Hosted Nano Omni `input_audio` was not live-verified here; transcript streaming remains the default
- Panel TTS falls back to the browser voice when local Parler weights are not loaded
- Replacing per-action Windows MessageBox consent with a session grant for drive mode
- Full Phase 4 / Phase 11 completion on real hardware
