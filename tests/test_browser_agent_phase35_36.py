import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))

import browser_agent_task_store as store
import browser_agent_policy as policy
import browser_agent_actions as actions
import browser_agent_approval as approvals
import time

def test_task_store_create_update_and_idempotent_step(monkeypatch,tmp_path):
    monkeypatch.setattr(store,"DB_PATH",tmp_path/"tasks.sqlite")
    task=store.create_task("owner1","Research a topic")
    assert task["status"]=="queued"
    task=store.update_task("owner1",task["task_id"],status="running",step={"step_id":"s1","action":"inspect","status":"done"})
    assert task["version"]==1 and len(task["steps"])==1
    task=store.update_task("owner1",task["task_id"],step={"step_id":"s1","action":"inspect","status":"verified"})
    assert len(task["steps"])==1 and task["steps"][0]["status"]=="verified"

def test_task_owner_isolation_and_recovery(monkeypatch,tmp_path):
    monkeypatch.setattr(store,"DB_PATH",tmp_path/"tasks.sqlite")
    a=store.create_task("userA","Task A")
    assert store.get_task("userB",a["task_id"]) is None
    store.update_task("userA",a["task_id"],status="running")
    recover=store.recoverable_tasks("userA")
    assert recover[0]["status"]=="queued"
    assert recover[0]["result"]["recovery"].startswith("interrupted")

def test_task_terminal_state_and_version_conflict(monkeypatch,tmp_path):
    monkeypatch.setattr(store,"DB_PATH",tmp_path/"tasks.sqlite")
    task=store.create_task("owner","Goal")
    done=store.update_task("owner",task["task_id"],status="completed",expected_version=0)
    assert done["status"]=="completed"
    try: store.update_task("owner",task["task_id"],status="running")
    except ValueError: pass
    else: raise AssertionError("Terminal state reopened")
    try: store.update_task("owner",task["task_id"],expected_version=0)
    except ValueError: pass
    else: raise AssertionError("Stale version accepted")

def test_policy_preview_requires_approval_for_click_and_fill():
    assert policy.preview("click_text","Read article")["approval_required"]
    assert policy.preview("fill_field","Search","term")["approval_required"]

def test_policy_denies_unsafe_and_private_navigation():
    assert not policy.preview("purchase","Buy now")["allowed"]
    assert not policy.preview("navigate","http://127.0.0.1")["allowed"]

def test_policy_cross_host_navigation_approval():
    result=policy.preview("navigate","https://example.net","", "https://example.com/")
    assert result["approval_required"] and result["risk"]=="medium"

def test_policy_preview_api_auth_and_no_execution(monkeypatch):
    import browser_agent_api as api
    monkeypatch.setenv("CHERRY_BROWSER_AGENT_TOKEN","secret")
    req=api.BrowserPolicyPreviewRequest(action="fill_field",target="Search",text="cats")
    response=api.browser_action_preview(req,"secret")
    assert response["data"]["approval_required"] is True
    try: api.browser_action_preview(req,"bad")
    except Exception as exc: assert getattr(exc,"status_code",None)==401
    else: raise AssertionError("Invalid token accepted")

def test_legacy_task_api_is_disabled_until_account_and_origin_device_binding(monkeypatch,tmp_path):
    import browser_agent_api as api
    monkeypatch.setenv("CHERRY_BROWSER_AGENT_TOKEN","auth")
    try: api.browser_task_create(api.BrowserTaskCreate(goal="Search for public info"),"auth")
    except Exception as exc: assert getattr(exc,"status_code",None)==410
    else: raise AssertionError("Shared-token browser task creation must remain disabled")

def test_companion_web_research_intent_and_query_normalization():
    import companion_brain as brain
    assert brain._companion_research_query("Research the best AI laptops in 2026") == "the best AI laptops in 2026"
    assert brain._companion_research_query("What is a laptop?") is None
    assert brain._companion_research_query("Please look up climate news") == "climate news"

def test_companion_research_collection_calls_bounded_pipeline(monkeypatch):
    import companion_brain as brain
    calls=[]
    monkeypatch.setattr("browser_agent_core.research_public_web",lambda query,max_sources: calls.append((query,max_sources)) or {"query":query,"sources":[]})
    monkeypatch.setattr("browser_agent_core.synthesize_research",lambda raw: {"query":raw["query"],"synthesis_status":"evidence_only","sources":[]})
    result=brain._collect_companion_research("Search the web for public information about Mars")
    assert calls==[("public information about Mars",4)]
    assert result["synthesis_status"]=="evidence_only"
    assert brain._collect_companion_research("Tell me a joke") is None

def test_companion_chat_passes_research_context_to_ai_provider(monkeypatch,tmp_path):
    import json
    import companion_brain as brain
    monkeypatch.setattr(brain,"MEMORY_DB",tmp_path/"companion.sqlite")
    monkeypatch.setattr(brain,"_provider_candidates",lambda:[{"name":"test","api_key":"key","base_url":"http://mock","model":"test-model"}])
    research={"query":"test topic","summary":"Grounded summary","summary_source_ids":["S1"],"sources":[{"id":"S1","title":"Source","url":"https://example.com"}],"synthesis_status":"ai_synthesized"}
    monkeypatch.setattr(brain,"_collect_companion_research",lambda message: research)
    captured={}
    class FakeOpenAI:
        def __init__(self,**kwargs): self.chat=self; self.completions=self
        def create(self,**kwargs):
            captured["payload"]=json.loads(kwargs["messages"][1]["content"])
            class Choice:
                message=type("Message",(),{"content":json.dumps({"answer":"Summary [S1] https://example.com","memory_candidates":[],"task_plan":None})})()
            return type("Response",(),{"choices":[Choice()]})()
    monkeypatch.setattr(brain,"OpenAI",FakeOpenAI)
    result=brain.answer_companion("Research test topic",user_id="test-account")
    assert result["success"]
    assert captured["payload"]["web_research_context"]==research
    assert "web_research_context" in captured["payload"]


def test_task_store_terminal_task_cannot_be_mutated(monkeypatch,tmp_path):
    monkeypatch.setattr(store,"DB_PATH",tmp_path/"tasks.sqlite")
    task=store.create_task("owner","Finish research")
    done=store.update_task("owner",task["task_id"],status="completed",result={"summary":"done"})
    assert done["version"]==1
    for kwargs in (
        {"step":{"step_id":"late","action":"click","status":"done"}},
        {"result":{"summary":"overwritten"}},
        {"verified":True},
        {"status":"completed"},
    ):
        try:
            store.update_task("owner",task["task_id"],**kwargs)
        except ValueError as exc:
            assert "Terminal task state cannot be modified" in str(exc)
        else:
            raise AssertionError("Terminal browser task was mutable")
    saved=store.get_task("owner",task["task_id"])
    assert saved["version"]==1
    assert saved["result"]=={"summary":"done"}


def test_task_store_serializes_updates_and_rejects_stale_version(monkeypatch,tmp_path):
    monkeypatch.setattr(store,"DB_PATH",tmp_path/"tasks.sqlite")
    task=store.create_task("owner","Concurrent updates")
    first=store.update_task("owner",task["task_id"],status="running",expected_version=0)
    assert first["version"]==1
    try:
        store.update_task("owner",task["task_id"],step={"step_id":"stale","action":"inspect","status":"done"},expected_version=0)
    except ValueError as exc:
        assert "version conflict" in str(exc).lower()
    else:
        raise AssertionError("Stale task version was accepted")
    saved=store.get_task("owner",task["task_id"])
    assert saved["version"]==1
    assert saved["steps"]==[]


def test_browser_session_limit_is_checked_before_engine_start(monkeypatch):
    monkeypatch.setenv("CHERRY_BROWSER_ACTION_APPROVAL_TOKEN","test-approval")
    monkeypatch.setattr(actions,"validate_public_https_url",lambda url:url)
    actions._SESSIONS.clear()
    for index in range(actions.MAX_SESSIONS):
        actions._SESSIONS[f"session-{index}"]={"created":time.monotonic()}
    try:
        actions.start_session("https://example.com","test-approval")
    except Exception as exc:
        assert "session limit" in str(exc).lower()
    else:
        raise AssertionError("Browser session limit was exceeded")
    finally:
        actions._SESSIONS.clear()


def test_task_retention_is_scoped_to_each_account(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tasks.sqlite")
    monkeypatch.setattr(store, "MAX_TASKS", 1)
    user_a_first = store.create_task("user-a", "First A")
    user_b = store.create_task("user-b", "Only B")
    user_a_second = store.create_task("user-a", "Second A")
    assert store.get_task("user-a", user_a_first["task_id"]) is None
    assert store.get_task("user-a", user_a_second["task_id"]) is not None
    assert store.get_task("user-b", user_b["task_id"]) is not None


def test_recovery_does_not_overwrite_a_newer_task_version(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tasks.sqlite")
    task = store.create_task("owner", "Concurrent recovery")
    running = store.update_task("owner", task["task_id"], status="running")
    newer = store.update_task("owner", task["task_id"], step={
        "step_id": "fresh", "action": "inspect", "status": "started"
    })
    # Simulate the recovery reader having observed the earlier version.
    try:
        store.update_task("owner", task["task_id"], status="queued",
                          expected_version=running["version"])
    except ValueError as exc:
        assert "version conflict" in str(exc).lower()
    else:
        raise AssertionError("Recovery overwrote a newer task version")
    saved = store.get_task("owner", task["task_id"])
    assert saved["version"] == newer["version"]
    assert saved["steps"][0]["step_id"] == "fresh"


def test_browser_session_disposal_attempts_every_resource_after_failure():
    calls = []
    class Resource:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail
        def close(self):
            calls.append(self.name)
            if self.fail:
                raise RuntimeError("close failed")
        def stop(self):
            calls.append(self.name)
            if self.fail:
                raise RuntimeError("stop failed")
    actions._dispose_session({
        "context": Resource("context", fail=True),
        "browser": Resource("browser"),
        "manager": Resource("manager"),
    })
    assert calls == ["context", "browser", "manager"]


def test_expired_browser_session_is_removed_even_if_resource_cleanup_fails(monkeypatch):
    calls = []
    class Resource:
        def close(self):
            calls.append("close")
            raise RuntimeError("context close failed")
        def stop(self):
            calls.append("stop")
    session = {
        "created": time.monotonic() - actions.SESSION_TTL - 1,
        "context": Resource(), "browser": Resource(), "manager": Resource(),
    }
    actions._SESSIONS["expired-cleanup-test"] = session
    try:
        actions._cleanup()
        assert "expired-cleanup-test" not in actions._SESSIONS
        assert calls == ["close", "close", "stop"]
    finally:
        actions._SESSIONS.pop("expired-cleanup-test", None)



def test_browser_startup_failure_disposes_every_resource(monkeypatch):
    monkeypatch.setenv("CHERRY_BROWSER_ACTION_APPROVAL_TOKEN", "test-approval")
    monkeypatch.setattr(actions, "validate_public_https_url", lambda url: url)
    calls = []

    class Manager:
        def start(self):
            return type("Playwright", (), {"chromium": Chromium()})()
        def stop(self):
            calls.append("manager")

    class Chromium:
        def launch(self, **kwargs):
            return Browser()

    class Browser:
        def new_context(self, **kwargs):
            calls.append("context-created")
            raise RuntimeError("context creation failed")
        def close(self):
            calls.append("browser")

    monkeypatch.setattr(actions, "_browser", lambda: Manager())
    actions._SESSIONS.clear()
    try:
        try:
            actions.start_session("https://example.com", "test-approval")
        except Exception as exc:
            assert "partial resources were closed" in str(exc)
        else:
            raise AssertionError("Failed browser startup unexpectedly succeeded")
        assert calls == ["context-created", "browser", "manager"]
        assert actions._SESSIONS == {}
    finally:
        actions._SESSIONS.clear()


def test_browser_approval_tickets_only_cover_mutating_allowlisted_actions():
    approvals._TICKETS.clear()
    for action in ("purchase", "submit_form", "execute_script", ""):
        try:
            approvals.approve(action, "session-1", None, None)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Unexpected approval ticket issued for {action!r}")
    ticket = approvals.approve("fill_field", "session-1", "Search", "cats")
    assert approvals.consume(ticket, "fill_field", "session-1", "Search", "cats")
    assert not approvals.consume(ticket, "fill_field", "session-1", "Search", "cats")
    assert not approvals.consume("x" * 10000, "fill_field", "session-1", "Search", "cats")
    approvals._TICKETS.clear()


def test_browser_task_store_rejects_oversized_or_non_json_payloads(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tasks.sqlite")
    task = store.create_task("owner", "Bounded task")
    for result in (["not", "an", "object"], {"payload": "x" * 21000}, {"bad": object()}):
        try:
            store.update_task("owner", task["task_id"], result=result)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid or oversized result was stored")
    for step in (["not", "an", "object"], {"step_id": "s1", "payload": "x" * 5100}):
        try:
            store.update_task("owner", task["task_id"], step=step)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid or oversized step was stored")
    saved = store.get_task("owner", task["task_id"])
    assert saved["version"] == 0
    assert saved["result"] is None
    assert saved["steps"] == []



def test_browser_action_rejects_malformed_envelopes_before_session_lookup():
    from browser_agent_core import BrowserAgentError

    for session_id, action, target, text_value in (
        ("session", [], None, None),
        ("", "inspect", None, None),
        ("session", "run_shell", None, None),
        ("session", "inspect", "x" * 2049, None),
        ("session", "fill_field", "Search", "x" * 501),
    ):
        try:
            actions.act(session_id, action, "unused", target, text_value)
        except BrowserAgentError as exc:
            assert "request is invalid" in str(exc)
        else:
            raise AssertionError("Malformed browser action envelope was accepted")


def test_browser_task_store_rejects_non_finite_json_and_invalid_list_arguments(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "strict-tasks.sqlite")
    task = store.create_task("owner", "Strict task")
    for result in ({"score": float("nan")}, {"score": float("inf")}):
        try:
            store.update_task("owner", task["task_id"], result=result)
        except ValueError:
            pass
        else:
            raise AssertionError("Non-finite JSON result was accepted")
    try:
        store.list_tasks("", 5)
    except ValueError:
        pass
    else:
        raise AssertionError("Empty task owner was accepted")
    try:
        store.list_tasks("owner", object())
    except ValueError:
        pass
    else:
        raise AssertionError("Non-integer task limit was accepted")
    try:
        store.recoverable_tasks("")
    except ValueError:
        pass
    else:
        raise AssertionError("Empty recovery owner was accepted")
    assert store.get_task("owner", task["task_id"])["version"] == 0


def test_browser_approval_guard_rejects_non_string_and_oversized_tokens(monkeypatch):
    from browser_agent_core import BrowserAgentError

    monkeypatch.setenv("CHERRY_BROWSER_ACTION_APPROVAL_TOKEN", "valid-token")
    for token in (123, [], "x" * 257, ""):
        try:
            actions._approval(token)
        except BrowserAgentError:
            pass
        else:
            raise AssertionError("Malformed browser approval token was accepted")
    actions._approval("valid-token")

def test_browser_approval_consumption_rejects_oversized_scope_values():
    token = approvals.approve("click_text", "session-1", "Open settings", None)
    assert not approvals.consume(token, "click_text", "session-1", "x" * 2049, None)
    token = approvals.approve("fill_field", "session-1", "Search", "term")
    assert not approvals.consume(token, "fill_field", "session-1", "Search", "x" * 501)


def test_browser_task_store_rejects_coerced_limits_and_flags(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "strict-tasks.sqlite")
    task = store.create_task("owner", "A bounded task")
    for limit in (1.5, True, "2"):
        try:
            store.list_tasks("owner", limit)
        except ValueError:
            pass
        else:
            raise AssertionError("Coerced browser task limit was accepted")
    for kwargs in ({"verified": "false"}, {"expected_version": True}):
        try:
            store.update_task("owner", task["task_id"], **kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError("Coerced browser task state was accepted")
