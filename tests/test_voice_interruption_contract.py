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


def test_voice_recognition_retries_are_generation_scoped_and_backed_off():
    assert "let recognitionGeneration = 0;" in HTML
    assert "let handsFreeRetryTimer = null;" in HTML
    assert "let handsFreeRetryDelay = 500;" in HTML
    assert "recognitionGeneration += 1;" in HTML
    assert "window.clearTimeout(handsFreeRetryTimer);" in HTML
    assert "sessionGeneration !== recognitionGeneration" in HTML
    assert "handsFreeRetryDelay = Math.min(handsFreeRetryDelay * 2, 8000);" in HTML
    assert "handsFreeRetryTimer !== null" in HTML


def test_voice_microphone_disconnect_stops_hands_free_without_retry_loop():
    assert "event.error === 'audio-capture'" in HTML
    assert "No microphone is available or the device was disconnected." in HTML
    assert "saveCherryAISettings();" in HTML
    assert "stopVoiceRecognition();" in HTML


def test_voice_permission_and_network_errors_have_distinct_recovery_paths():
    assert "event.error === 'not-allowed' || event.error === 'service-not-allowed'" in HTML
    assert "Allow it in Windows Privacy settings and your browser site permissions." in HTML
    assert "event.error === 'network'" in HTML
    assert "Speech service connection lost. CHERRY AI will retry with a short backoff." in HTML


def test_voice_start_failure_restores_mic_controls_and_placeholder():
    assert "Could not start voice input. Check browser microphone permissions and reconnect your microphone." in HTML
    assert "isListening = false;" in HTML
    assert "userInput.placeholder = 'Ask CHERRY AI anything...';" in HTML


def test_voice_recognition_constructor_failure_is_handled_without_crashing_ui():
    assert "recognition = new SpeechRecognitionAPI();" in HTML
    assert "Browser could not initialize speech recognition." in HTML
    assert "Check Chrome or Edge microphone permissions and available input devices." in HTML


def test_voice_no_speech_result_gives_push_to_talk_recovery_guidance():
    assert "event.error === 'no-speech'" in HTML
    assert "No speech was detected. Check your microphone and try again." in HTML


def test_hands_free_reconnect_attempts_are_bounded_and_pause_with_guidance():
    assert "let handsFreeRetryAttempts = 0;" in HTML
    assert "const maxHandsFreeRetryAttempts = 8;" in HTML
    retry = HTML[HTML.index("function scheduleHandsFreeRetry"):HTML.index("function startVoiceRecognition")]
    assert "handsFreeRetryAttempts >= maxHandsFreeRetryAttempts" in retry
    assert "handsFreeRetryAttempts += 1;" in retry
    assert "Wake listening paused after repeated connection failures." in retry
    assert "press Resume wake listening." in retry


def test_manual_resume_resets_hands_free_retry_budget_and_backoff():
    start = HTML.index("document.getElementById('setting-hands-free')?.addEventListener('change'")
    end = HTML.index("document.getElementById('voice-pause-button')?.addEventListener", start)
    handler = HTML[start:end]
    assert "handsFreeRetryAttempts = 0;" in handler
    assert "handsFreeRetryDelay = 500;" in handler
    assert "startVoiceRecognition('handsfree')" in handler


def test_successful_voice_recognition_resets_reconnect_budget():
    start = HTML.index("function startVoiceRecognition(mode)")
    body = HTML[start:HTML.index("function speechPersona()", start)]
    assert "handsFreeRetryAttempts = 0;" in body
    assert "handsFreeRetryDelay = 500;" in body
    assert "scheduleHandsFreeRetry(sessionGeneration)" in body


def test_hands_free_start_failure_uses_the_same_bounded_recovery_path():
    start = HTML.index("function startVoiceRecognition(mode)")
    body = HTML[start:HTML.index("function speechPersona()", start)]
    assert "if (mode === 'handsfree'" in body
    assert "scheduleHandsFreeRetry(sessionGeneration);" in body


def test_speech_playback_error_restores_hands_free_listening():
    speak = HTML.index("function speakCherryAI(text)")
    body = HTML[speak:speak + 3200]
    error = body[body.index("utterance.onerror"):body.index("window.speechSynthesis.speak", body.index("utterance.onerror"))]
    assert "activeSpeechUtterance = null;" in error
    assert "setting-hands-free" in error
    assert "startVoiceRecognition('handsfree')" in error
