import sys
from pathlib import Path
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
BACKEND=Path(__file__).resolve().parents[1]/"backend"
sys.path.insert(0,str(BACKEND))
import call_followups_api as followups
import call_summary_store, connectors_dispatch_api, identity_api

def client():
    app=FastAPI(); app.include_router(followups.router); return TestClient(app)
def auth(monkeypatch,user_id="owner-1"):
    def account(authorization):
        if authorization!="Bearer valid-session": raise HTTPException(status_code=401,detail="Invalid session")
        return {"user_id":user_id}
    monkeypatch.setattr(identity_api,"_account",account)
def setup(tmp_path,monkeypatch):
    monkeypatch.setattr(call_summary_store,"DB_PATH",tmp_path/"calls.db")
    monkeypatch.setattr(connectors_dispatch_api,"_database_path",lambda:tmp_path/"connectors.db")
    monkeypatch.setenv("CHERRY_CALL_OWNER_USER_ID","owner-1"); auth(monkeypatch)
    return call_summary_store.store_call("2026-01-01T10:00:00Z","2026-01-01T10:02:00Z",
        "+911234567890","+919876543210","completed",120,"Caller requested a callback.")
def draft():
    return {"connector_id":"google_gmail","operation":"send","payload":{
        "recipient":"caller@example.com","subject":"Following up","body":"Thank you for calling."}}
def test_draft_is_side_effect_free_and_pending(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch)
    monkeypatch.setattr(followups.connectors_dispatch_api,"dispatch_connector_action",lambda *a:pytest.fail("draft must not dispatch"))
    r=client().post(f"/call-receptionist/calls/{call_id}/followups",headers={"Authorization":"Bearer valid-session"},json=draft())
    assert r.status_code==201 and r.json()["followup"]["status"]=="pending"
    assert len(r.json()["followup"]["confirmation_digest"])==64
def test_exact_approval_dispatches_once_and_replay_is_blocked(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch); h={"Authorization":"Bearer valid-session"}
    item=client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=draft()).json()["followup"]
    calls=[]
    def dispatch(req,authorization):
        calls.append(req); return {"success":True,"receipt":{"result_reference":"gmail-id"}}
    monkeypatch.setattr(followups.connectors_dispatch_api,"dispatch_connector_action",dispatch)
    wrong=client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":"0"*64})
    assert wrong.status_code==409 and not calls
    ok=client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":item["confirmation_digest"]})
    assert ok.status_code==200 and ok.json()["status"]=="completed" and len(calls)==1
    replay=client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":item["confirmation_digest"]})
    assert replay.status_code==409 and len(calls)==1
def test_other_account_cannot_access_followup(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch); h={"Authorization":"Bearer valid-session"}
    item=client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=draft()).json()["followup"]
    auth(monkeypatch,"attacker")
    assert client().get("/call-receptionist/followups",headers=h).status_code==403
    assert client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":item["confirmation_digest"]}).status_code==403
def test_reject_and_missing_call_are_terminal(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch); h={"Authorization":"Bearer valid-session"}
    assert client().post("/call-receptionist/calls/999/followups",headers=h,json=draft()).status_code==404
    item=client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=draft()).json()["followup"]
    assert client().post(f"/call-receptionist/followups/{item['followup_id']}/reject",headers=h).json()["status"]=="rejected"
    assert client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":item["confirmation_digest"]}).status_code==409
def test_calendar_draft_validates_timezone_and_range(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch); h={"Authorization":"Bearer valid-session"}
    p={"connector_id":"google_calendar","operation":"create_event","payload":{
        "summary":"Return call","description":"Call caller","start":"2026-12-11T10:00:00+05:30",
        "end":"2026-12-11T10:30:00+05:30","timezone":"Asia/Kolkata"}}
    assert client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=p).status_code==201
    p["payload"]["end"]="2026-12-11T09:30:00+05:30"
    assert client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=p).status_code==422
def test_uncertain_dispatch_requires_manual_review_and_never_retries(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch); h={"Authorization":"Bearer valid-session"}
    item=client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=draft()).json()["followup"]
    calls=[]
    def fail(*a): calls.append(1); raise HTTPException(status_code=502,detail="provider unavailable")
    monkeypatch.setattr(followups.connectors_dispatch_api,"dispatch_connector_action",fail)
    r=client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":item["confirmation_digest"]})
    assert r.json()["status"]=="needs_review"
    assert client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,json={"confirmation_digest":item["confirmation_digest"]}).status_code==409
    assert calls==[1]


def test_call_task_handoff_is_owner_scoped_and_never_executes(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch)
    h={"Authorization":"Bearer valid-session"}
    monkeypatch.setattr(followups.connectors_dispatch_api,"dispatch_connector_action",
        lambda *a:pytest.fail("task handoff must never execute a connector"))
    r=client().post(f"/call-receptionist/calls/{call_id}/tasks",headers=h,json={
        "title":"Return caller's call","details":"Caller requested a callback.",
        "suggested_action":"callback"})
    assert r.status_code==201
    handoff=r.json()["handoff"]
    assert handoff["status"]=="pending"
    assert "No device action has been executed" in r.json()["message"]
    assert client().get("/call-receptionist/tasks",headers=h).json()["tasks"][0]["handoff_id"]==handoff["handoff_id"]
    auth(monkeypatch,"other-account")
    assert client().get("/call-receptionist/tasks",headers=h).status_code==403
    assert client().patch(f"/call-receptionist/tasks/{handoff['handoff_id']}",headers=h,
        json={"status":"reviewed"}).status_code==403

def test_call_task_handoff_requires_existing_call_and_terminal_review(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch)
    h={"Authorization":"Bearer valid-session"}
    assert client().post("/call-receptionist/calls/999/tasks",headers=h,
        json={"title":"Review caller request"}).status_code==404
    r=client().post(f"/call-receptionist/calls/{call_id}/tasks",headers=h,
        json={"title":"Review caller request"})
    handoff=r.json()["handoff"]
    assert client().patch(f"/call-receptionist/tasks/{handoff['handoff_id']}",headers=h,
        json={"status":"reviewed"}).json()["status"]=="reviewed"
    assert client().patch(f"/call-receptionist/tasks/{handoff['handoff_id']}",headers=h,
        json={"status":"dismissed"}).status_code==404

def test_provider_declared_failure_is_not_reported_completed(tmp_path,monkeypatch):
    call_id=setup(tmp_path,monkeypatch); h={"Authorization":"Bearer valid-session"}
    item=client().post(f"/call-receptionist/calls/{call_id}/followups",headers=h,json=draft()).json()["followup"]
    monkeypatch.setattr(followups.connectors_dispatch_api,"dispatch_connector_action",
        lambda *a:{"success":True,"result":{"success":False,"error":"provider rejected"},
                   "receipt":{"status":"completed","result_reference":"provider-ref"}})
    r=client().post(f"/call-receptionist/followups/{item['followup_id']}/approve",headers=h,
        json={"confirmation_digest":item["confirmation_digest"]})
    assert r.status_code==200 and r.json()["status"]=="needs_review" and r.json()["success"] is False
