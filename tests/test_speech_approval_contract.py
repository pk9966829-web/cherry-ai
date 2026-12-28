from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "screen ai" / "index.html").read_text(encoding="utf-8")
COMPANION = (ROOT / "screen ai" / "src" / "voice-companion.ts").read_text(encoding="utf-8")
ANDROID = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "vosi" / "companion" / "MainActivity.kt").read_text(encoding="utf-8")


def _function(source: str, signature: str, end: str) -> str:
    start = source.index(signature)
    return source[start:source.index(end, start)]


def test_default_speech_mode_asks_before_speaking():
    assert 'speechMode: "ask"' in HTML
    assert "Ask before speaking" in HTML
    assert 'if (!["ask", "text", "manual"].includes(vosiSettings.speechMode)) vosiSettings.speechMode = vosiSettings.voiceReplies === false ? "text" : "ask";' in HTML


def test_reply_function_does_not_generate_audio():
    body = _function(HTML, "async function speakCherryAI(text)", "window.speechSynthesis?.addEventListener")
    assert "requestLocalSpeech" not in body
    assert "/tts/speak" not in body
    assert "activeSpeechOffer = currentSpeechMode() === \"text\" ? null : offer;" in body
    assert "attachSpeechOffer(offer)" in body


def test_only_the_speak_action_requests_local_tts():
    body = _function(HTML, "async function playApprovedSpeech(offer, button)", "async function speakCherryAI")
    assert "requestLocalSpeech" in body
    assert "speechRequestInFlight" in body
    assert "Browser voice was not used." in body
    assert 'dismiss.textContent = "Not now";' in HTML
    assert "Would you like me to speak this response?" in HTML


def test_conversation_changes_cancel_pending_speech():
    activate = _function(HTML, "function activateChat(chatId)", "function createCherryAIChat")
    assert "stopCherryAISpeech();" in activate
    assert "activeSpeechOffer = null;" in activate


def test_voice_companion_does_not_speak_before_approval():
    send = _function(COMPANION, "async function sendToCHERRYAI", "function startListening")
    assert "offerCompanionSpeech(answer)" in send
    assert "speak(answer)" not in send
    assert "approveCompanionSpeech" in COMPANION
    assert "Not now" in (ROOT / "screen ai" / "voice-companion.html").read_text(encoding="utf-8")


def test_android_voice_turn_waits_for_speak():
    assert "offerCompanionSpeech(answer)" in ANDROID
    assert 'speakCompanionSpeech(answer, "vosi-voice-' not in ANDROID
    offer = _function(ANDROID, "private fun offerCompanionSpeech", "private fun speakBrowserRecommendation")
    assert 'getString("speech_mode", "ask")' in offer
    assert 'mode == "text"' in offer
    assert "speakCompanionSpeech" not in offer
    assert 'text = "Speak"' in ANDROID
    assert 'text = "Not now"' in ANDROID
