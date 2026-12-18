"""Phase 3.4 controlled browser actions: explicit per-action approval, no form submission."""
from __future__ import annotations
import os, secrets, time, threading
from browser_agent_approval import consume as consume_approval_ticket
from browser_agent_core import BrowserAgentError, validate_public_https_url, _browser, _blocked_route

_SESSIONS = {}
SESSION_TTL = 600
MAX_SESSIONS = 5
_SESSION_LOCK = threading.RLock()

def _approval(token):
    expected=os.getenv("CHERRY_BROWSER_ACTION_APPROVAL_TOKEN","").strip()
    if (
        not expected or not isinstance(token, str) or not token or len(token) > 256
        or not secrets.compare_digest(token, expected)
    ):
        raise BrowserAgentError("Browser action approval token is missing or invalid.")
def _dispose_session(session):
    # Cleanup each resource independently. A failed context/browser close must
    # not prevent Chromium or the Playwright manager from being stopped.
    for resource_name, method_name in (
        ("context", "close"), ("browser", "close"), ("manager", "stop")
    ):
        resource = session.get(resource_name)
        if resource is None:
            continue
        try:
            getattr(resource, method_name)()
        except Exception:
            pass


def _cleanup():
    with _SESSION_LOCK:
        now=time.monotonic()
        for sid, session in list(_SESSIONS.items()):
            if now-session["created"]>SESSION_TTL:
                _SESSIONS.pop(sid, None)
                _dispose_session(session)
def _get(sid):
    with _SESSION_LOCK:
        _cleanup()
        session=_SESSIONS.get(sid)
        if not session: raise BrowserAgentError("Browser session expired or not found.")
        return session

def start_session(url, approval_token):
    # Hold the re-entrant lock across capacity check and browser creation so
    # simultaneous requests cannot exceed MAX_SESSIONS.
    with _SESSION_LOCK:
        return _start_session_locked(url, approval_token)

def _start_session_locked(url, approval_token):
    _approval(approval_token)
    safe=validate_public_https_url(url)
    _cleanup()
    if len(_SESSIONS)>=MAX_SESSIONS: raise BrowserAgentError("Browser session limit reached; close an existing session.")
    resources={"manager":None,"browser":None,"context":None}
    try:
        manager=_browser()
        resources["manager"]=manager
        p=manager.start()
        browser=p.chromium.launch(headless=True)
        resources["browser"]=browser
        context=browser.new_context(locale="en-US",java_script_enabled=True)
        resources["context"]=context
        page=context.new_page()
        page.set_default_timeout(8000)
        page.route("**/*",_blocked_route)
        response=page.goto(safe,wait_until="domcontentloaded",timeout=15000)
        validate_public_https_url(page.url)
        if response and response.status>=400:
            raise BrowserAgentError(f"Page returned HTTP {response.status}.")
        sid=secrets.token_urlsafe(24)
        _SESSIONS[sid]={**resources,"page":page,"created":time.monotonic()}
        return {"session_id":sid,"url":page.url,"title":page.title()[:300],"visible_text":page.locator("body").inner_text(timeout=5000)[:4000]}
    except Exception as exc:
        # Startup can fail at any stage (Playwright launch, context creation,
        # routing, navigation, or page inspection). Always unwind what exists.
        _dispose_session(resources)
        if isinstance(exc, BrowserAgentError):
            raise
        raise BrowserAgentError("Browser startup or navigation failed; partial resources were closed.") from exc
def act(session_id, action, approval_token, target=None, text=None):
    with _SESSION_LOCK:
        return _act_locked(session_id, action, approval_token, target, text)

def _act_locked(session_id, action, approval_token, target=None, text=None):
    if (
        not isinstance(session_id, str) or not 1 <= len(session_id) <= 100
        or not isinstance(action, str)
        or action not in {"navigate", "click_text", "fill_field", "verify_text", "inspect", "close"}
        or (target is not None and (not isinstance(target, str) or len(target) > 2048))
        or (text is not None and (not isinstance(text, str) or len(text) > 500))
    ):
        raise BrowserAgentError("Browser action request is invalid or exceeds its limits.")
    if action in {"navigate", "click_text", "fill_field"}:
        if not consume_approval_ticket(approval_token, action, session_id, target, text):
            raise BrowserAgentError("Missing, expired, mismatched, or already-used contextual approval ticket.")
    s=_get(session_id); page=s["page"]
    if action=="navigate":
        safe=validate_public_https_url(target)
        response=page.goto(safe,wait_until="domcontentloaded",timeout=15000)
        validate_public_https_url(page.url)
        if response and response.status>=400: raise BrowserAgentError("Navigation response was unsuccessful.")
    elif action=="click_text":
        if not isinstance(target,str) or not 1<=len(target.strip())<=160: raise BrowserAgentError("Exact visible target text required (1-160 chars).")
        locator=page.get_by_role("link",name=target.strip(),exact=True)
        if locator.count()!=1: raise BrowserAgentError("Exact link target was not uniquely located.")
        href=locator.get_attribute("href")
        if not href: raise BrowserAgentError("Link has no destination.")
        from urllib.parse import urljoin
        validate_public_https_url(urljoin(page.url,href))
        locator.click(timeout=8000)
        validate_public_https_url(page.url)
    elif action=="fill_field":
        if not isinstance(target,str) or not 1<=len(target.strip())<=120: raise BrowserAgentError("Field label required (1-120 chars).")
        if not isinstance(text,str) or not 1<=len(text)<=500 or any(ord(c)<32 and c not in "\t" for c in text): raise BrowserAgentError("Text must be 1-500 printable characters.")
        field_locator=page.get_by_label(target.strip(),exact=True)
        if field_locator.count()!=1: raise BrowserAgentError("Field label was not uniquely located.")
        field=field_locator.first
        typ=(field.get_attribute("type") or "text").lower()
        if typ not in {"text","search"}: raise BrowserAgentError("Only ordinary text and search fields may be filled.")
        field.fill(text,timeout=8000)
    elif action=="verify_text":
        if not isinstance(target,str) or not 1<=len(target.strip())<=200: raise BrowserAgentError("Expected visible text is required.")
        locator=page.get_by_text(target.strip(),exact=True)
        if locator.count()<1: raise BrowserAgentError("Expected text was not found; outcome is not verified.")
        return {"session_id":session_id,"url":page.url,"title":page.title()[:300],"verified":True,"verified_text":target.strip()[:200],"verification":"exact visible text present"}
    elif action=="inspect":
        return {"session_id":session_id,"url":page.url,"title":page.title()[:300],
                "headings":[{"level":h.evaluate("(el)=>el.tagName.toLowerCase()"),"text":h.inner_text(timeout=1000)[:250]} for h in page.locator("h1,h2,h3").all()[:20]],
                "links":[{"label":a.inner_text(timeout=1000)[:150],"url":a.get_attribute("href")} for a in page.locator("a[href]").all()[:20] if a.get_attribute("href") and a.get_attribute("href").startswith("https://")],
                "visible_text":page.locator("body").inner_text(timeout=5000)[:4000]}
    elif action=="close":
        _SESSIONS.pop(session_id, None)
        _dispose_session(s)
        return {"closed":True,"session_id":session_id}
    else: raise BrowserAgentError("Unsupported browser action.")
    return {"session_id":session_id,"url":page.url,"title":page.title()[:300],"visible_text":page.locator("body").inner_text(timeout=5000)[:4000],"action":action,"executed":True,"note":"No forms are submitted; sensitive actions must remain separately approved."}
