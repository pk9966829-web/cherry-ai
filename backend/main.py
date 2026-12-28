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
from tts_api import router as tts_router
app.include_router(tts_router)

# Optional durable specialist polling; disabled unless explicitly enabled in .env.
from specialist_supervisor import build_configured_supervisor
_specialist_supervisor = build_configured_supervisor(
    store=agent_specialist_work_orders,
    runtime=agent_runtime,
)


@app.on_event("startup")
def _start_specialist_supervisor():
    if _specialist_supervisor is not None:
        _specialist_supervisor.start()


@app.on_event("shutdown")
def _stop_specialist_supervisor():
    if _specialist_supervisor is not None:
        _specialist_supervisor.stop()
