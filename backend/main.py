from fastapi import FastAPI, UploadFile, File, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from typing import Optional
from pathlib import Path
from uuid import uuid4
from datetime import datetime
import json
import logging
import time
import re
import base64
import hashlib
from email.mime.text import MIMEText
from docx import Document
from docx.shared import Inches, Pt

from request_limits import RequestBodyTooLarge, RequestSizeLimitMiddleware

MAX_REQUEST_BODY_BYTES = 16 * 1024 * 1024
app = FastAPI(title="VOSI Screen AI")
app.add_middleware(RequestSizeLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)


@app.exception_handler(RequestBodyTooLarge)
async def request_body_too_large_handler(request: Request, exc: RequestBodyTooLarge):
    return JSONResponse(
        status_code=413,
        content={"detail": "Request body exceeds the 16 MB limit."},
    )

# Gmail access is handled locally by this backend; no VOSI AI provider is used.
import os
import threading
from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleAuthRequest
from googleapiclient.discovery import build

load_dotenv(Path(__file__).resolve().parent / ".env")

from resource_manager import apply_library_thread_limits, resources
apply_library_thread_limits()

from companion import router as companion_router
app.include_router(companion_router)
from companion_core_api import router as companion_core_router
app.include_router(companion_core_router)
from agent_api import router as agent_router, devices as agent_devices, runtime as agent_runtime, specialist_work_orders as agent_specialist_work_orders
from agent_runtime import AgentRuntimeError
from local_command import route_local_command
from voice_api import router as voice_router
from call_receptionist import router as call_receptionist_router
from call_summary_store import router as call_summary_router
from call_followups_api import router as call_followups_router
from cloud_worker import router as cloud_worker_router
import identity_api
from personal_memory_api import router as personal_memory_router
from ecosystem_api import router as ecosystem_router
from identity_api import router as identity_router
from pairing_api import router as pairing_router
from browser_agent_api import router as browser_agent_router
from connectors_api import router as connectors_router
from connectors_oauth_api import router as connectors_oauth_router
from connectors_gmail_api import router as connectors_gmail_router
from connectors_calendar_api import router as connectors_calendar_router
from connectors_drive_api import router as connectors_drive_router
from connectors_dispatch_api import router as connectors_dispatch_router
from orchestration_api import router as orchestration_router
from mcp_compat_api import router as mcp_compat_router
from desktop_session_api import router as desktop_session_router
from live_loop_api import router as live_loop_router
from action_event_dispatcher import router as action_event_router
app.include_router(agent_router)
app.include_router(orchestration_router)
app.include_router(voice_router)
app.include_router(call_receptionist_router)
app.include_router(call_summary_router)
app.include_router(call_followups_router)
app.include_router(cloud_worker_router)
app.include_router(identity_router)
app.include_router(personal_memory_router)
app.include_router(ecosystem_router)
app.include_router(pairing_router)
app.include_router(browser_agent_router)
app.include_router(connectors_router)
app.include_router(connectors_oauth_router)
app.include_router(connectors_gmail_router)
app.include_router(connectors_calendar_router)
app.include_router(connectors_drive_router)
app.include_router(connectors_dispatch_router)
app.include_router(mcp_compat_router)
app.include_router(desktop_session_router)
app.include_router(live_loop_router)
app.include_router(action_event_router)
from tts_api import router as tts_router
from resource_api import router as resource_router
app.include_router(tts_router)
app.include_router(resource_router)

# Optional durable specialist polling; disabled unless explicitly enabled in .env.
from specialist_supervisor import build_configured_supervisor
_specialist_supervisor = build_configured_supervisor(
    store=agent_specialist_work_orders,
    runtime=agent_runtime,
)


@app.on_event("startup")
def _start_specialist_supervisor():
    resources.start_sampler(interval_seconds=2.5)
    if _specialist_supervisor is not None:
        _specialist_supervisor.start()


@app.on_event("shutdown")
def _stop_specialist_supervisor():
    resources.stop_sampler()
    if _specialist_supervisor is not None:
        _specialist_supervisor.stop()
    from tts_api import shutdown_tts
    shutdown_tts()
GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_SCOPES = [GMAIL_READ_SCOPE, GMAIL_SEND_SCOPE]
GMAIL_TOKEN_FILE = Path(__file__).resolve().parent / "gmail_token.json"
gmail_auth_state = {"status": "disconnected", "error": None}
gmail_auth_lock = threading.Lock()


def _gmail_client_config():
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to backend/.env, then restart VOSI backend.")
    return {"installed": {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]
    }}


def _gmail_credentials():
    if not GMAIL_TOKEN_FILE.is_file():
        return None
    credentials = Credentials.from_authorized_user_file(str(GMAIL_TOKEN_FILE))
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(GoogleAuthRequest())
        GMAIL_TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    return credentials if credentials.valid else None


def _run_gmail_oauth():
    try:
        flow = InstalledAppFlow.from_client_config(_gmail_client_config(), GMAIL_SCOPES)
        credentials = flow.run_local_server(
            host="localhost", port=0, open_browser=True,
            authorization_prompt_message="Approve Gmail read and send access for VOSI in your browser.",
            success_message="Gmail is connected to VOSI. You can close this browser tab.",
            access_type="offline", prompt="consent"
        )
        GMAIL_TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
        gmail_auth_state.update({"status": "connected", "error": None})
    except Exception as exc:
        gmail_auth_state.update({"status": "error", "error": str(exc)})
    finally:
        gmail_auth_lock.release()


@app.post("/gmail/connect")
def connect_gmail():
    _require_single_tenant_local_integration()
    if not gmail_auth_lock.acquire(blocking=False):
        return {"success": True, **gmail_auth_state, "message": "Gmail authorization is already running."}
    gmail_auth_state.update({"status": "connecting", "error": None})
    threading.Thread(target=_run_gmail_oauth, daemon=True).start()
    return {"success": True, "status": "connecting", "message": "A Google sign-in window should open. Approve Gmail read and send access."}


@app.get("/gmail/status")
def gmail_status():
    _require_single_tenant_local_integration()
    if gmail_auth_state["status"] == "connecting":
        return {"success": True, **gmail_auth_state}
    try:
        credentials = _gmail_credentials()
        if credentials and credentials.has_scopes([GMAIL_SEND_SCOPE]):
            gmail_auth_state.update({"status": "connected", "error": None})
        elif credentials:
            gmail_auth_state.update({"status": "reconnect_required", "error": "Reconnect Gmail and approve the send permission."})
        elif gmail_auth_state["status"] != "error":
            gmail_auth_state.update({"status": "disconnected", "error": None})
    except Exception as exc:
        gmail_auth_state.update({"status": "error", "error": str(exc)})
    return {"success": True, **gmail_auth_state}



class GmailSearchRequest(BaseModel):
    query: str
    count: int = 5

class GmailSendRequest(BaseModel):
    recipient: str
    subject: str = "Message from VOSI"
    body: str
    confirmed: bool = False


@app.post("/gmail/send")
def send_gmail_message(req: GmailSendRequest):
    _require_single_tenant_local_integration()
    recipient = (req.recipient or "").strip()
    subject = (req.subject or "Message from VOSI").strip()
    body = (req.body or "").strip()
    if not req.confirmed:
        return {"success": False, "error": "Email sending requires your confirmation in VOSI."}
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", recipient):
        return {"success": False, "error": "Enter a valid recipient email address."}
    if not body:
        return {"success": False, "error": "The email message cannot be empty."}
    if len(recipient) > 254 or len(subject) > 250 or len(body) > 20000:
        return {"success": False, "error": "The email is too long. Shorten the recipient, subject, or message."}
    try:
        credentials = _gmail_credentials()
        if not credentials:
            return {"success": False, "connected": False, "error": "Gmail is not connected. Connect Gmail from VOSI Connectors first."}
        if not credentials.has_scopes([GMAIL_SEND_SCOPE]):
            return {"success": False, "connected": True, "reconnect_required": True, "error": "Reconnect Gmail and approve the new send permission before sending."}
        message = MIMEText(body, _charset="utf-8")
        message["to"] = recipient
        message["subject"] = subject
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()
        return {"success": True, "message_id": sent.get("id"), "recipient": recipient, "subject": subject, "message": "Email sent successfully."}
    except Exception as exc:
        return {"success": False, "error": f"Could not send the email: {exc}"}



def _gmail_clean_value(value: str) -> str:
    value = re.sub(r"[^\w@.+\-\s]", " ", value or "", flags=re.UNICODE)
    value = re.sub(r"\b(?:OR|AND|NOT)\b", " ", value, flags=re.I)
    return re.sub(r"\s+", " ", value)[:120].strip()




def _gmail_has_attachment(payload: dict) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("filename"):
        return True
    return any(_gmail_has_attachment(part) for part in payload.get("parts", []) if isinstance(part, dict))


def _gmail_query_from_ai_intent(intent: dict):
    """Validate model-produced fields and build Gmail syntax from an allow-list."""
    if not isinstance(intent, dict):
        return None
    parts = []
    filters = {}
    def value(key):
        item = intent.get(key)
        return _gmail_clean_value(str(item)) if isinstance(item, str) else ""
    for key, operator in (("sender", "from"), ("recipient", "to")):
        item = value(key)
        if item:
            parts.append(f"{operator}:({item})")
            filters[key] = item
    for key in ("subject", "keywords", "filename"):
        item = value(key)
        if item:
            parts.append(f'{key}:("{item}")' if key in {"subject", "filename"} else item)
            filters[key] = item
    for key in ("after", "before"):
        item = value(key)
        if item and re.fullmatch(r"\d{4}/\d{2}/\d{2}", item):
            parts.append(f"{key}:{item}")
            filters[key] = item
    for age_key in ("newer_than", "older_than"):
        age = value(age_key)
        if age and re.fullmatch(r"\d{1,4}[dmy]", age.lower()):
            parts.append(f"{age_key}:{age.lower()}")
            filters[age_key] = age.lower()
    label = value("label")
    if label:
        parts.append(f"label:{label}")
        filters["label"] = label
    read_status = value("read_status").lower()
    if read_status in {"read", "unread"}:
        parts.append(f"is:{read_status}")
        filters["read_status"] = read_status
    for key, operator in (("has_attachment", "has:attachment"), ("starred", "is:starred"), ("important", "is:important")):
        if intent.get(key) is True:
            parts.append(operator)
            filters[key] = True
    category = value("category").lower()
    if category in {"primary", "social", "promotions", "updates", "forums"}:
        parts.append(f"category:{category}")
        filters["category"] = category
    folder = value("folder").lower()
    if folder in {"inbox", "sent", "drafts", "spam", "trash", "anywhere"}:
        parts.append(f"in:{folder}")
        filters["folder"] = folder
    if not parts:
        return None
    return {"gmail_query": " ".join(parts), "filters": filters}



def _gmail_parse_advanced_syntax(text: str):
    """Accept a limited, validated subset of Gmail's native search operators."""
    matches = re.findall(r"\b(from|to|subject|after|before|newer_than|older_than|is|has|filename|label|category|in):(\"[^\"]+\"|[^\s]+)", text, re.I)
    if not matches:
        return None
    parts = []
    filters = {}
    for operator, raw in matches:
        key = operator.lower()
        value = raw.strip('"')
        if key in {"from", "to", "subject", "filename"}:
            safe = _gmail_clean_value(value)
            if not safe:
                continue
            parts.append(f'{key}:("{safe}")' if key in {"subject", "filename"} else f"{key}:({safe})")
            filters[key] = safe
        elif key in {"after", "before"}:
            normalized = value.replace("-", "/")
            if re.fullmatch(r"\d{4}/\d{2}/\d{2}", normalized):
                parts.append(f"{key}:{normalized}")
                filters[key] = normalized
        elif key in {"newer_than", "older_than"}:
            if re.fullmatch(r"\d{1,4}[dmy]", value.lower()):
                parts.append(f"{key}:{value.lower()}")
                filters[key] = value.lower()
        elif key == "is" and value.lower() in {"read", "unread", "starred", "important"}:
            parts.append(f"is:{value.lower()}")
            filters[key] = value.lower()
        elif key == "has" and value.lower() in {"attachment", "userlabels", "nouserlabels"}:
            parts.append(f"has:{value.lower()}")
            filters[key] = value.lower()
        elif key == "label":
            safe = _gmail_clean_value(value)
            if safe:
                parts.append(f'label:"{safe}"')
                filters[key] = safe
        elif key == "category" and value.lower() in {"primary", "social", "promotions", "updates", "forums"}:
            parts.append(f"category:{value.lower()}")
            filters[key] = value.lower()
        elif key == "in" and value.lower() in {"inbox", "sent", "drafts", "spam", "trash", "anywhere"}:
            parts.append(f"in:{value.lower()}")
            filters[key] = value.lower()
    if not parts:
        return None
    return {"gmail_query": " ".join(parts), "count": 5, "filters": filters}


def _gmail_natural_query(text: str):
    """Translate common natural-language Gmail requests into safe Gmail operators."""
    original = (text or "").strip()
    lower = original.lower()
    advanced = _gmail_parse_advanced_syntax(original)
    if advanced:
        return advanced
    count_match = re.search(r"\b(?:last|latest|show|find|get)\s+(\d{1,2})(?=\s*(?:emails?|messages?)?\s*(?:$|[?.!,;]))|\b(\d{1,2})\s*(?:emails?|messages?)\b", lower)
    count_value = next((group for group in count_match.groups() if group), None) if count_match else None
    count = max(1, min(int(count_value), 50)) if count_value else (50 if re.search(r"\ball\b", lower) else 5)
    terms = []
    filters = {}

    def add(key, value):
        if value:
            filters[key] = value

    # Sender and recipient can be expressed in different word orders.
    sender_match = re.search(r"\b(?:from|by|sent\s+by)\s+(.+?)(?=\s+(?:and|about|regarding|subject|with|before|after|since|until|on|today|yesterday|this\s+week|last\s+week|last\s+month|(?:last|past)\s+\d+\s+days?|unread|read|with\s+attachment|has\s+attachment|having\s+attachment|to:)|[?.!,;]|$)", original, re.I)
    if not sender_match:
        sender_match = re.search(r"\b(?:did|has|have)\s+(.+?)\s+(?:send|sent|email|emailed|mail|mailed)\s+me\b", original, re.I)
    if sender_match:
        sender = _gmail_clean_value(sender_match.group(1))
        sender = re.sub(r"^(?:the\s+)?", "", sender, flags=re.I)
        if sender and sender.lower() not in {"someone", "anyone", "anybody"}:
            add("sender", sender)
            terms.append(("from", sender))

    recipient_match = re.search(r"\bto\s+(.+?)(?=\s+(?:from|about|regarding|subject|before|after|since|until|today|yesterday|unread|read|has\s+attachment)|[?.!,;]|$)", original, re.I)
    if recipient_match:
        recipient = _gmail_clean_value(recipient_match.group(1))
        add("recipient", recipient)
        terms.append(("to", recipient))

    subject_match = re.search(r"\bsubject\s*(?:is|:)?\s*[\"']?(.+?)[\"']?(?=\s+(?:from|to|before|after|since|until|unread|read|has\s+attachment)|[?.!,;]|$)", original, re.I)
    if subject_match:
        subject = _gmail_clean_value(subject_match.group(1))
        add("subject", subject)
        terms.append(("subject", subject))

    # Relative dates.
    today = datetime.now().date()
    date_terms = []
    if re.search(r"\btoday\b", lower):
        date_terms = [f"after:{today.strftime('%Y/%m/%d')}", f"before:{(today.fromordinal(today.toordinal()+1)).strftime('%Y/%m/%d')}"]
        add("date", "today")
    elif re.search(r"\byesterday\b", lower):
        day = today.fromordinal(today.toordinal()-1)
        date_terms = [f"after:{day.strftime('%Y/%m/%d')}", f"before:{today.strftime('%Y/%m/%d')}"]
        add("date", "yesterday")
    elif re.search(r"\b(last|past)\s+(\d+)\s+days?\b", lower):
        days = min(3650, int(re.search(r"\b(?:last|past)\s+(\d+)\s+days?\b", lower).group(1)))
        date_terms = [f"newer_than:{days}d"]
        add("date", f"last {days} days")
    elif re.search(r"\b(this|current)\s+week\b", lower):
        monday = today.fromordinal(today.toordinal() - today.weekday())
        date_terms = [f"after:{monday.strftime('%Y/%m/%d')}"]
        add("date", "this week")
    elif re.search(r"\blast\s+week\b", lower):
        monday = today.fromordinal(today.toordinal() - today.weekday())
        previous = monday.fromordinal(monday.toordinal()-7)
        date_terms = [f"after:{previous.strftime('%Y/%m/%d')}", f"before:{monday.strftime('%Y/%m/%d')}"]
        add("date", "last week")
    elif re.search(r"\blast\s+month\b", lower):
        first_this = today.replace(day=1)
        last_month_end = first_this.fromordinal(first_this.toordinal()-1)
        first_last = last_month_end.replace(day=1)
        date_terms = [f"after:{first_last.strftime('%Y/%m/%d')}", f"before:{first_this.strftime('%Y/%m/%d')}"]
        add("date", "last month")

    if re.search(r"\bunread\b", lower):
        date_terms.append("is:unread"); add("read_status", "unread")
    elif re.search(r"\bread\b", lower):
        date_terms.append("is:read"); add("read_status", "read")
    if re.search(r"\b(?:has|with|having)\s+(?:an?\s+)?attachments?\b|\battachments?\b", lower):
        date_terms.append("has:attachment"); add("attachment", True)
    if re.search(r"\bstarred\b|\bstarred\s+emails?\b", lower):
        date_terms.append("is:starred"); add("starred", True)
    if re.search(r"\bimportant\b|\bpriority\s+emails?\b", lower):
        date_terms.append("is:important"); add("important", True)
    if re.search(r"\bsent\s+(?:emails?|messages?)\b|\bin\s+my\s+sent\b", lower):
        date_terms.append("in:sent"); add("folder", "sent")
    if re.search(r"\bin\s+spam\b|\bspam\s+emails?\b", lower):
        date_terms.append("in:spam"); add("folder", "spam")
    if re.search(r"\bin\s+trash\b|\bdeleted\s+emails?\b", lower):
        date_terms.append("in:trash"); add("folder", "trash")
    if re.search(r"\b(?:anywhere|all\s+mail)\b", lower):
        date_terms.append("in:anywhere"); add("folder", "anywhere")

    category_match = re.search(r"\b(?:in\s+)?(primary|social|promotions|updates|forums)\s+(?:tab|category|emails?|messages?)?\b", lower)
    if category_match:
        category = category_match.group(1)
        date_terms.append(f"category:{category}")
        add("category", category)

    # Remove intent/control words and extracted values to leave topic/body keywords.
    cleaned = original
    for pattern in [
        r"\b(?:from|by|sent\s+by)\s+.+?(?=\s+(?:and|about|regarding|subject|with|before|after|since|until|on|today|yesterday|this\s+week|last\s+week|last\s+month|(?:last|past)\s+\d+\s+days?|unread|read|with\s+attachment|has\s+attachment)|[?.!,;]|$)",
        r"\b(?:did|has|have)\s+.+?\s+(?:send|sent|email|emailed|mail|mailed)\s+me\b",
        r"\bto\s+.+?(?=\s+(?:from|about|regarding|subject|before|after|since|until|today|yesterday|unread|read|has\s+attachment)|[?.!,;]|$)",
        r"\bsubject\s*(?:is|:)?\s*[\"']?.+?[\"']?(?=\s+(?:from|to|before|after|since|until|unread|read)|[?.!,;]|$)",
    ]:
        cleaned = re.sub(pattern, " ", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:please|can|could|would|you|vosi|gmail|emails?|e-mail|mail|messages?|message|inbox|check|search|find|look|show|read|list|tell|me|my|i|the|a|an|is|are|was|were|did|do|does|have|has|had|got|get|any|all|latest|recent|newest|last|first|whether|if|there|something|anything|for|about|regarding|with|without|past|day|days|month|months|year|years|attachment|attachments|unread|read|starred|important|today|yesterday|this|week|month|sent|received|from|by|to|on|before|after|since|until|in|tab|category)\b", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"\b\d{1,2}\b", " ", cleaned)
    cleaned = re.sub(r"[^a-z0-9@._+\-\"'\s]", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" '\"")
    if cleaned and len(cleaned) > 1:
        add("keywords", cleaned)
        # Quoted phrase is more predictable for multi-word natural-language topics.
        terms.append(("text", cleaned))

    query_parts = []
    for kind, value in terms:
        safe = _gmail_clean_value(value).replace('"', "")
        if not safe:
            continue
        if kind == "from":
            query_parts.append(f"from:({safe})")
        elif kind == "to":
            query_parts.append(f"to:({safe})")
        elif kind == "subject":
            query_parts.append(f'subject:("{safe}")')
        else:
            query_parts.append(safe)
    query_parts.extend(date_terms)
    return {"gmail_query": " ".join(query_parts), "count": count, "filters": filters}


@app.post("/gmail/search")
def search_gmail_natural(req: GmailSearchRequest):
    _require_single_tenant_local_integration()
    original = (req.query or "").strip()
    if not original or len(original) > 500:
        return {"success": False, "error": "Enter a Gmail search under 500 characters."}
    parsed = None
    try:
        ai_intent = interpret_gmail_search(original)
        parsed = _gmail_query_from_ai_intent(ai_intent) if ai_intent else None
    except Exception:
        parsed = None
    if parsed is None:
        parsed = _gmail_natural_query(original)
    try:
        credentials = _gmail_credentials()
        if not credentials:
            return {"success": False, "connected": False, "error": "Gmail is not connected. Use the VOSI Connectors menu and choose Connect Gmail first."}
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        safe_count = max(1, min(int(req.count or parsed["count"]), 50))
        response = service.users().messages().list(
            userId="me", maxResults=safe_count, q=parsed["gmail_query"] or None
        ).execute()
        messages = []
        for item in response.get("messages", []):
            message = service.users().messages().get(
                userId="me", id=item["id"], format="metadata",
                metadataHeaders=["From", "To", "Subject", "Date"]
            ).execute()
            headers = {h["name"].lower(): h["value"] for h in message.get("payload", {}).get("headers", [])}
            messages.append({
                "id": message.get("id"),
                "sender": headers.get("from", "Unknown sender"),
                "recipient": headers.get("to", ""),
                "subject": headers.get("subject", "(No subject)"),
                "date": headers.get("date", ""),
                "snippet": message.get("snippet", ""),
                "unread": "UNREAD" in message.get("labelIds", []),
                "starred": "STARRED" in message.get("labelIds", []),
                "important": "IMPORTANT" in message.get("labelIds", []),
                "has_attachment": _gmail_has_attachment(message.get("payload", {}))
            })
        return {
            "success": True, "connected": True, "count": len(messages),
            "search_text": original, "gmail_query": parsed["gmail_query"],
            "filters": parsed["filters"], "messages": messages
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@app.get("/gmail/messages")
def latest_gmail_messages(count: int = 5, q: str = ""):
    _require_single_tenant_local_integration()
    """Read latest Gmail messages, or search using Gmail's native query syntax."""
    safe_count = max(1, min(count, 10))
    search_query = (q or "").strip()[:200]
    try:
        credentials = _gmail_credentials()
        if not credentials:
            return {"success": False, "connected": False, "error": "Gmail is not connected. Use the VOSI Connectors menu and choose Connect Gmail first."}
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        list_args = {"userId": "me", "maxResults": safe_count}
        if search_query:
            list_args["q"] = search_query
        response = service.users().messages().list(**list_args).execute()
        messages = []
        for item in response.get("messages", []):
            message = service.users().messages().get(
                userId="me", id=item["id"], format="metadata",
                metadataHeaders=["From", "Subject", "Date"]
            ).execute()
            headers = {header["name"].lower(): header["value"] for header in message.get("payload", {}).get("headers", [])}
            messages.append({
                "id": message.get("id"),
                "sender": headers.get("from", "Unknown sender"),
                "subject": headers.get("subject", "(No subject)"),
                "date": headers.get("date", ""),
                "snippet": message.get("snippet", "")
            })
        return {"success": True, "connected": True, "count": len(messages), "query": search_query, "messages": messages}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


from pipeline import ScreenPipeline
from companion_brain import (
    answer_companion, get_companion_memories, delete_companion_memory, _safe_task_plan,
)
from brain import analyze_screen_question, draft_letter, interpret_gmail_search
from database import save_interaction, get_recent_interactions, get_recent_tasks, get_recent_observations, save_task_state

# Local bridge used only by the VOSI Chrome extension.
browser_pending_command = None
browser_results = {}

class BrowserSearchRequest(BaseModel):
    request_id: str
    query: str
    budget: Optional[float] = None

class BrowserResultsRequest(BaseModel):
    request_id: str
    products: list[dict] = []

@app.post("/browser/search")
def queue_browser_search(req: BrowserSearchRequest):
    _require_single_tenant_local_integration()
    global browser_pending_command
    query = (req.query or "").strip()
    if not query or len(query) > 180 or len(req.request_id) > 100:
        return {"success": False, "error": "Enter a product search under 180 characters."}
    browser_pending_command = {"request_id": req.request_id, "query": query, "budget": req.budget}
    browser_results.pop(req.request_id, None)
    return {"success": True, "message": "Waiting for the VOSI Chrome extension."}

def _require_paired_browser(authorization: Optional[str]):
    scheme, separator, token = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Pair this Chrome extension with VOSI first.")
    try:
        device = agent_devices.authenticate(token.strip())
    except AgentRuntimeError as exc:
        raise HTTPException(status_code=401, detail="Chrome device credential is invalid or revoked.") from exc
    if device.get("platform") != "browser":
        raise HTTPException(status_code=403, detail="This device is not registered as a browser.")
    return device

@app.get("/browser/command")
def get_browser_command(authorization: Optional[str] = Header(default=None)):
    _require_single_tenant_local_integration()
    _require_paired_browser(authorization)
    return {"success": True, "command": browser_pending_command}

@app.post("/browser/ack/{request_id}")
def acknowledge_browser_command(request_id: str, authorization: Optional[str] = Header(default=None)):
    _require_single_tenant_local_integration()
    _require_paired_browser(authorization)
    global browser_pending_command
    if browser_pending_command and browser_pending_command.get("request_id") == request_id:
        browser_pending_command = None
    return {"success": True}

@app.post("/browser/results")
def receive_browser_results(req: BrowserResultsRequest, authorization: Optional[str] = Header(default=None)):
    _require_single_tenant_local_integration()
    _require_paired_browser(authorization)
    if len(req.products) > 30:
        req.products = req.products[:30]
    browser_results[req.request_id] = {"products": req.products}
    return {"success": True}

@app.get("/browser/results/{request_id}")
def read_browser_results(request_id: str):
    _require_single_tenant_local_integration()
    result = browser_results.get(request_id)
    if not result:
        return {"success": False, "pending": True}
    return {"success": True, "results": result}


_cors_origins = [
    origin.strip() for origin in os.getenv("VOSI_CORS_ORIGINS", "http://localhost:1420,http://127.0.0.1:1420,http://[::1]:1420,tauri://localhost,http://tauri.localhost,https://tauri.localhost").split(",")
    if origin.strip()
]
_cors_origins = _cors_origins or ["http://localhost:1420", "http://127.0.0.1:1420", "http://[::1]:1420", "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

_operational_logger = logging.getLogger("cherry_ai.operational")
_operational_logger.setLevel(logging.INFO)


@app.middleware("http")
async def operational_request_log(request: Request, call_next):
    """Emit bounded JSON request telemetry without logging user data or query strings."""
    supplied_id = request.headers.get("x-request-id", "")
    request_id = supplied_id if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", supplied_id) else uuid4().hex
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = request.scope.get("route")
        route_template = getattr(route, "path", "unmatched")
        _operational_logger.info(json.dumps({
            "event": "http_request",
            "request_id": request_id,
            "method": request.method,
            "route": route_template,
            "status_code": status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        }, separators=(",", ":"), sort_keys=True))

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)
LETTER_DIR = Path.home() / "Documents" / "VOSI" / "Letters"
LETTER_DIR.mkdir(parents=True, exist_ok=True)
pipeline = ScreenPipeline()
_account_pipelines = {}
_account_pipelines_lock = threading.Lock()
_ACCOUNT_PIPELINE_LIMIT = 32
_ACCOUNT_UPLOAD_ROOT = Path(os.getenv(
    "VOSI_ACCOUNT_UPLOAD_DIR",
    str(Path(__file__).resolve().parent / "account_uploads"),
)).expanduser()
# Live screen frames are ephemeral; remove stale frame files after a process restart.
if _ACCOUNT_UPLOAD_ROOT.is_dir():
    for stale_frame in _ACCOUNT_UPLOAD_ROOT.glob("*/screen_*"):
        try:
            stale_frame.unlink(missing_ok=True)
        except OSError:
            pass


def _account_user_id(account_token: str | None) -> str | None:
    if not account_token:
        if os.getenv("VOSI_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes"}:
            raise HTTPException(status_code=401, detail="Sign in to your VOSI account to access private data.")
        return None
    try:
        return identity_api.store.authenticate(account_token.strip())["user_id"]
    except identity_api.IdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _require_single_tenant_local_integration():
    if os.getenv("VOSI_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes"}:
        raise HTTPException(
            status_code=503,
            detail="This local integration is not account-isolated yet and is disabled in multi-tenant mode.",
        )


def _pipeline_for_user(user_id: str | None):
    if user_id is None:
        return pipeline
    with _account_pipelines_lock:
        instance = _account_pipelines.get(user_id)
        if instance is None:
            instance = ScreenPipeline(user_id=user_id)
            _account_pipelines[user_id] = instance
            while len(_account_pipelines) > _ACCOUNT_PIPELINE_LIMIT:
                oldest_user = next(iter(_account_pipelines))
                if oldest_user == user_id and len(_account_pipelines) > 1:
                    oldest_user = next(key for key in _account_pipelines if key != user_id)
                _account_pipelines.pop(oldest_user, None)
        return instance


def _screen_upload_dir(user_id: str | None) -> Path:
    if user_id is None:
        return UPLOAD_DIR
    account_key = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]
    directory = _ACCOUNT_UPLOAD_ROOT / account_key
    directory.mkdir(parents=True, exist_ok=True)
    return directory


class AskRequest(BaseModel):
    message: str
    include_screen: bool = False


class NativeExecutionRequest(BaseModel):
    command: str


class TaskRequest(BaseModel):
    task_name: Optional[str] = None
    step: Optional[str] = None
    action: str


class AwarenessRequest(BaseModel):
    enabled: bool


class LetterDraftRequest(BaseModel):
    recipient: str = ""
    sender: str = ""
    subject: str = ""
    purpose: str
    tone: str = "professional"


@app.get("/")
def root():
    return {
        "success": True,
        "message": "VOSI backend is running",
        "version": "0.4.0",
        "ai": "OpenAI Responses API",
        "endpoints": ["GET /", "GET /state", "GET /workflow", "GET /history", "POST /screen", "POST /ask", "POST /letter/draft", "GET /letter/file/{filename}", "POST /task", "POST /awareness", "GET /companion/memories", "DELETE /companion/memories/{memory_id}", "POST /companion/voice"],
    }


@app.get("/health/live")
def health_live():
    """Liveness probe: the API process is responding."""
    return {"status": "alive"}


@app.get("/health/ready")
def health_ready():
    """Verify persistent stores and required production security configuration."""
    try:
        from database import get_connection

        # ScreenPipeline initializes the schema once at process startup. A readiness
        # probe must be read-only and must not run migrations/DDL on every poll.
        with get_connection() as db:
            db.execute("SELECT 1")
        with agent_runtime._connect() as db:
            db.execute("SELECT 1")
        with identity_api.store._connect() as db:
            db.execute("SELECT 1")
        get_companion_memories(limit=1)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="VOSI storage is not ready.") from exc

    multi_tenant = os.getenv("VOSI_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes"}
    if multi_tenant:
        if len(os.getenv("VOSI_AGENT_TOKEN", "").strip()) < 32:
            raise HTTPException(status_code=503, detail="VOSI_AGENT_TOKEN must contain at least 32 characters in multi-tenant mode.")
        if len(os.getenv("VOSI_IDENTITY_CHALLENGE_SECRET", "").strip()) < 32:
            raise HTTPException(status_code=503, detail="VOSI_IDENTITY_CHALLENGE_SECRET must contain at least 32 characters.")
        if not all(os.getenv(key, "").strip() for key in (
            "VOSI_SMTP_HOST", "VOSI_SMTP_USERNAME", "VOSI_SMTP_PASSWORD", "VOSI_SMTP_FROM",
        )):
            raise HTTPException(status_code=503, detail="SMTP verification delivery must be configured in multi-tenant mode.")
        allowed_native_origins = {"tauri://localhost", "http://localhost", "http://127.0.0.1"}
        if "*" in _cors_origins or any(
            not origin.startswith("https://") and origin not in allowed_native_origins
            for origin in _cors_origins
        ):
            raise HTTPException(
                status_code=503,
                detail="Set VOSI_CORS_ORIGINS to explicit HTTPS trusted origins and approved local native-app origins in multi-tenant mode.",
            )

    return {
        "status": "ready",
        "mode": "multi-tenant" if multi_tenant else "single-user",
        "storage": "sqlite-single-instance",
    }


@app.get("/state")
def get_state(x_vosi_account_token: str | None = Header(default=None)):
    user_id = _account_user_id(x_vosi_account_token)
    active_pipeline = _pipeline_for_user(user_id)
    return {"success": True, **active_pipeline.get_state()}


@app.get("/history")
def get_history(limit: int = 20, x_vosi_account_token: str | None = Header(default=None)):
    user_id = _account_user_id(x_vosi_account_token)
    """Return persisted VOSI chat interactions, task history, and screen observation metadata."""
    safe_limit = max(1, min(limit, 100))
    return {
        "success": True,
        "interactions": get_recent_interactions(safe_limit, user_id=user_id),
        "tasks": get_recent_tasks(safe_limit, user_id=user_id),
        "observations": get_recent_observations(safe_limit, user_id=user_id),
        "privacy_note": "The database stores chat text, task progress, and screenshot metadata; image files themselves are not stored in SQLite.",
    }


@app.get("/workflow")
def get_workflow(x_vosi_account_token: str | None = Header(default=None)):
    """Return only this account's recent screen context, task state, and Q&A."""
    user_id = _account_user_id(x_vosi_account_token)
    active_pipeline = _pipeline_for_user(user_id)
    return {
        "success": True,
        "task_state": active_pipeline.task.get_task_state(),
        "recent_screens": active_pipeline.get_state().get("recent_screens", []),
        "screen_changes": active_pipeline.get_recent_screen_changes(limit=10),
        "recent_interactions": get_recent_interactions(limit=20, user_id=user_id),
        "note": "Chat interactions and task progress are persisted in the local SQLite database.",
    }


def _shrink_screen_upload(file_path: Path) -> None:
    """Reduce a large screen image before it is stored. Small images are left unchanged."""
    try:
        from PIL import Image
        from resource_manager import resources

        max_edge = int(resources.screen_policy()["max_edge"])
        with Image.open(file_path) as image:
            image = image.convert("RGB")
            width, height = image.size
            edge = max(width, height)
            if edge <= max_edge:
                return
            scale = max_edge / edge
            resized = image.resize((max(1, int(width * scale)), max(1, int(height * scale))))
            image_format = "PNG" if file_path.suffix.lower() == ".png" else "JPEG"
            if image_format == "JPEG":
                resized.save(file_path, format="JPEG", quality=72, optimize=True)
            else:
                resized.save(file_path, format="PNG", optimize=True)
    except Exception:
        return


@app.post("/screen")
async def receive_screen(
    file: UploadFile = File(...),
    x_vosi_account_token: str | None = Header(default=None),
):
    user_id = _account_user_id(x_vosi_account_token)
    active_pipeline = _pipeline_for_user(user_id)
    # Keep account screenshots outside the public /uploads static mount.
    content_type = (file.content_type or "").lower()
    suffix_by_type = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
    }
    suffix = suffix_by_type.get(content_type)
    if not suffix:
        raise HTTPException(status_code=415, detail="Upload a PNG, JPEG or WebP screen image.")
    payload = await file.read(8 * 1024 * 1024 + 1)
    if len(payload) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Screen image exceeds the 8 MB upload limit.")
    file_path = _screen_upload_dir(user_id) / f"screen_{uuid4().hex}{suffix}"
    file_path.write_bytes(payload)
    _shrink_screen_upload(file_path)
    return active_pipeline.process_image(str(file_path))






def _is_loopback_client(request: Request) -> bool:
    host = request.client.host if request.client else ""
    try:
        import ipaddress
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
@app.get("/execution-agent/status")
def execution_agent_status():
    """Report native execution and optional standalone-agent availability."""
    mounted_agent_routes = [
        route.path for route in app.routes if hasattr(route, "path")
        and (route.path.startswith("/vosi-execution"))
    ]
    native_capabilities = [
        "open_app_or_website", "youtube_search", "web_search", "calculator",
        "volume_set", "volume_up_down_mute", "pc_lock", "wifi_settings",
        "bluetooth_settings", "screenshot", "timer_shortcut",
    ]
    return {
        "success": True,
        "available": True,
        "executor": "native_allowlisted_command_router",
        "platform": os.name,
        "native_capabilities": native_capabilities,
        "standalone_agent_available": bool(mounted_agent_routes),
        "standalone_agent_routes": mounted_agent_routes,
        "message": "Native command executor is loaded. Commands run only through the allowlisted local router; unsupported commands are not passed to a shell.",
    }


@app.post("/execution-agent/execute")
def execute_native_command(
    req: NativeExecutionRequest,
    request: Request,
    x_vosi_account_token: str | None = Header(default=None),
):
    """Execute an allowlisted command on the backend host; loopback only."""
    if not _is_loopback_client(request):
        raise HTTPException(status_code=403, detail="Native PC execution is available only from the local desktop app/browser.")
    _account_user_id(x_vosi_account_token)
    command = (req.command or "").strip()
    if not command or len(command) > 2000:
        raise HTTPException(status_code=422, detail="Enter a command between 1 and 2000 characters.")
    result = route_local_command(command)
    if result is None:
        return {"success": False, "supported": False, "executed": False,
                "message": "This command is not supported by the native allowlist. No action was taken."}
    requires_confirmation = bool(result.get("requires_confirmation"))
    executed = bool(result.get("success")) and not requires_confirmation
    return {
        "success": bool(result.get("success")),
        "supported": True,
        "executed": executed,
        "requires_confirmation": requires_confirmation,
        "command": command,
        "result": result,
        "message": result.get("understanding", "Command processed."),
    }

@app.post("/ask")
def ask_screen_ai(
    req: AskRequest,
    request: Request,
    x_vosi_account_token: str | None = Header(default=None),
):
    user_id = _account_user_id(x_vosi_account_token)
    active_pipeline = _pipeline_for_user(user_id)
    message = (req.message or "").strip()
    if not message:
        return {"success": False, "error": "Message cannot be empty"}

    # Local allowlisted commands are intercepted before any AI/provider call,
    # even while screen observation is active. Unrecognised requests continue
    # to the normal screen-aware AI path below.
    local_result = route_local_command(message) if _is_loopback_client(request) else None
    if local_result is not None:
        return {"success": local_result.get("success", False), "message": message,
                "brain": local_result, "local_command": True, "screen_used": False}

    state = active_pipeline.get_state()
    recent_frames = active_pipeline.get_recent_screen_frames() if req.include_screen else []
    recent_paths = [frame["path"] for frame in recent_frames]
    latest_path = recent_paths[-1] if recent_paths else (
        active_pipeline.latest_screen_path if req.include_screen else None
    )
    prior_interactions = get_recent_interactions(limit=8, user_id=user_id)

    paired_devices = agent_devices.list_devices(user_id=user_id)
    online_desktops = [
        device for device in paired_devices
        if device.get("platform") == "desktop"
        and device.get("status") not in {"revoked", "offline"}
    ]
    origin_device_id = online_desktops[0].get("device_id") if len(online_desktops) == 1 else None

    # Screen-aware direct click requests can now enter the existing account-bound
    # task ledger. The visual model only proposes a control label; the registered
    # desktop executor re-identifies it live and still requires both approvals.
    if req.include_screen:
        result = analyze_screen_question(
            message,
            latest_path,
            state.get("recent_context") or [],
            state.get("task") or {},
            image_paths=recent_paths if req.include_screen else [],
            interactions=prior_interactions,
            screen_changes=active_pipeline.get_recent_screen_changes(limit=10),
        )
        proposed = result.get("screen_action")
        direct_click = bool(re.search(
            r"^\s*(?:please\s+)?(?:click|tap)\b|\b(?:can|could|would)\s+you\s+(?:please\s+)?(?:click|tap)\b|\bi want you to\s+(?:click|tap)\b",
            message, re.I,
        ))
        allowed_control_types = {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"}
        if direct_click and origin_device_id and isinstance(proposed, dict) and proposed.get("capability") == "device.ui.click_named_element":
            arguments = proposed.get("arguments")
            if (isinstance(arguments, dict)
                    and set(arguments) in ({"name"}, {"name", "control_type"})
                    and isinstance(arguments.get("name"), str)
                    and 1 <= len(arguments["name"].strip()) <= 160
                    and (arguments.get("control_type") is None or arguments.get("control_type") in allowed_control_types)):
                click_task = _safe_task_plan({
                    "goal": message[:1200],
                    "steps": [{
                        "step_id": "screen-click-1",
                        "capability": "device.ui.click_named_element",
                        "target_platform": "desktop",
                        "title": "Click the visible “" + arguments["name"].strip()[:100] + "” control",
                        "arguments": arguments,
                        "depends_on": [],
                        "expected_outcome": "The uniquely matching visible control receives the requested click",
                        "checkpoint_after": False,
                        "verification_required": False,
                    }],
                }, message, agent_runtime, paired_devices, origin_device_id, user_id)
                if click_task:
                    result["task_plan"] = click_task
                    result["action"] = "planned"
                    result["understanding"] = (result.get("understanding", "")
                        + "\n\nI queued that screen action. It will run only after the paired-device approval and Windows confirmation; I have not clicked it yet.")
        result["companion_brain"] = False
    else:
        # The existing desktop UI contract has no device-id field. When exactly one
        # online desktop is paired, safely attribute tasks to that local executor so
        # its task updates and approval prompts return to the originating machine.
        online_desktops = [
            device for device in paired_devices
            if device.get("platform") == "desktop"
            and device.get("status") not in {"revoked", "offline"}
        ]
        result = answer_companion(
            message,
            recent_interactions=prior_interactions,
            task_state=state.get("task") or {},
            runtime=agent_runtime,
            paired_devices=paired_devices,
            origin_device_id=origin_device_id,
            user_id=user_id,
        )
        result["companion_brain"] = True

    progress_data = result.get("workflow_update") or {}
    if result.get("success") and progress_data:
        state["task"] = active_pipeline.task.apply_workflow_update(progress_data)
        if state["task"].get("task"):
            save_task_state(state["task"], status="active", user_id=user_id)

    answer = result.get("understanding", "")
    interaction = active_pipeline.context.add_interaction(
        message,
        answer,
        screens_considered=result.get("screens_considered", 0),
        task=state.get("task") or {},
    )
    persisted_interaction = save_interaction(
        message,
        answer,
        screens_considered=result.get("screens_considered", 0),
        task=state.get("task") or {},
        user_id=user_id,
    )

    return {
        "success": result.get("success", False),
        "message": message,
        "brain": result,
        "task_state": state.get("task") or {},
        "recent_context": state.get("recent_context") or [],
        "recent_screens": state.get("recent_screens") or [],
        "screen_changes": active_pipeline.get_recent_screen_changes(limit=10),
        "recent_interactions": get_recent_interactions(limit=8, user_id=user_id),
        "interaction_recorded": bool(interaction) and bool(persisted_interaction),
        "screen_used": bool(latest_path and req.include_screen),
    }


@app.get("/companion/memories")
def list_companion_memories(
    limit: int = 50,
    x_vosi_account_token: str | None = Header(default=None),
):
    """List only this account's non-sensitive companion memories."""
    user_id = _account_user_id(x_vosi_account_token)
    return {"success": True, "memories": get_companion_memories(limit=limit, user_id=user_id)}


@app.delete("/companion/memories/{memory_id}")
def remove_companion_memory(
    memory_id: int,
    x_vosi_account_token: str | None = Header(default=None),
):
    """Let the user remove only a memory belonging to this account."""
    user_id = _account_user_id(x_vosi_account_token)
    removed = delete_companion_memory(memory_id, user_id=user_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Memory not found.")
    return {"success": True, "deleted": True, "memory_id": memory_id}


@app.post("/letter/draft")
def create_letter_draft(req: LetterDraftRequest):
    _require_single_tenant_local_integration()
    recipient = (req.recipient or "").strip()
    purpose = (req.purpose or "").strip()
    if not recipient:
        return {"success": False, "error": "Tell VOSI who the letter should be addressed to."}
    if not purpose:
        return {"success": False, "error": "Describe what the letter should say."}
    if len(purpose) > 5000 or any(len(value) > 240 for value in (req.recipient, req.sender, req.subject, req.tone)):
        return {"success": False, "error": "Letter details are too long. Shorten them and try again."}
    allowed_tones = {"professional", "friendly", "formal", "appreciative", "firm but respectful"}
    tone = req.tone.strip().lower() or "professional"
    if tone not in allowed_tones:
        return {"success": False, "error": "Choose one of the available letter tones."}

    try:
        letter_text = draft_letter(
            recipient=recipient,
            sender=req.sender.strip(),
            subject=req.subject.strip(),
            purpose=purpose,
            tone=tone,
        )
        filename = f"VOSI-Letter-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}.docx"
        file_path = LETTER_DIR / filename

        document = Document()
        section = document.sections[0]
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        normal = document.styles["Normal"]
        normal.font.name = "Arial"
        normal.font.size = Pt(11)
        for line in letter_text.splitlines():
            document.add_paragraph(line if line.strip() else "")
        document.core_properties.title = req.subject.strip() or "VOSI Letter Draft"
        document.save(file_path)
        return {
            "success": True,
            "letter_text": letter_text,
            "filename": filename,
            "file_path": str(file_path.resolve()),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@app.get("/letter/file/{filename}")
def download_letter_draft(filename: str):
    _require_single_tenant_local_integration()
    if not re.fullmatch(r"VOSI-Letter-\d{8}-\d{6}-[a-f0-9]{6}\.docx", filename):
        return {"success": False, "error": "Invalid letter file name."}
    file_path = (LETTER_DIR / filename).resolve()
    if file_path.parent != LETTER_DIR.resolve() or not file_path.is_file():
        return {"success": False, "error": "Letter file was not found."}
    return FileResponse(
        path=file_path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=filename,
    )


@app.post("/task")
def manage_task(
    req: TaskRequest,
    x_vosi_account_token: str | None = Header(default=None),
):
    user_id = _account_user_id(x_vosi_account_token)
    active_pipeline = _pipeline_for_user(user_id)
    action = (req.action or "").lower().strip()
    if action == "start":
        state = active_pipeline.start_task(req.task_name or "Untitled task")
        save_task_state(state, status="active", user_id=user_id)
        return {"success": True, "action": "start", "task_state": state}
    if action == "stop":
        previous_state = active_pipeline.task.get_task_state()
        if previous_state.get("task"):
            save_task_state(previous_state, status="stopped", user_id=user_id)
        active_pipeline.task.task = None
        active_pipeline.task.current_step = None
        active_pipeline.task.completed_steps = []
        active_pipeline.task.next_step = None
        active_pipeline.task.created_at = None
        active_pipeline.task.task_key = None
        return {"success": True, "action": "stop", "task_state": active_pipeline.task.get_task_state()}
    if action in {"set_step", "complete_step", "next_step"}:
        if not req.step:
            return {"success": False, "error": "step is required"}
        if action == "set_step":
            state = active_pipeline.set_current_step(req.step)
        elif action == "complete_step":
            state = active_pipeline.complete_step(req.step)
        else:
            state = active_pipeline.set_next_step(req.step)
        if state.get("task"):
            save_task_state(state, status="active", user_id=user_id)
        return {"success": True, "action": action, "task_state": state}
    return {"success": False, "error": "Unknown action. Use start|stop|set_step|complete_step|next_step"}


@app.post("/awareness")
def set_awareness(
    req: AwarenessRequest,
    x_vosi_account_token: str | None = Header(default=None),
):
    user_id = _account_user_id(x_vosi_account_token)
    active_pipeline = _pipeline_for_user(user_id)
    return {
        "success": True,
        "awareness_enabled": req.enabled,
        "message": "Screen awareness enabled. Client should start capturing." if req.enabled else "Screen awareness disabled.",
        "state": active_pipeline.get_state(),
    }
