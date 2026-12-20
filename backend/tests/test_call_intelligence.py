from call_intelligence import analyze_transcript, MAX_TRANSCRIPT_CHARS

def test_extracts_name_purpose_urgency_and_callback_from_caller_only():
    result = analyze_transcript(
        "CHERRY AI: Tell me if this is urgent and whether you need a callback.\n"
        "Caller: My name is Asha. I'm calling about a delivery delay. This is urgent.\n"
        "Caller: Please call me back at 4 PM."
    )
    assert result.caller_name == "Asha"
    assert result.purpose == "a delivery delay"
    assert result.urgency == "urgent"
    assert result.callback_requested is True
    assert result.callback_time == "4 PM"
    assert "Asha" in result.summary
    assert "delivery delay" in result.summary

def test_receptionist_prompt_does_not_trigger_urgency_or_callback():
    result = analyze_transcript(
        "CHERRY AI: Is this urgent? Would you like a callback?\n"
        "Caller: I am calling about an ordinary appointment."
    )
    assert result.urgency == "normal"
    assert result.callback_requested is False

def test_negated_urgency_is_not_marked_urgent():
    result = analyze_transcript("Caller: It is not urgent; I am calling about a routine update.")
    assert result.urgency == "normal"

def test_empty_transcript_is_manual_review():
    result = analyze_transcript("")
    assert result.urgency == "unknown"
    assert not result.caller_utterances
    assert result.summary.startswith("No caller transcript captured")

def test_transcript_is_bounded_and_fields_are_bounded():
    result = analyze_transcript("Caller: " + ("hello " * (MAX_TRANSCRIPT_CHARS + 100)))
    assert len(result.transcript) == MAX_TRANSCRIPT_CHARS
    assert len(result.summary) <= 1200

def test_supports_name_contraction_and_expanded_call_purpose():
    result = analyze_transcript(
        "Caller: My name's Ravi. I'm calling to ask about the appointment."
    )
    assert result.caller_name == "Ravi"
    assert result.purpose == "the appointment"


def test_callback_time_is_only_extracted_when_explicitly_stated():
    explicit = analyze_transcript("Caller: Please call me back tomorrow.")
    vague = analyze_transcript("Caller: Please call me back when possible.")
    assert explicit.callback_requested is True
    assert explicit.callback_time == "tomorrow"
    assert vague.callback_requested is True
    assert vague.callback_time == ""
