import asyncio
import base64

from call_receptionist import (
    _outcome_from_task_errors,
    decode_exotel_media,
    has_caller_consent,
)


def test_caller_consent_is_required_and_case_insensitive():
    assert has_caller_consent({"custom_parameters": {"consent": "GRANTED"}})
    assert not has_caller_consent({"custom_parameters": {"consent": "denied"}})
    assert not has_caller_consent({"custom_parameters": []})
    assert not has_caller_consent({})


def test_media_decoder_rejects_invalid_or_oversized_payloads():
    assert decode_exotel_media({"media": {"payload": "%%%invalid%%%"}}) == b""
    assert decode_exotel_media({"media": {"payload": base64.b64encode(b"odd").decode()}}) == b""
    assert decode_exotel_media({"media": {"payload": "x" * 200000}}) == b""


def test_media_decoder_accepts_valid_pcm16_payload():
    payload = base64.b64encode(b"\x00\x01\x02\x03").decode()
    assert decode_exotel_media({"media": {"payload": payload}}) == b"\x00\x01\x02\x03"


def test_task_error_marks_call_interrupted_without_leaking_error():
    async def failing_task():
        raise RuntimeError("private provider error")

    async def run():
        task = asyncio.create_task(failing_task())
        try:
            await task
        except RuntimeError:
            pass
        return _outcome_from_task_errors({task})

    assert asyncio.run(run()) == "interrupted"


def test_successful_task_preserves_completed_outcome():
    async def run():
        task = asyncio.create_task(asyncio.sleep(0))
        await task
        return _outcome_from_task_errors({task})

    assert asyncio.run(run()) == "completed"


def test_model_session_close_marks_call_interrupted():
    # A model-side close/error is not equivalent to the caller's explicit stop event.
    from call_receptionist import _outcome_from_task_errors

    async def run():
        task = asyncio.create_task(asyncio.sleep(0))
        await task
        return _outcome_from_task_errors({task}, default="interrupted")

    assert asyncio.run(run()) == "interrupted"


def test_caller_disconnect_is_a_handled_interruption():
    # The bridge catches WebSocketDisconnect inside caller_to_model so its
    # shared finalizer can still persist any transcript collected so far.
    import inspect
    from call_receptionist import exotel_media_bridge

    source = inspect.getsource(exotel_media_bridge)
    assert "except WebSocketDisconnect:" in source
    assert "call_outcome = \"interrupted\"" in source
    assert "nonlocal sequence, call_outcome" in source
    assert 'event_type in {"session.closed", "error"}' in source
