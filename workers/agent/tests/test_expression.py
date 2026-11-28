"""Code gates the model's labelled praise channel, never its choice of words."""

import pytest

from tutor_agent.expression import ExpressionGate, ExpressionProtocolError, expression_text


@pytest.mark.parametrize("praise", ["Exactly right.", "Great job on that answer."])
def test_unlabelled_correctness_praise_is_a_protocol_error(praise):
    with pytest.raises(ExpressionProtocolError, match="unlabelled"):
        expression_text(praise, praise_allowed=False)


def test_forbidden_praise_does_not_remove_actual_teaching_or_its_board_marker():
    teaching = "[[s1b1]] The present perfect is the tense here, exactly forty seconds of it."
    text = f"<praise>Exactly right.</praise><speech>{teaching}</speech>"
    assert expression_text(text, praise_allowed=False) == teaching
    assert expression_text(text, praise_allowed=True) == f"Exactly right. {teaching}"


def test_every_character_boundary_keeps_the_same_teaching_and_praise_gate():
    text = (
        "<speech>One idea.</speech>\n<praise>Great job on that answer.</praise>"
        "<speech>[[ask: Which fits?]] Which one fits?</speech>"
    )
    for boundary in range(len(text) + 1):
        gate = ExpressionGate(praise_allowed=False)
        out = gate.feed(text[:boundary]) + gate.feed(text[boundary:]) + gate.flush()
        assert out == "One idea. [[ask: Which fits?]] Which one fits?"
        assert gate.has_content


def test_the_stream_releases_only_complete_labelled_spans():
    gate = ExpressionGate(praise_allowed=False)
    assert gate.feed("<speech>First sentence.") == ""
    assert gate.feed("</speech><praise>Exactly") == "First sentence."
    assert gate.feed(" right.</praise><speech>Next sentence.</speech>") == " Next sentence."
    assert gate.flush() == ""


def test_a_character_at_a_time_stream_never_leaks_channel_syntax():
    text = "<speech>Teaching.</speech><praise>Exactly right.</praise><speech>Next.</speech>"
    gate = ExpressionGate(praise_allowed=False)
    assert "".join(gate.feed(char) for char in text) + gate.flush() == "Teaching. Next."


@pytest.mark.parametrize("text", [
    "<speech>Teaching without a closing tag.",
    "<speech>Wrong closer.</praise>",
    "<speech><praise>Nested praise.</praise></speech>",
    "<other>Unknown channel.</other>",
    "<speech>A labelled sentence.</speech> Unlabelled tail.",
    "<speech>A sentence.</speech > Unclosed text.</speech>",
    "<speech>A sentence.<other>Unknown nested tag.</other></speech>",
    "",
])
def test_malformed_or_missing_channels_are_recoverable_protocol_errors(text):
    with pytest.raises(ExpressionProtocolError):
        expression_text(text, praise_allowed=False)


def test_ink_markup_and_literal_comparisons_inside_speech_are_preserved():
    content = (
        "[[note: The text <praise> is a tag.]] <<flow: Order | First | Next>> "
        "((rule:circle)) Three < four, and five > four."
    )
    assert expression_text(f"<speech>{content}</speech>", praise_allowed=False) == content


def test_a_blocked_praise_channel_cannot_leak_a_board_marker():
    gate = ExpressionGate(praise_allowed=False)
    assert gate.feed("<praise>[[s1b1]] Exactly right.</praise>") == ""
    assert gate.flush() == "" and not gate.has_content


@pytest.mark.parametrize("content", [
    "[[knows: none]]",
    "[[s1b1]] [[ask]]",
    "<<flow: Order | First | Next>> ((rule:circle))",
])
def test_a_speech_span_containing_only_control_or_ink_is_not_audible(content):
    gate = ExpressionGate(praise_allowed=False)
    assert gate.feed(f"<speech>{content}</speech>") == content
    assert gate.flush() == "" and not gate.has_content


def test_a_control_only_span_can_precede_actual_speech():
    gate = ExpressionGate(praise_allowed=False)
    assert gate.feed("<speech>[[knows: none]]</speech>") == "[[knows: none]]"
    assert not gate.has_content
    assert gate.feed("<speech>Here is the next idea.</speech>") == " Here is the next idea."
    assert gate.flush() == "" and gate.has_content


def test_wording_inside_speech_is_model_owned_even_when_mislabelled():
    # This is a model error, not a promise that a structural parser can read meaning.
    assert expression_text("<speech>Exactly right.</speech>", praise_allowed=False) == (
        "Exactly right."
    )


# Real provider output from the 20 Oct 2026 lab runs: the model wrote its silent control
# markers between spans. A marker is never speech, so it is kept wherever it stands.
PLACED_KNOWS = (
    "[[knows: none]]\n\n<speech>Forty seconds feels long when you're only describing what "
    "you see.</speech>\n<speech>[[s1b1]] There are three moves before you speak.</speech>"
)
TRAILING_RECEIPT = (
    "<speech>Almost.</speech> <speech>[[ask: Why does leaving a word out cost Content "
    "marks?]]</speech> [[supported]]"
)


@pytest.mark.parametrize(("text", "expected"), [
    (PLACED_KNOWS, "[[knows: none]] Forty seconds feels long when you're only describing "
     "what you see. [[s1b1]] There are three moves before you speak."),
    (TRAILING_RECEIPT, "Almost. [[ask: Why does leaving a word out cost Content marks?]] "
     "[[supported]]"),
])
def test_silent_markers_between_spans_are_kept_even_when_praise_is_forbidden(text, expected):
    for boundary in range(len(text) + 1):
        gate = ExpressionGate(praise_allowed=False)
        out = gate.feed(text[:boundary]) + gate.feed(text[boundary:]) + gate.flush()
        assert out == expected
        assert gate.has_content


def test_a_marker_between_spans_streamed_a_character_at_a_time_waits_for_its_closer():
    gate = ExpressionGate(praise_allowed=False)
    out = "".join(gate.feed(char) for char in TRAILING_RECEIPT) + gate.flush()
    assert out.endswith("[[supported]]") and "<" not in out


def test_unlabelled_words_are_speech_when_praise_is_permitted_and_tags_never_speak():
    assert expression_text("Okay, nice to meet you.", praise_allowed=True) == (
        "Okay, nice to meet you."
    )
    text = "[[knows: none]] Okay <other>so</other> here is the idea. <speech>Next.</speech>"
    assert expression_text(text, praise_allowed=True) == (
        "[[knows: none]] Okay so here is the idea. Next."
    )
    gate = ExpressionGate(praise_allowed=True)
    out = "".join(gate.feed(char) for char in "Hello there, Rakesh.") + gate.flush()
    assert out == "Hello there, Rakesh." and gate.has_content


def test_the_lenient_last_attempt_drops_what_it_may_not_speak_and_keeps_labelled_teaching():
    text = (
        "Unlabelled start. <speech>Kept teaching.</speech> <praise>Great!</praise> "
        "<speech>An unfinished final sentence [[note: half"
    )
    gate = ExpressionGate(praise_allowed=False, lenient=True)
    out = gate.feed(text) + gate.flush()
    assert out.strip() == "Kept teaching. An unfinished final sentence"
    assert gate.has_content


def test_the_lenient_last_attempt_still_gates_praise_nested_inside_speech():
    text = "<speech>Good <praise>job, brilliant!</praise> keep going.</speech>"
    assert expression_text(text, praise_allowed=False, lenient=True).strip() == "Good"


def test_a_lenient_attempt_with_nothing_permitted_is_empty_rather_than_an_error():
    gate = ExpressionGate(praise_allowed=False, lenient=True)
    assert gate.feed("<praise>Exactly right.</praise> Unlabelled tail.") == ""
    assert gate.flush() == "" and not gate.has_content
