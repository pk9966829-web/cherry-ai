<div align="center">

<img src="screen%20ai/src/assets/logo.png" alt="CHERRY AI logo" width="160" />

# CHERRY AI

Your screen-aware AI assistant.

</div>

CHERRY AI is a screen-aware assistant with a web/desktop interface, FastAPI backend, Android companion, voice features, device actions, and call-management integrations. Some capabilities are still in active development; see [Phase 1 stabilization](docs/PHASE1-STABILIZATION.md) for the current baseline and verification status.

> The logo asset is still the legacy artwork and will be updated separately. Product/package identifiers that still contain VOSI are intentionally retained where changing them could affect installed-app compatibility.

## Repository layout

- \`backend/\` — FastAPI service, AI routing, local command handling, pairing, voice, and call-management APIs.
- \`screen ai/\` — Vite frontend and Tauri desktop application.
- \`android/\` — Android companion application.
- \`tests/\` — backend/API regression tests.
- \`docs/\` — architecture, integration, and stabilization documentation.

## Windows development setup

Use Node.js 22 or newer (compatible with Vite 8), Python 3.12, JDK 17, Android SDK 36, and Gradle 8.11.1.

### Backend

From the repository root:

\`\`\`powershell
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install --upgrade pip
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-test-lock.txt
copy backend\.env.example backend\.env
\`\`\`

Edit \`backend/.env\` locally and provide only the credentials/providers you intend to use. Never commit this file.

Start the backend from the backend directory:

\`\`\`powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8001
\`\`\`

### Frontend / desktop

\`\`\`powershell
cd "screen ai"
npm.cmd ci
npm.cmd run build
npm.cmd run tauri dev
\`\`\`

The frontend development server uses port 1420. The desktop shell is Tauri.

### Android

Android builds currently use Gradle 8.11.1 installed separately (the project does not yet contain the Gradle wrapper):

\`\`\`powershell
gradle -p android :app:assembleDebug
\`\`\`

The Android application ID remains \`com.vosi.companion\` for compatibility while visible product branding is CHERRY AI.

## Tests

Run backend tests from the repository root:

\`\`\`powershell
$env:PYTHONPATH = "backend"
backend\.venv\Scripts\python.exe -m pytest -q
\`\`\`

CI also runs the frontend production build and Android debug build.

## Live observe-act loop

CHERRY AI can watch the desktop as a downscaled frame stream and plan through the existing `VOSI_PROVIDER_CHAIN` (NVIDIA first, then Groq) or a local NIM/vLLM/Ollama server, while keeping the existing safety gates. Setup, model choice, and Windows run steps are in [docs/SKYDIVE_LIVE_LOOP.md](docs/SKYDIVE_LIVE_LOOP.md). Capture stays off until the floating panel records explicit consent.

## Security / local configuration

- Keep API keys, OAuth tokens, credentials, and local database files out of Git.
- Use \`backend/.env.example\` only as a safe template.
- Do not enable public deployment until account isolation, permissions, and production configuration are reviewed.
