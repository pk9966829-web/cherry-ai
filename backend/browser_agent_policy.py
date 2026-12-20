"""Context-aware browser action risk preview. This module never grants execution approval."""
from __future__ import annotations
from urllib.parse import urlsplit
from browser_agent_core import BrowserAgentError, validate_public_https_url

ACTIONS={"inspect","verify_text","navigate","click_text","fill_field","close"}
BLOCKED={"submit","purchase","checkout","send","upload","download","delete","password","credential","login","account_change"}

def preview(action: str, target: str|None=None, text: str|None=None, current_url: str|None=None):
    if action not in ACTIONS:
        return {"allowed":False,"risk":"blocked","approval_required":False,"reason":"Action is not in the supported allow-list."}
    if action in {"inspect","verify_text","close"}:
        return {"allowed":True,"risk":"low","approval_required":False,"reason":"Read-only inspection, verification, or session closure."}
    if action=="navigate":
        try: safe=validate_public_https_url(target)
        except BrowserAgentError as exc: return {"allowed":False,"risk":"blocked","approval_required":False,"reason":str(exc)}
        host=urlsplit(safe).hostname
        return {"allowed":True,"risk":"medium","approval_required":True,
                "reason":"Navigation changes the active page; all navigation requires contextual approval.",
                "target":safe,"host":host}
    if action=="click_text":
        label=(target or "").strip()
        if not 1<=len(label)<=160 or any(word in label.lower() for word in BLOCKED):
            return {"allowed":False,"risk":"blocked","approval_required":False,"reason":"Target is empty or matches a blocked sensitive action."}
        return {"allowed":True,"risk":"medium","approval_required":True,"reason":"A specific public link click requires user approval.","target":label[:160]}
    if action=="fill_field":
        label=(target or "").strip()
        value=text or ""
        if not label or not 1<=len(value)<=500 or any(word in label.lower() for word in BLOCKED):
            return {"allowed":False,"risk":"blocked","approval_required":False,"reason":"Field or text is invalid or potentially sensitive."}
        return {"allowed":True,"risk":"medium","approval_required":True,"reason":"Typing into a public text/search field requires approval; form submission remains disabled.","target":label[:120],"text_preview":value[:100]}
    return {"allowed":False,"risk":"blocked","approval_required":False,"reason":"Action blocked."}
