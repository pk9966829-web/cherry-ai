import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _is_ignored(path: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "-q", path],
        cwd=ROOT,
        check=False,
    )
    return result.returncode == 0


def test_local_secret_and_generated_paths_are_ignored():
    expected_ignored = [
        ".env",
        "backend/.env",
        "backend/.env.local",
        "backend/gmail_token.json",
        "backend/oauth_credentials.json",
        "private/service-account.json",
        "backend/local.db",
        "android/local.properties",
        "android/app/build/outputs/apk/debug/app-debug.apk",
        "screen ai/node_modules/vite/package.json",
        "screen ai/dist/index.html",
        "screen ai/src-tauri/target/debug/app.exe",
    ]
    for path in expected_ignored:
        assert _is_ignored(path), f"Expected path to be ignored: {path}"


def test_safe_environment_examples_remain_trackable():
    safe_examples = [
        "backend/.env.example",
        "backend/.env.production.example",
    ]
    for path in safe_examples:
        assert not _is_ignored(path), f"Safe example should not be ignored: {path}"


def test_no_secret_material_candidate_paths_are_tracked():
    result = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    forbidden_suffixes = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
    forbidden_names = ("gmail_token.json", "oauth_credentials.json", "credentials.json")
    candidates = []
    for path in result.stdout.splitlines():
        lowered = path.lower()
        if lowered.endswith(forbidden_suffixes) or any(name in lowered for name in forbidden_names):
            candidates.append(path)
        if lowered.endswith("/.env") or lowered == ".env":
            candidates.append(path)
    assert not candidates, "Potential secret files are tracked: " + ", ".join(candidates)
