"""Tiny OpenAI-compatible mock used by tests and local dry-runs without a GPU."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from urllib.parse import urlparse


DEFAULT_PLAN = {
    "speak": "Watching the mock desktop.",
    "watching": [{"label": "Notepad", "x": 120, "y": 80, "w": 200, "h": 40}],
    "steps": [
        {
            "capability": "screen.observe",
            "arguments": {},
            "title": "Observe the foreground window",
        }
    ],
}


class _Handler(BaseHTTPRequestHandler):
    plan = DEFAULT_PLAN
    requests_seen = 0

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return

    def _send(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path.endswith("/models"):
            self._send(200, {"data": [{"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"}]})
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        type(self).requests_seen += 1
        if not path.endswith("/chat/completions"):
            self._send(404, {"error": "not_found"})
            return
        try:
            request = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send(400, {"error": "invalid_json"})
            return
        content = json.dumps(type(self).plan)
        if isinstance(request, dict) and request.get("stream") is True:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            step = max(8, len(content) // 4)
            for index in range(0, len(content), step):
                piece = content[index : index + step]
                event = json.dumps({"choices": [{"delta": {"content": piece}}]})
                self.wfile.write(f"data: {event}\n\n".encode("utf-8"))
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        self._send(
            200,
            {
                "id": "mock-nemotron",
                "choices": [{"message": {"role": "assistant", "content": content}}],
            },
        )


class MockNemotronServer:
    def __init__(self, plan: dict[str, Any] | None = None, host: str = "127.0.0.1", port: int = 0) -> None:
        handler = type("MockHandler", (_Handler,), {"plan": plan or DEFAULT_PLAN, "requests_seen": 0})
        self._httpd = ThreadingHTTPServer((host, port), handler)
        self._thread = Thread(target=self._httpd.serve_forever, name="mock-nemotron", daemon=True)
        self.host = host
        self.port = int(self._httpd.server_address[1])
        self.handler = handler

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def start(self) -> "MockNemotronServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)
