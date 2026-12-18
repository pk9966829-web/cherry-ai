import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import browser_agent_core as core


def test_query_validation_bounds_and_controls():
    assert core.validate_query("  test search  ") == "test search"
    for bad in ("", "x" * 301, "hi\nthere", None):
        try:
            core.validate_query(bad)
        except core.BrowserAgentError:
            pass
        else:
            raise AssertionError(f"accepted invalid query: {bad!r}")


def test_url_validation_blocks_unsafe_schemes_and_credentials(monkeypatch):
    monkeypatch.setattr(core, "_host_is_public", lambda host: True)
    assert core.validate_public_https_url("https://example.com/path") == "https://example.com/path"
    for bad in ("http://example.com", "file:///etc/passwd", "javascript:alert(1)",
                "https://user:pass@example.com", "not a URL"):
        try:
            core.validate_public_https_url(bad)
        except core.BrowserAgentError:
            pass
        else:
            raise AssertionError(f"accepted unsafe URL: {bad}")


def test_public_host_validation_rejects_local_and_private(monkeypatch):
    monkeypatch.setattr(core, "_host_is_public", lambda host: host not in {"localhost", "127.0.0.1", "internal.test"})
    for bad in ("https://localhost", "https://127.0.0.1", "https://internal.test"):
        try:
            core.validate_public_https_url(bad)
        except core.BrowserAgentError:
            pass
        else:
            raise AssertionError(f"accepted private destination: {bad}")

def test_research_collects_bounded_unique_domains(monkeypatch):
    monkeypatch.setattr(core, "search_public_web", lambda query: {
        "results": [
            {"title": "A", "url": "https://a.example/page"},
            {"title": "A duplicate domain", "url": "https://a.example/other"},
            {"title": "B", "url": "https://b.example/page"},
            {"title": "C", "url": "https://c.example/page"},
            {"title": "D", "url": "https://d.example/page"},
            {"title": "E", "url": "https://e.example/page"},
        ]
    })
    monkeypatch.setattr(core, "validate_public_https_url", lambda url: url)
    monkeypatch.setattr(core, "read_public_page", lambda url: {
        "title": "Page " + url, "url": url, "text": "Evidence " + url
    })
    data = core.research_public_web("test topic", max_sources=3)
    assert data["source_count"] == 3
    assert [s["host"] for s in data["sources"]] == ["a.example", "b.example", "c.example"]
    assert data["research_status"] == "evidence_gathered"


def test_research_source_limit_clamped_and_invalid(monkeypatch):
    monkeypatch.setattr(core, "search_public_web", lambda query: {"results": []})
    assert core.research_public_web("test", max_sources=50)["source_count"] == 0
    try:
        core.research_public_web("test", max_sources=True)
    except core.BrowserAgentError:
        pass
    else:
        raise AssertionError("Boolean source limit must not be accepted")

def test_synthesis_fallback_preserves_source_ids(monkeypatch):
    evidence={"query":"topic","sources":[{"title":"Source","url":"https://example.org","evidence":"Some evidence."}]}
    result=core.synthesize_research(evidence)
    assert result["synthesis_status"] in {"evidence_only","ai_synthesized"}
    assert result["sources"][0]["id"]=="S1"
    assert all(set(f["source_ids"]).issubset({"S1"}) for f in result["key_findings"])

def test_synthesis_empty_evidence_has_no_claims():
    result=core.synthesize_research({"query":"topic","sources":[]})
    assert result["synthesis_status"]=="no_sources"
    assert result["key_findings"]==[]

def test_synthesis_success_requires_source_citations(monkeypatch):
    import companion_brain
    class FakeCompletion:
        def create(self, **kwargs):
            return type("R",(),{"choices":[type("C",(),{"message":type("M",(),{"content":"mock"})()})()]})()
    class FakeClient:
        def __init__(self,**kwargs): self.chat=type("Chat",(),{"completions":FakeCompletion()})()
    monkeypatch.setattr(companion_brain,"_provider_candidates",lambda:[{"api_key":"x","base_url":"https://api.example","model":"m"}])
    monkeypatch.setattr(companion_brain,"_decode_model_json",lambda raw:{"summary":"grounded summary","summary_source_ids":["S1","S9"],"key_findings":[{"claim":"grounded claim","source_ids":["S1","S9"]}],"conflicts":[],"limitations":[]})
    import openai
    monkeypatch.setattr(openai,"OpenAI",FakeClient)
    monkeypatch.setattr(core,"validate_public_https_url",lambda u:u)
    result=core.synthesize_research({"query":"q","sources":[{"title":"Source","url":"https://source.example","evidence":"data"}]})
    assert result["synthesis_status"]=="ai_synthesized"
    assert result["summary_source_ids"]==["S1"]
    assert result["key_findings"][0]["source_ids"]==["S1"]

def test_synthesis_rejects_invalid_source_urls(monkeypatch):
    monkeypatch.setattr(core,"validate_public_https_url",lambda u: (_ for _ in ()).throw(core.BrowserAgentError("bad URL")))
    result=core.synthesize_research({"query":"q","sources":[{"title":"Bad","url":"javascript:alert(1)","evidence":"x"}]})
    assert result["synthesis_status"]=="no_sources"
    assert result["sources"]==[]


def test_url_validation_rejects_ambiguous_authority_and_whitespace(monkeypatch):
    monkeypatch.setattr(core, "_host_is_public", lambda host: True)
    for bad in (
        "https://example.com\\\\@127.0.0.1/",
        "https://example.com/path with spaces",
        "https://example.com\\nheader",
        "https://example.com:99999/path",
        "https://example.com:not-a-port/path",
    ):
        try:
            core.validate_public_https_url(bad)
        except core.BrowserAgentError:
            pass
        else:
            raise AssertionError(f"accepted ambiguous URL: {bad!r}")
