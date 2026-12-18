"""Durable, bounded browser-agent task state for restart recovery and audit receipts."""
from __future__ import annotations
import json, os, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.getenv("CHERRY_BROWSER_TASK_DB", str(Path(__file__).resolve().parent / "browser_agent_tasks.sqlite3")))
MAX_TASKS = 500
TASK_STATES = {"queued", "running", "waiting_approval", "completed", "failed", "cancelled"}

def _now():
    return datetime.now(timezone.utc).isoformat()

def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("""CREATE TABLE IF NOT EXISTS browser_tasks (
        task_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, status TEXT NOT NULL,
        goal TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        steps_json TEXT NOT NULL, result_json TEXT, verified INTEGER NOT NULL DEFAULT 0,
        version INTEGER NOT NULL DEFAULT 0
    )""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_browser_tasks_owner_updated ON browser_tasks(owner_id, updated_at)")
    return con

def create_task(owner_id: str, goal: str):
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id)>128: raise ValueError("Valid owner identifier required.")
    if not isinstance(goal, str): raise ValueError("Task goal must be text.")
    goal=goal.strip()
    if not 1<=len(goal)<=1000: raise ValueError("Task goal must be 1-1000 characters.")
    task_id=uuid.uuid4().hex
    now=_now()
    with _db() as db:
        db.execute("INSERT INTO browser_tasks(task_id,owner_id,status,goal,created_at,updated_at,steps_json) VALUES(?,?,?,?,?,?,?)",
            (task_id,owner_id,"queued",goal,now,now,"[]"))
        # Retention is per account: one noisy account must never evict
        # another account's browser-task history.
        db.execute(
            "DELETE FROM browser_tasks WHERE owner_id=? AND task_id IN ("
            "SELECT task_id FROM browser_tasks WHERE owner_id=? ORDER BY updated_at ASC "
            "LIMIT MAX(0,(SELECT COUNT(*) FROM browser_tasks WHERE owner_id=?)-?))",
            (owner_id, owner_id, owner_id, MAX_TASKS),
        )
    return get_task(owner_id,task_id)

def get_task(owner_id: str, task_id: str):
    with _db() as db:
        row=db.execute("SELECT * FROM browser_tasks WHERE task_id=? AND owner_id=?",(task_id,owner_id)).fetchone()
    if not row: return None
    data=dict(row); data["steps"]=json.loads(data.pop("steps_json")); data["result"]=json.loads(data.pop("result_json") or "null"); data["verified"]=bool(data["verified"])
    return data

def list_tasks(owner_id: str, limit: int=25):
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 128:
        raise ValueError("Valid owner identifier required.")
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError("Task list limit must be an integer.")
    limit = max(1, min(limit, 50))
    with _db() as db:
        rows=db.execute("SELECT task_id FROM browser_tasks WHERE owner_id=? ORDER BY updated_at DESC LIMIT ?",(owner_id,limit)).fetchall()
    return [get_task(owner_id,row["task_id"]) for row in rows]

def update_task(owner_id: str, task_id: str, *, status: str|None=None, step: dict|None=None, result: dict|None=None, verified: bool|None=None, expected_version: int|None=None):
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id)>128:
        raise ValueError("Valid owner identifier required.")
    if status is not None and (not isinstance(status, str) or status not in TASK_STATES): raise ValueError("Unsupported task state.")
    if verified is not None and not isinstance(verified, bool):
        raise ValueError("Task verification flag must be a boolean.")
    if expected_version is not None and (
        not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 0
    ):
        raise ValueError("Expected task version must be a non-negative integer.")
    if step is not None and not isinstance(step, dict):
        raise ValueError("Task step must be an object.")
    if result is not None:
        if not isinstance(result, dict):
            raise ValueError("Task result must be an object.")
        try:
            if len(json.dumps(result, ensure_ascii=False, allow_nan=False)) > 20000:
                raise ValueError("Task result exceeds the 20 KB storage limit.")
        except (TypeError, ValueError) as exc:
            raise ValueError("Task result must contain JSON-safe values under 20 KB.") from exc
    now=_now()
    with _db() as db:
        # Serialize read/validate/write so two API workers cannot both commit
        # updates against the same browser-task version.
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM browser_tasks WHERE task_id=? AND owner_id=?",(task_id,owner_id)).fetchone()
        if not row: return None
        if expected_version is not None and row["version"]!=expected_version: raise ValueError("Task version conflict; reload before updating.")
        if row["status"] in {"completed", "failed", "cancelled"}:
            raise ValueError("Terminal task state cannot be modified.")
        steps=json.loads(row["steps_json"])
        if step is not None:
            if not isinstance(step.get("step_id"),str) or not step["step_id"] or len(step["step_id"])>100: raise ValueError("Step requires a stable step_id.")
            try:
                if len(json.dumps(step, ensure_ascii=False, allow_nan=False)) > 5000:
                    raise ValueError("Task step exceeds the 5 KB storage limit.")
            except (TypeError, ValueError) as exc:
                raise ValueError("Task step must contain JSON-safe values under 5 KB.") from exc
            # Stable step ID makes repeated updates idempotent rather than appending duplicates.
            existing=next((i for i,x in enumerate(steps) if x.get("step_id")==step["step_id"]),None)
            clean={k:v for k,v in step.items() if k in {"step_id","action","status","started_at","completed_at","receipt","verification"}}
            if existing is None: steps.append(clean)
            else: steps[existing]=clean
            if len(steps)>100: raise ValueError("Task step limit reached.")
        new_status=status or row["status"]
        if row["status"] in {"completed","failed","cancelled"} and new_status!=row["status"]: raise ValueError("Terminal task state cannot be reopened.")
        updated = db.execute("UPDATE browser_tasks SET status=?,updated_at=?,steps_json=?,result_json=?,verified=?,version=version+1 WHERE task_id=? AND owner_id=? AND version=?",
            (new_status,now,json.dumps(steps),json.dumps(result) if result is not None else row["result_json"],int(verified if verified is not None else row["verified"]),task_id,owner_id,row["version"]))
        if updated.rowcount != 1:
            raise ValueError("Task version conflict; reload before updating.")
    return get_task(owner_id,task_id)

def recoverable_tasks(owner_id: str):
    """Return unfinished tasks; mark formerly-running tasks interrupted for safe manual recovery."""
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 128:
        raise ValueError("Valid owner identifier required.")
    with _db() as db:
        rows=db.execute("SELECT task_id FROM browser_tasks WHERE owner_id=? AND status IN ('queued','running','waiting_approval') ORDER BY updated_at",(owner_id,)).fetchall()
    recovered=[]
    for row in rows:
        task=get_task(owner_id,row["task_id"])
        if task["status"]=="running":
            try:
                # Do not overwrite a concurrent update made after the recovery
                # snapshot; a version conflict means another worker won.
                task=update_task(
                    owner_id, task["task_id"], status="queued",
                    result={"recovery":"interrupted; resume only after checking the last receipt"},
                    expected_version=task["version"],
                )
            except ValueError:
                task=get_task(owner_id, row["task_id"])
                if task is None or task["status"] in {"completed", "failed", "cancelled"}:
                    continue
        recovered.append(task)
    return recovered
