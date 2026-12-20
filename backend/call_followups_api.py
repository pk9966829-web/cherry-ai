"""Owner-approved follow-up actions from receptionist calls."""
from __future__ import annotations
import hmac, json, re, sqlite3, uuid
from contextlib import closing
from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
import call_summary_store
import connectors_dispatch_api

router = APIRouter(prefix="/call-receptionist", tags=["CHERRY AI Call Follow-ups"])

class FollowupDraftRequest(BaseModel):
    connector_id: str = Field(pattern=r"^google_(gmail|calendar)$")
    operation: str = Field(pattern=r"^(send|create_event)$")
    payload: dict[str, Any] = Field(default_factory=dict)

class FollowupApprovalRequest(BaseModel):
    confirmation_digest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")

def _connect():
    call_summary_store.init_db()
    db = sqlite3.connect(call_summary_store.DB_PATH, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS call_followups (
        followup_id TEXT PRIMARY KEY, call_id INTEGER NOT NULL, owner_user_id TEXT NOT NULL,
        connector_id TEXT NOT NULL, operation TEXT NOT NULL, payload_json TEXT NOT NULL,
        confirmation_digest TEXT NOT NULL, idempotency_key TEXT NOT NULL, status TEXT NOT NULL,
        result_reference TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        FOREIGN KEY(call_id) REFERENCES call_summaries(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_call_followups_owner ON call_followups(owner_user_id, created_at DESC)")
    db.execute("""CREATE TABLE IF NOT EXISTS call_task_handoffs (
        handoff_id TEXT PRIMARY KEY, call_id INTEGER NOT NULL, owner_user_id TEXT NOT NULL,
        title TEXT NOT NULL, details TEXT NOT NULL, suggested_action TEXT NOT NULL,
        status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        FOREIGN KEY(call_id) REFERENCES call_summaries(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_call_task_handoffs_owner ON call_task_handoffs(owner_user_id, created_at DESC)")
    return db

def _public(row):
    return { "followup_id": row["followup_id"], "call_id": row["call_id"],
        "connector_id": row["connector_id"], "operation": row["operation"],
        "payload": json.loads(row["payload_json"]), "confirmation_digest": row["confirmation_digest"],
        "status": row["status"], "result_reference": row["result_reference"],
        "created_at": row["created_at"], "updated_at": row["updated_at"] }

def _validate_draft(connector_id, operation, payload):
    allowed = {("google_gmail","send"): {"recipient","subject","body"},
               ("google_calendar","create_event"): {"summary","description","start","end","timezone"}}
    if (connector_id, operation) not in allowed or set(payload) - allowed[(connector_id, operation)]:
        raise HTTPException(status_code=422, detail="Follow-up contains unsupported connector fields.")
    connectors_dispatch_api._validate_payload(connector_id, operation, payload)

@router.post("/calls/{call_id}/followups", status_code=201)
def create_call_followup(call_id: int, request: FollowupDraftRequest,
                         authorization: str | None = Header(default=None)):
    owner = call_summary_store._require_owner(authorization)
    payload = dict(request.payload)
    _validate_draft(request.connector_id, request.operation, payload)
    digest = connectors_dispatch_api.confirmation_digest(owner, request.connector_id, request.operation, payload)
    followup_id, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
    key = "call-followup:" + followup_id
    with closing(_connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM call_summaries WHERE id=? AND owner_user_id=?", (call_id, owner)).fetchone():
            raise HTTPException(status_code=404, detail="Call record not found.")
        db.execute("""INSERT INTO call_followups
            (followup_id,call_id,owner_user_id,connector_id,operation,payload_json,confirmation_digest,
             idempotency_key,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?, 'pending',?,?)""",
            (followup_id,call_id,owner,request.connector_id,request.operation,
             json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False),digest,key,now,now))
        row = db.execute("SELECT * FROM call_followups WHERE followup_id=?", (followup_id,)).fetchone()
        db.commit()
    return {"success":True,"followup":_public(row),"message":"Draft saved. No email or calendar event has been created."}

@router.get("/followups")
def list_call_followups(limit: int=25, authorization: str | None=Header(default=None)):
    owner = call_summary_store._require_owner(authorization)
    if not 1 <= limit <= 100: raise HTTPException(status_code=422,detail="limit must be between 1 and 100.")
    with closing(_connect()) as db:
        rows=db.execute("SELECT * FROM call_followups WHERE owner_user_id=? ORDER BY created_at DESC LIMIT ?",(owner,limit)).fetchall()
    return {"success":True,"followups":[_public(row) for row in rows]}

@router.post("/followups/{followup_id}/approve")
def approve_call_followup(followup_id: str, request: FollowupApprovalRequest,
                          authorization: str | None=Header(default=None)):
    owner=call_summary_store._require_owner(authorization)
    if not re.fullmatch(r"[0-9a-f-]{36}",followup_id): raise HTTPException(status_code=404,detail="Follow-up not found.")
    with closing(_connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM call_followups WHERE followup_id=? AND owner_user_id=?",(followup_id,owner)).fetchone()
        if row is None: raise HTTPException(status_code=404,detail="Follow-up not found.")
        if row["status"]!="pending": raise HTTPException(status_code=409,detail="Follow-up is no longer awaiting approval.")
        if not hmac.compare_digest(row["confirmation_digest"],request.confirmation_digest):
            raise HTTPException(status_code=409,detail="Approval does not match the exact saved action.")
        changed=db.execute("UPDATE call_followups SET status='executing',updated_at=? WHERE followup_id=? AND owner_user_id=? AND status='pending'",
            (datetime.now(timezone.utc).isoformat(),followup_id,owner)).rowcount
        if changed!=1: raise HTTPException(status_code=409,detail="Follow-up approval is already being processed.")
        db.commit()
    dispatch_request=connectors_dispatch_api.ConnectorDispatchRequest(
        connector_id=row["connector_id"],operation=row["operation"],payload=json.loads(row["payload_json"]),
        idempotency_key=row["idempotency_key"],confirmation_digest=row["confirmation_digest"])
    try:
        result=connectors_dispatch_api.dispatch_connector_action(dispatch_request,authorization)
        receipt=result.get("receipt",{}) if isinstance(result,dict) else {}
        reference=receipt.get("result_reference")
        nested_result=result.get("result") if isinstance(result,dict) else None
        provider_success = not (isinstance(nested_result,dict) and nested_result.get("success") is False)
        status="completed" if result.get("success") and provider_success else "needs_review"
        response={"success":status=="completed","result":result}
    except HTTPException as exc:
        status,reference="needs_review",None
        response={"success":False,"error":exc.detail,"status_code":exc.status_code}
    except Exception:
        status,reference="needs_review",None
        response={"success":False,"error":"Outcome is uncertain; review connector receipts before retrying."}
    with closing(_connect()) as db:
        db.execute("UPDATE call_followups SET status=?,result_reference=?,updated_at=? WHERE followup_id=? AND owner_user_id=? AND status='executing'",
            (status,str(reference)[:200] if reference else None,datetime.now(timezone.utc).isoformat(),followup_id,owner))
    return {"success":status=="completed","followup_id":followup_id,"status":status,**response}

@router.post("/followups/{followup_id}/reject")
def reject_call_followup(followup_id: str, authorization: str | None=Header(default=None)):
    owner=call_summary_store._require_owner(authorization)
    if not re.fullmatch(r"[0-9a-f-]{36}",followup_id): raise HTTPException(status_code=404,detail="Follow-up not found.")
    with closing(_connect()) as db:
        changed=db.execute("UPDATE call_followups SET status='rejected',updated_at=? WHERE followup_id=? AND owner_user_id=? AND status='pending'",
            (datetime.now(timezone.utc).isoformat(),followup_id,owner)).rowcount
    if changed!=1: raise HTTPException(status_code=404,detail="Pending follow-up not found.")
    return {"success":True,"followup_id":followup_id,"status":"rejected"}


class CallTaskHandoffRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    details: str = Field(default="", max_length=1200)
    suggested_action: str = Field(default="review", pattern=r"^(review|callback|calendar_followup|email_followup)$")

class CallTaskHandoffStatusRequest(BaseModel):
    status: str = Field(pattern=r"^(reviewed|dismissed)$")

def _public_handoff(row):
    return {"handoff_id":row["handoff_id"],"call_id":row["call_id"],
        "title":row["title"],"details":row["details"],
        "suggested_action":row["suggested_action"],"status":row["status"],
        "created_at":row["created_at"],"updated_at":row["updated_at"]}

@router.post("/calls/{call_id}/tasks", status_code=201)
def create_call_task_handoff(call_id:int, request:CallTaskHandoffRequest,
                              authorization:str|None=Header(default=None)):
    owner=call_summary_store._require_owner(authorization)
    title=" ".join(request.title.split()).strip()
    details=" ".join(request.details.split()).strip()
    if not title:
        raise HTTPException(status_code=422,detail="Task title cannot be blank.")
    handoff_id,now=str(uuid.uuid4()),datetime.now(timezone.utc).isoformat()
    with closing(_connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM call_summaries WHERE id=? AND owner_user_id=?",(call_id,owner)).fetchone():
            raise HTTPException(status_code=404,detail="Call record not found.")
        db.execute("""INSERT INTO call_task_handoffs
            (handoff_id,call_id,owner_user_id,title,details,suggested_action,status,created_at,updated_at)
            VALUES (?,?,?,?,?,?,'pending',?,?)""",
            (handoff_id,call_id,owner,title,details,request.suggested_action,now,now))
        row=db.execute("SELECT * FROM call_task_handoffs WHERE handoff_id=?",(handoff_id,)).fetchone()
        db.commit()
    return {"success":True,"handoff":_public_handoff(row),
        "message":"Task handoff saved for owner review. No device action has been executed."}

@router.get("/tasks")
def list_call_task_handoffs(limit:int=50,authorization:str|None=Header(default=None)):
    owner=call_summary_store._require_owner(authorization)
    if not 1<=limit<=100:
        raise HTTPException(status_code=422,detail="limit must be between 1 and 100.")
    with closing(_connect()) as db:
        rows=db.execute("SELECT * FROM call_task_handoffs WHERE owner_user_id=? ORDER BY created_at DESC LIMIT ?",(owner,limit)).fetchall()
    return {"success":True,"tasks":[_public_handoff(row) for row in rows]}

@router.patch("/tasks/{handoff_id}")
def update_call_task_handoff(handoff_id:str,request:CallTaskHandoffStatusRequest,
                             authorization:str|None=Header(default=None)):
    owner=call_summary_store._require_owner(authorization)
    if not re.fullmatch(r"[0-9a-f-]{36}",handoff_id):
        raise HTTPException(status_code=404,detail="Task handoff not found.")
    with closing(_connect()) as db:
        changed=db.execute("""UPDATE call_task_handoffs SET status=?,updated_at=?
            WHERE handoff_id=? AND owner_user_id=? AND status='pending'""",
            (request.status,datetime.now(timezone.utc).isoformat(),handoff_id,owner)).rowcount
    if changed!=1:
        raise HTTPException(status_code=404,detail="Pending task handoff not found.")
    return {"success":True,"handoff_id":handoff_id,"status":request.status}
