"""Regression contracts for browser voice interruption and recovery.

These source-level checks complement backend transcript tests and manual audio
hardware checks. They do not claim to measure microphone quality or latency.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "screen ai" / "index.html").read_text(encoding="utf-8")


def test_speech_cancellation_invalidates_stale_utterance_callbacks():
    assert "let activeSpeechUtterance = null;" in HTML
    assert "let speechGeneration = 0;" in HTML
    assert "function stopCherryAISpeech()" in HTML
    assert "speechGeneration += 1;" in HTML
    assert "activeSpeechUtterance = null;" in HTML
    assert "window.speechSynthesis.cancel();" in HTML
    assert "generation !== speechGeneration" in HTML


def test_mic_button_can_interrupt_playback_before_listening():
    mic = HTML.index("micBtn?.addEventListener('click'")
    body = HTML[mic:mic + 1100]
    assert "window.speechSynthesis?.speaking || activeSpeechUtterance" in body
    assert "stopCherryAISpeech();" in body
    assert "startVoiceRecognition('push')" in body


def test_new_recognition_session_cancels_current_speech():
    start = HTML.index("function startVoiceRecognition(mode)")
    body = HTML[start:start + 1000]
    assert "if (window.speechSynthesis?.speaking || activeSpeechUtterance) stopCherryAISpeech();" in body
    assert "stopVoiceRecognition();" in body


def test_stale_speech_end_cannot_restart_hands_free_after_cancel():
    speak = HTML.index("function speakCherryAI(text)")
    body = HTML[speak:speak + 2600]
    assert "const generation = speechGeneration;" in body
    assert "generation !== speechGeneration || activeSpeechUtterance !== utterance" in body
    assert "&& vosiSettings.voiceInput) startVoiceRecognition('handsfree')" in body


def test_voice_reply_toggle_and_settings_reset_cancel_generation_safely():
    assert "if (!event.currentTarget.checked) stopCherryAISpeech();" in HTML
    assert "stopVoiceRecognition(); stopCherryAISpeech(); setVoiceStatus('Settings restored to defaults.');" in HTML


def test_voice_status_distinguishes_speaking_from_microphone_listening():
    assert "const speaking = !!window.speechSynthesis?.speaking || /speaking/i.test(text);" in HTML
    assert "CHERRY AI speaking" in HTML
    assert "Microphone listening" in HTML
