from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
import browser_agent_core
from agent_runtime import AgentRuntime, AgentRuntimeError, CAPABILITIES
from cloud_browser_worker import VosiCloudBrowserWorker, WorkerError
from companion_brain import IMPLEMENTED_EXECUTORS, _validate_plan_arguments


def test_public_research_is_registered_for_the_durable_browser_executor():
    assert "browser.research_public_web" in CAPABILITIES
    assert "browser.research_public_web" in IMPLEMENTED_EXECUTORS["browser"]
    assert _validate_plan_arguments("browser.research_public_web", {"query": "best hotels in Pune"})


def test_public_research_task_is_accepted_and_account_owned(tmp_path):
    runtime = AgentRuntime(tmp_path / "research.db")
    task = runtime.create_task(
        goal="Research public sources",
        origin_device_id="paired-phone",
        owner_user_id="account-a",
        steps=[{
            "step_id": "research",
            "capability": "browser.research_public_web",
            "target_platform": "browser",
            "title": "Research public web sources",
            "arguments": {"query": "best hotels in Pune", "max_sources": 3},
        }],
    )
    assert task["owner_user_id"] == "account-a"
    assert runtime.claim_next_step(task["task_id"], "worker-a", "browser", {"browser.research_public_web"})["step_id"] == "research"
    with pytest.raises(AgentRuntimeError, match="Unsupported capability"):
        runtime.create_task(
            goal="Attempt a click",
            owner_user_id="account-a",
            steps=[{
                "step_id": "click",
                "capability": "browser.click_link",
                "target_platform": "browser",
                "title": "Click page link",
                "arguments": {},
            }],
        )


@pytest.mark.parametrize("arguments", [
    {"query": "hotel research", "max_sources": 5},
    {"query": "hotel research", "max_sources": True},
    {"query": "hotel research", "debug": True},
    {"query": ""},
])
def test_paired_task_api_rejects_invalid_public_research_arguments(tmp_path, monkeypatch, arguments):
    monkeypatch.setattr(agent_api, "runtime", AgentRuntime(tmp_path / "research-api.db"))
    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "paired-phone",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    })
    app = FastAPI()
    app.include_router(agent_api.router)
    response = TestClient(app).post(
        "/agent/tasks/request",
        headers={"Authorization": "Bearer test"},
        json={"goal": "Research public web sources", "steps": [{
            "step_id": "research", "capability": "browser.research_public_web",
            "target_platform": "browser", "title": "Research public sources",
            "arguments": arguments,
        }]},
    )
    assert response.status_code == 422


def test_worker_returns_bounded_validated_source_evidence(monkeypatch):
    monkeypatch.setattr(browser_agent_core, "validate_public_https_url", lambda value: value)
    monkeypatch.setattr(browser_agent_core, "research_public_web", lambda query, max_sources: {
        "query": query,
        "sources": [
            {"title": "Source A", "url": "https://example.com/a", "evidence": "Public evidence"},
            {"title": "Source B", "url": "https://example.org/b", "evidence": "More evidence"},
        ],
    })
    worker = VosiCloudBrowserWorker("https://api.example", "secret", "worker")
    receipt = worker._execute_public_research({"query": "hotel comparison", "max_sources": 2})
    assert receipt["capability"] == "browser.research_public_web"
    assert receipt["source_count"] == 2
    assert receipt["read_only"] is True
    assert [source["url"] for source in receipt["sources"]] == [
        "https://example.com/a", "https://example.org/b"
    ]
    assert all(len(source["evidence"]) <= 5000 for source in receipt["sources"])


@pytest.mark.parametrize("arguments", [
    {"query": "research", "max_sources": 0},
    {"query": "research", "max_sources": 5},
    {"query": "research", "max_sources": True},
    {"query": "research", "max_sources": 2, "extra": "ignored"},
])
def test_worker_rejects_unbounded_or_unrecognized_research_arguments(arguments):
    worker = VosiCloudBrowserWorker("https://api.example", "secret", "worker")
    with pytest.raises(WorkerError):
        worker._execute_public_research(arguments)


def test_worker_drops_invalid_source_urls_and_fails_closed(monkeypatch):
    monkeypatch.setattr(browser_agent_core, "research_public_web", lambda _query, max_sources: {
        "sources": [{"title": "Private host", "url": "https://127.0.0.1/", "evidence": "No"}],
    })
    worker = VosiCloudBrowserWorker("https://api.example", "secret", "worker")
    with pytest.raises(WorkerError, match="No public source evidence"):
        worker._execute_public_research({"query": "research", "max_sources": 1})
