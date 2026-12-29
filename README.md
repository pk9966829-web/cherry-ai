<div align="center">

<img src="screen%20ai/src/assets/logo.png" alt="CHERRY AI logo" width="160" />

# CHERRY AI

Your screen-aware AI assistant.

</div>

CHERRY AI is a screen-aware assistant with a web/desktop interface, FastAPI backend, Android companion, voice features, device actions, and call-management integrations. Some capabilities are still in active development; see [Phase 1 stabilization](docs/PHASE1-STABILIZATION.md) for the current baseline and verification status.

> The logo asset is still the legacy artwork and will be updated separately. Product/package identifiers that still contain VOSI are intentionally retained where changing them could affect installed-app compatibility.

## Repository layout

- `backend/` — FastAPI service, AI routing, local command handling, pairing, voice, and call-management APIs.
- `screen ai/` — Vite frontend and Tauri desktop application.
- `android/` — Android companion application.
- `tests/` — backend/API regression tests.
- `docs/` — architecture, integration, and stabilization documentation.

## Local development setup

Use Node.js 22 or newer (compatible with Vite 8), Python 3.12, JDK 17, Android SDK 36, and Gradle 8.11.1.

The web UI talks to the FastAPI backend at `http://127.0.0.1:8001`. Start the backend, then open the frontend at `http://localhost:1420` or `http://127.0.0.1:1420`. The sidebar **Local AI backend** badge should show **ONLINE** while the backend is reachable. If the page was opened first, leave it open; the badge refreshes automatically.

### Backend

From the repository root on Windows:

```powershell
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install --upgrade pip
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-test-lock.txt
copy backend\.env.example backend\.env
```

On macOS or Linux:

```bash
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install --upgrade pip
backend/.venv/bin/python -m pip install -r backend/requirements-test-lock.txt
cp backend/.env.example backend/.env
```

Edit `backend/.env` locally and provide only the credentials/providers you intend to use. Chat answers need a configured provider such as `OPENAI_API_KEY` or a local model. Never commit this file.

Start the backend from the backend directory. Port **8001** is required; the default Uvicorn port 8000 will leave the UI showing the backend as offline.

Windows:

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8001
```

macOS or Linux:

```bash
cd backend
./.venv/bin/python -m uvicorn main:app --reload --host 127.0.0.1 --port 8001
```

Confirm the backend is up:

```bash
curl http://127.0.0.1:8001/
```

The JSON response should include `"success": true`.

### Frontend / desktop

Windows:

```powershell
cd "screen ai"
npm.cmd ci
npm.cmd run dev
```

macOS or Linux:

```bash
cd "screen ai"
npm ci
npm run dev
```

Then open `http://localhost:1420`. For the Windows desktop shell:

```powershell
npm.cmd run tauri dev
```

The frontend development server uses port 1420. The desktop shell is Tauri.

### Android

Android builds currently use Gradle 8.11.1 installed separately (the project does not yet contain the Gradle wrapper):

```powershell
gradle -p android :app:assembleDebug
```

The Android application ID remains `com.vosi.companion` for compatibility while visible product branding is CHERRY AI.

## Tests

Run backend tests from the repository root:

Windows:

```powershell
$env:PYTHONPATH = "backend"
backend\.venv\Scripts\python.exe -m pytest -q
```

macOS or Linux:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q
```

CI also runs the frontend production build and Android debug build.

## Live observe-act loop

CHERRY AI can watch the desktop as a downscaled frame stream and plan through the existing `VOSI_PROVIDER_CHAIN` (NVIDIA first, then Groq) or a local NIM/vLLM/Ollama server, while keeping the existing safety gates. Setup, model choice, and Windows run steps are in [docs/SKYDIVE_LIVE_LOOP.md](docs/SKYDIVE_LIVE_LOOP.md). Capture stays off until the floating panel records explicit consent.

## Security / local configuration

- Keep API keys, OAuth tokens, credentials, and local database files out of Git.
- Use `backend/.env.example` only as a safe template.
- Do not enable public deployment until account isolation, permissions, and production configuration are reviewed.
