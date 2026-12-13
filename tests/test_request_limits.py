import asyncio

from request_limits import RequestBodyTooLarge, RequestSizeLimitMiddleware


def test_content_length_limit_rejects_before_calling_application():
    called = False

    async def application(scope, receive, send):
        nonlocal called
        called = True

    middleware = RequestSizeLimitMiddleware(application, max_bytes=4)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/upload",
        "headers": [(b"content-length", b"5")],
    }
    messages = []

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    asyncio.run(middleware(scope, receive, send))
    assert not called
    assert next(message for message in messages if message["type"] == "http.response.start")["status"] == 413


def test_duplicate_or_invalid_content_length_is_rejected():
    async def application(scope, receive, send):
        raise AssertionError("invalid request metadata must be rejected before routing")

    middleware = RequestSizeLimitMiddleware(application, max_bytes=4)
    for headers in (
        [(b"content-length", b"1"), (b"content-length", b"1")],
        [(b"content-length", b"not-a-number")],
        [(b"content-length", b"-1")],
    ):
        scope = {"type": "http", "method": "POST", "path": "/", "headers": headers}
        messages = []

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        asyncio.run(middleware(scope, receive, send))
        assert next(message for message in messages if message["type"] == "http.response.start")["status"] == 400


def test_streamed_body_limit_raises_without_content_length():
    async def application(scope, receive, send):
        await receive()

    middleware = RequestSizeLimitMiddleware(application, max_bytes=4)
    scope = {"type": "http", "method": "POST", "path": "/", "headers": []}

    async def receive():
        return {"type": "http.request", "body": b"12345", "more_body": False}

    async def send(message):
        pass

    try:
        asyncio.run(middleware(scope, receive, send))
    except RequestBodyTooLarge:
        return
    raise AssertionError("oversized streamed body was not rejected")


def test_streamed_over_limit_body_maps_to_http_413():
    from fastapi import FastAPI, Request
    from httpx import ASGITransport, AsyncClient
    from starlette.responses import JSONResponse

    app = FastAPI()
    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=4)

    @app.exception_handler(RequestBodyTooLarge)
    async def too_large_handler(request, exc):
        return JSONResponse({"detail": "too large"}, status_code=413)

    @app.post("/upload")
    async def upload(request: Request):
        return {"size": len(await request.body())}

    async def body_chunks():
        yield b"123"
        yield b"456"

    async def send_request():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/upload", content=body_chunks())

    response = asyncio.run(send_request())
    assert response.status_code == 413
    assert response.json() == {"detail": "too large"}
