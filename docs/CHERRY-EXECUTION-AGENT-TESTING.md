# CHERRY AI Execution Agent — Windows Test Guide

This guide validates the repository's paired Windows desktop executor on the same PC as the local backend. It does not validate the separate standalone execution-agent package, which is not included in this repository.

## 1. Update the local worktree

Run from the repository root in PowerShell:

    git fetch origin
    git switch feature/cherry-execution-agent-native-bridge
    if ($LASTEXITCODE -ne 0) { git switch --track -c feature/cherry-execution-agent-native-bridge origin/feature/cherry-execution-agent-native-bridge }
    git pull --ff-only
    git status --short --branch

Keep this branch separate; do not merge it into main for testing.

## 2. Configure and start the backend

In backend/.env, set VOSI_AGENT_TOKEN to a private random value at least 32 characters long. Keep VOSI_MULTI_TENANT=false for a single-user local test unless account authentication is configured. Never commit or share the token.

From the repository root:

    cd backend
    ..\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8001

In another terminal, check http://127.0.0.1:8001/execution-agent/status. A success response only checks the local command router; it does not prove desktop pairing.

## 3. Start the Windows app

From the repository root in another terminal:

    cd "screen ai"
    npm.cmd ci
    npm.cmd run tauri dev

Open Settings → Windows device connection.

## 4. Pair the PC

1. Open http://127.0.0.1:8001/docs.
2. Use Swagger Authorize with the admin VOSI_AGENT_TOKEN as a Bearer token.
3. Run POST /agent/devices/pairing with JSON: {"platform":"desktop","label":"CHERRY AI Windows Test PC"}.
4. Copy the one-time code (five-minute expiry).
5. Paste it into the Windows device connection panel and choose Pair this PC.
6. Confirm the panel reports that the PC is connected and ready.

The desktop device credential is saved in Windows Credential Manager. Never paste the admin token into the desktop app.

## 5. Submit safe test tasks

Use Swagger POST /agent/tasks with the admin token. Submit one at a time.

Calculator launch:

    {"goal":"Open Calculator on the paired Windows PC","steps":[{"step_id":"launch-calculator","capability":"device.app.launch","target_platform":"desktop","title":"Launch Calculator","arguments":{"app":"calculator"}}]}

Open an HTTPS page:

    {"goal":"Open the CHERRY AI project page","steps":[{"step_id":"open-project-page","capability":"device.browser.open_url","target_platform":"desktop","title":"Open project page","arguments":{"url":"https://github.com/pk9966829-web/Screen-ai"}}]}

Volume down one step:

    {"goal":"Turn Windows volume down one step","steps":[{"step_id":"volume-down","capability":"device.volume.action","target_platform":"desktop","title":"Turn volume down","arguments":{"action":"down"}}]}

Expected: the visible Windows action occurs and the task step becomes completed. The receipt must distinguish `execution_success=true` from `outcome_verified`; adapter acceptance is not independent outcome verification.

## 6. Verify and disconnect

Use GET /agent/tasks/{task_id} for each returned task ID. Confirm task state completed, step state completed, and a non-empty receipt with verified=true. Use GET /agent/devices to confirm the desktop is paired and online.

Do not test shutdown/restart in the first pass. Test rejection of powershell as an app and rejection of HTTP or credential-bearing URLs. Disconnect this PC in the desktop panel after testing.

## Limits

This tests the paired desktop task worker, not every natural-language planner path; planner-to-executor testing also needs a paired Android/origin device. The standalone agent package must be supplied as a real archive or repository and audited before integration. Browser receipts prove the native open request was accepted, not that a page or external workflow completed. Keep the backend and desktop app running during tests.