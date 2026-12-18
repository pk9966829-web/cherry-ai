import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import companion_brain as brain


def test_volume_capabilities_match_the_desktop_and_android_executors():
    assert "device.volume.set" in brain.IMPLEMENTED_EXECUTORS["android"]
    assert "device.volume.set" in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert "device.volume.action" in brain.IMPLEMENTED_EXECUTORS["desktop"]



def test_desktop_text_input_executor_is_registered_and_strictly_bounded():
    assert "device.keyboard.type_text" in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert brain._validate_plan_arguments("device.keyboard.type_text", {"text": "Hello CHERRY AI"})
    assert brain._validate_plan_arguments("device.keyboard.type_text", {"text": "😀 unicode"})
    assert not brain._validate_plan_arguments("device.keyboard.type_text", {"text": ""})
    assert not brain._validate_plan_arguments("device.keyboard.type_text", {"text": "x" * 501})
    assert not brain._validate_plan_arguments("device.keyboard.type_text", {"text": "hello" + chr(10) + "world"})
    assert not brain._validate_plan_arguments("device.keyboard.type_text", {"text": "hello" + chr(133) + "world"})
    assert not brain._validate_plan_arguments("device.keyboard.type_text", {"text": 42})


def test_desktop_shortcuts_are_fixed_allow_list_only():
    assert "device.keyboard.shortcut" in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert brain._validate_plan_arguments("device.keyboard.shortcut", {"shortcut": "CTRL+S"})
    assert brain._validate_plan_arguments("device.keyboard.shortcut", {"shortcut": "CTRL+SHIFT+T"})
    assert brain._validate_plan_arguments("device.keyboard.shortcut", {"shortcut": "ESC"})
    assert not brain._validate_plan_arguments("device.keyboard.shortcut", {"shortcut": "CTRL+ALT+DELETE"})
    assert not brain._validate_plan_arguments("device.keyboard.shortcut", {"shortcut": "WIN+D"})
    assert not brain._validate_plan_arguments("device.keyboard.shortcut", {"shortcut": "run arbitrary sequence"})


def test_desktop_keyboard_task_plan_requires_online_capability_and_approval(tmp_path):
    from agent_runtime import AgentRuntime

    runtime = AgentRuntime(tmp_path / "keyboard-plan.sqlite3")
    plan = {
        "goal": "Type a note into the active Windows app",
        "steps": [{
            "step_id": "type-note",
            "capability": "device.keyboard.type_text",
            "target_platform": "desktop",
            "title": "Type the note",
            "arguments": {"text": "A simple test note"},
        }],
    }
    device = {"platform": "desktop", "capabilities": ["device.keyboard.type_text"], "status": "online"}
    task = brain._safe_task_plan(plan, "Type a simple note into Notepad", runtime, [device])
    assert task is not None
    assert task["steps"][0]["capability"] == "device.keyboard.type_text"
    assert task["steps"][0]["approval_required"] is True


def test_desktop_mouse_tasks_are_bounded():
    assert "device.mouse.click" in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert "device.mouse.scroll" in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert brain._validate_plan_arguments("device.mouse.click", {"x": 0, "y": 0})
    assert brain._validate_plan_arguments("device.mouse.click", {"x": 1920, "y": 1080})
    assert not brain._validate_plan_arguments("device.mouse.click", {"x": -1, "y": 10})
    assert not brain._validate_plan_arguments("device.mouse.click", {"x": True, "y": 10})
    assert not brain._validate_plan_arguments("device.mouse.click", {"x": 20001, "y": 10})
    assert brain._validate_plan_arguments("device.mouse.scroll", {"x": 100, "y": 200, "delta": -360})
    assert not brain._validate_plan_arguments("device.mouse.scroll", {"x": 100, "y": 200, "delta": 0})
    assert not brain._validate_plan_arguments("device.mouse.scroll", {"x": 100, "y": 200, "delta": -1320})
    assert not brain._validate_plan_arguments("device.mouse.scroll", {"direction": "down", "notches": 3})


def test_unimplemented_explorer_known_folder_is_not_advertised_or_planned():
    assert "device.explorer.open_known_folder" not in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert not brain._validate_plan_arguments("device.explorer.open_known_folder", {"folder": "downloads"})


def test_notepad_workflow_plan_is_ordered_and_supported(tmp_path):
    from agent_runtime import AgentRuntime

    runtime = AgentRuntime(tmp_path / "notepad-workflow.sqlite3")
    plan = {
        "goal": "Open Notepad and type a short note",
        "steps": [
            {"step_id": "launch", "capability": "device.app.launch", "target_platform": "desktop",
             "title": "Open Notepad", "arguments": {"app": "notepad"}},
            {"step_id": "type", "capability": "device.keyboard.type_text", "target_platform": "desktop",
             "title": "Type the requested note", "arguments": {"text": "Hello from CHERRY AI"}},
        ],
    }
    device = {"platform": "desktop", "capabilities": [
        "device.app.launch", "device.keyboard.type_text",
    ], "status": "online"}
    task = brain._safe_task_plan(plan, "Open Notepad and type Hello from CHERRY AI", runtime, [device])
    assert task is not None
    assert [step["capability"] for step in task["steps"]] == [
        "device.app.launch", "device.keyboard.type_text",
    ]
    assert task["steps"][1]["approval_required"] is True


def test_foreground_wait_is_advertised_and_bounded():
    assert "device.app.wait_foreground" in brain.IMPLEMENTED_EXECUTORS["desktop"]
    assert brain._validate_plan_arguments("device.app.wait_foreground", {"app": "notepad", "timeout_seconds": 10})
    assert not brain._validate_plan_arguments("device.app.wait_foreground", {"app": "notepad", "timeout_seconds": 16})
    assert not brain._validate_plan_arguments("device.app.wait_foreground", {"app": "powershell", "timeout_seconds": 5})
    assert not brain._validate_plan_arguments("device.app.wait_foreground", {"app": "notepad", "timeout_seconds": True})


def test_unknown_or_unvalidated_capabilities_fail_closed():
    assert not brain._validate_plan_arguments("device.capability.without_validator", {})
    assert not brain._validate_plan_arguments("device.app.wait_foreground", {"app": "notepad", "timeout_seconds": 10, "unexpected": True})


def test_memory_store_is_persistent_and_user_deletable(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.sqlite3")
    assert brain._save_memory_candidates([
        {"key": "preferred_tone", "category": "preference", "content": "Prefers calm, natural explanations."}
    ]) == 1
    memories = brain.get_companion_memories()
    assert memories[0]["content"] == "Prefers calm, natural explanations."
    assert brain.delete_companion_memory(memories[0]["id"]) is True
    assert brain.get_companion_memories() == []


def test_memory_store_rejects_sensitive_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.sqlite3")
    assert brain._save_memory_candidates([
        {"key": "api_secret", "category": "other", "content": "My API key is secret-value"}
    ]) == 0
    assert brain.get_companion_memories() == []


def test_memory_store_rejects_sensitive_categories(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.sqlite3")
    assert brain._save_memory_candidates([
        {"key": "health_fact", "category": "health", "content": "Has a chronic condition."}
    ]) == 0
    assert brain.get_companion_memories() == []


def test_model_json_decoder_accepts_fenced_and_plain_json():
    assert brain._decode_model_json('{"answer":"hello"}')["answer"] == "hello"
    assert brain._decode_model_json('```json\n{"answer":"hello"}\n```')["answer"] == "hello"


def test_task_plan_is_checked_by_runtime_allow_list(tmp_path):
    from agent_runtime import AgentRuntime
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    plan = {
        "goal": "Search for body spray",
        "steps": [{
            "step_id": "search",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search public product listings",
            "arguments": {"query": "body spray"},
        }],
    }
    task = brain._safe_task_plan(plan, "Search body spray on Flipkart", runtime, [
        {"platform": "browser", "capabilities": ["browser.search_products"], "status": "online"}
    ])
    assert task["state"] == "planned"
    assert task["steps"][0]["capability"] == "browser.search_products"


def test_task_plan_rejects_unsupported_capability(tmp_path):
    from agent_runtime import AgentRuntime
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    plan = {"goal": "Do anything", "steps": [{
        "step_id": "danger", "capability": "system.run_shell",
        "target_platform": "desktop", "title": "Run arbitrary shell", "arguments": {},
    }]}
    assert brain._safe_task_plan(plan, "Do anything", runtime) is None


def test_companion_answer_uses_system_policy_and_queues_validated_task(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from agent_runtime import AgentRuntime

    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.sqlite3")
    monkeypatch.setattr(brain, "_provider_candidates", lambda: [{
        "name": "test", "api_key": "test-key",
        "base_url": "https://example.invalid/v1", "model": "test-model",
    }])

    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)
            payload = {
                "answer": "I can search that for you.",
                "memory_candidates": [],
                "task_plan": {
                    "goal": "Search body spray listings",
                    "steps": [{
                        "step_id": "search",
                        "capability": "browser.search_products",
                        "target_platform": "browser",
                        "title": "Search public body spray listings",
                        "arguments": {"query": "body spray"},
                    }],
                },
            }
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(payload))
            )])

    class FakeClient:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(brain, "OpenAI", FakeClient)
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    result = brain.answer_companion(
        "Search for body spray on Flipkart",
        recent_interactions=[],
        task_state={},
        runtime=runtime,
        paired_devices=[{"platform": "browser", "capabilities": ["browser.search_products"], "status": "online"}],
    )

    assert result["success"] is True
    assert result["task_plan"]["state"] == "planned"
    assert "queued" in result["understanding"]
    assert captured["messages"][0]["role"] == "system"
    assert captured["messages"][1]["role"] == "user"
    assert "Search for body spray on Flipkart" in captured["messages"][1]["content"]


def test_task_plan_requires_a_registered_executor(tmp_path):
    from agent_runtime import AgentRuntime
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    plan = {
        "goal": "Search for body spray",
        "steps": [{
            "step_id": "search",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search public body spray listings",
            "arguments": {"query": "body spray"},
        }],
    }
    assert brain._safe_task_plan(plan, "Search body spray", runtime, []) is None
    assert brain._safe_task_plan(plan, "Search body spray", runtime, [
        {"platform": "browser", "capabilities": ["browser.search_products"], "status": "revoked"}
    ]) is None


def test_provider_failover_uses_one_bounded_attempt_and_never_leaks_keys(monkeypatch):
    import json
    from types import SimpleNamespace

    monkeypatch.setattr(brain, "initialize_companion_memory", lambda: None)
    monkeypatch.setattr(brain, "get_companion_memories", lambda **kwargs: [])
    monkeypatch.setattr(brain, "_collect_companion_research", lambda message: None)
    monkeypatch.setattr(brain, "_provider_candidates", lambda: [
        {"name": "primary", "api_key": "primary-secret-value", "base_url": "https://primary.invalid/v1", "model": "model-a"},
        {"name": "backup", "api_key": "backup-secret-value", "base_url": "https://backup.invalid/v1", "model": "model-b"},
    ])
    attempts = []

    class FakeCompletions:
        def create(self, **kwargs):
            payload = {"answer": "Recovered through the backup provider.", "memory_candidates": [], "task_plan": None}
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    class FakeClient:
        def __init__(self, **kwargs):
            attempts.append(kwargs)
            if kwargs["api_key"] == "primary-secret-value":
                raise TimeoutError("primary-secret-value must not escape")
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(brain, "OpenAI", FakeClient)
    result = brain.answer_companion("Hello CHERRY AI", [], {}, runtime=None, paired_devices=[])

    assert result["success"] is True
    assert result["provider"] == "backup"
    assert len(attempts) == 2
    assert all(item["timeout"] == 35 and item["max_retries"] == 0 for item in attempts)
    serialized = json.dumps(result)
    assert "primary-secret-value" not in serialized
    assert "backup-secret-value" not in serialized


def test_provider_candidates_keep_distinct_credentials_for_same_endpoint_and_model(monkeypatch):
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "groq,openrouter")
    for prefix in ("VOSI_GROQ", "VOSI_OPENROUTER"):
        monkeypatch.setenv(prefix + "_API_KEY", prefix + "-key")
        monkeypatch.setenv(prefix + "_BASE_URL", "https://shared.invalid/v1/")
        monkeypatch.setenv(prefix + "_MODEL", "shared-model")
    monkeypatch.setenv("OPENAI_API_KEY", "default-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://shared.invalid/v1")
    monkeypatch.setenv("VOSI_MODEL", "shared-model")

    providers = brain._provider_candidates()
    assert [provider["name"] for provider in providers] == ["groq", "openrouter", "default"]
    assert [provider["api_key"] for provider in providers] == [
        "VOSI_GROQ-key", "VOSI_OPENROUTER-key", "default-key",
    ]


def test_all_provider_failures_are_sanitized_and_do_not_queue_tasks(monkeypatch):
    import json
    monkeypatch.setattr(brain, "initialize_companion_memory", lambda: None)
    monkeypatch.setattr(brain, "get_companion_memories", lambda **kwargs: [])
    monkeypatch.setattr(brain, "_collect_companion_research", lambda message: None)
    monkeypatch.setattr(brain, "_provider_candidates", lambda: [
        {"name":"primary","api_key":"secret-primary","base_url":"https://one.invalid/v1","model":"m1"},
        {"name":"backup","api_key":"secret-backup","base_url":"https://two.invalid/v1","model":"m2"},
    ])
    attempts=[]
    class UnavailableClient:
        def __init__(self, **kwargs):
            attempts.append(kwargs["api_key"])
            raise TimeoutError(kwargs["api_key"])
    monkeypatch.setattr(brain, "OpenAI", UnavailableClient)
    result=brain.answer_companion("Please explain this", [], {}, runtime=None, paired_devices=[])
    assert result["success"] is False
    assert result["action"] == "provider_error"
    assert len(attempts) == 2
    rendered=json.dumps(result)
    assert "secret-primary" not in rendered
    assert "secret-backup" not in rendered
    assert "TimeoutError" in result["error"]
    assert result["task_plan"] is None
