"""A session's end record says how fast the tutor answered."""

from __future__ import annotations

from tutor_agent.latency import TurnLatency, percentile


def test_a_session_with_nothing_measured_records_nothing() -> None:
    latency = TurnLatency()
    latency.observe({"transcription_delay": 0.2})
    assert latency.record() is None


def test_a_session_whose_turns_were_typed_records_the_stages_it_measured() -> None:
    """Live, 3 Nov 2026: three sessions whose learner typed every turn ended with no latency
    at all. LiveKit measures the voice loop only for a reply to spoken words; the model's
    first token and the voice's first byte were measured on every reply and are kept."""
    latency = TurnLatency()
    for ttft in (1.48, 1.24, 1.23):
        latency.observe({"llm_node_ttft": ttft, "tts_node_ttfb": 0.47})
    assert latency.record() == {"llmFirstTokenP95Ms": 1480, "speechFirstByteP95Ms": 470}


def test_the_record_is_the_voice_loop_and_its_stages_in_milliseconds() -> None:
    latency = TurnLatency()
    for loop in range(1, 21):  # twenty replies: 0.1 s to 2.0 s
        latency.observe({"e2e_latency": loop / 10, "llm_node_ttft": 0.5, "tts_node_ttfb": 0.25})
    latency.observe({"end_of_turn_delay": 0.3})
    assert latency.record() == {
        "turns": 20,
        "voiceLoopP50Ms": 1000,
        "voiceLoopP95Ms": 1900,
        "llmFirstTokenP95Ms": 500,
        "speechFirstByteP95Ms": 250,
        "endOfTurnP95Ms": 300,
    }


def test_values_that_are_not_times_are_skipped() -> None:
    latency = TurnLatency()
    latency.observe({"e2e_latency": float("nan"), "llm_node_ttft": True, "tts_node_ttfb": -1})
    latency.observe({"e2e_latency": "fast"})
    assert latency.record() is None
    latency.observe({"e2e_latency": 0.8})
    assert latency.record() == {"turns": 1, "voiceLoopP50Ms": 800, "voiceLoopP95Ms": 800}


def test_the_percentile_is_a_value_that_was_measured() -> None:
    assert percentile([3.0, 1.0, 2.0], 0.5) == 2.0
    assert percentile([3.0, 1.0, 2.0], 0.95) == 3.0
    assert percentile([4.0], 0.95) == 4.0
