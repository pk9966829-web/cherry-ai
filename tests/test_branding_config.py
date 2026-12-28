import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_visible_product_branding_is_cherry_ai_and_legacy_ids_are_preserved():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    tauri = json.loads((ROOT / "screen ai" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    android_build = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    android_manifest = (ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding="utf-8")

    assert "# CHERRY AI" in readme
    assert tauri["productName"] == "CHERRY AI"
    assert tauri["identifier"] == "com.pb7.vosi"
    assert all("CHERRY AI" in window["title"] for window in tauri["app"]["windows"])
    assert 'applicationId = "com.vosi.companion"' in android_build
    assert 'android:label="CHERRY AI"' in android_manifest
