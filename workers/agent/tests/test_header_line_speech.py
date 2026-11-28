"""Words the model writes after a header's value on the same line are speech, never lost.

Seen in the lab (18 Oct 2026): a task feedback turn written as "TONE: celebrate Clean
sweep, Rakesh. ... [[s2k1k]] Key: D." reached the learner as nothing at all, because the
whole first line was read as the header. A header's value is one word (two for an intent
that names a part); the rest of its line is spoken.
"""

from tutor_agent.lesson.prompts import parse_intent, parse_intent_target
from tutor_agent.lesson.response import strip_response_headers
from tutor_agent.lesson.tone import (
    could_be_header,
    drop_header,
    header_value,
    parse_tone,
    split_headers,
)


def test_speech_on_the_tone_line_is_spoken_and_the_tone_still_read() -> None:
    found, speech = split_headers(
        "TONE: celebrate Clean sweep, Rakesh. Correct. [[s2k1k]] Key: D."
    )
    assert found == {"TONE:": "celebrate"}
    assert speech == "Clean sweep, Rakesh. Correct. [[s2k1k]] Key: D."
    assert parse_tone("TONE: cheerful Good, straight into Practice Task 1. [[ask]] Ready?") == (
        "cheerful", "Good, straight into Practice Task 1. [[ask]] Ready?"
    )


def test_an_intent_keeps_its_target_and_speaks_the_rest_of_its_line() -> None:
    text = "INTENT: goto s9 Sure, let's go to the practice.\nTONE: calm\nHere we go."
    found, speech = split_headers(text)
    assert found == {"INTENT:": "goto s9", "TONE:": "calm"}
    assert speech == "Sure, let's go to the practice.\nHere we go."
    assert parse_intent(text)[0] == "goto"
    assert parse_intent_target(text) == "s9"
    assert parse_intent(text)[1] == "Sure, let's go to the practice.\nTONE: calm\nHere we go."
    assert header_value("INTENT:", "INTENT: dont know. I'm not sure.") == (
        "dont know", "I'm not sure."
    )
    assert parse_intent("INTENT: dont know. I'm not sure.") == ("dont_know", "I'm not sure.")
    assert header_value("INTENT:", "INTENT: answer Nice one.") == ("answer", "Nice one.")


def test_headers_on_their_own_lines_read_as_before() -> None:
    found, speech = split_headers("TONE: warm\nINTENT: stop\nVERDICT: question\nOf course.")
    assert found == {"TONE:": "warm", "INTENT:": "stop", "VERDICT:": "question"}
    assert speech == "Of course."
    # Only the opening block's values are read: a repeat after a sentence is dropped,
    # never spoken, and its value changes nothing.
    assert split_headers("INTENT: answer\nNice. INTENT: stop Nice again.") == (
        {"INTENT:": "answer"}, "Nice. Nice again."
    )


def test_the_lab_strips_the_models_headers_but_keeps_its_words() -> None:
    assert strip_response_headers("INTENT: answer\nVERDICT: correct Well read.\nNext part.") == (
        "Well read.\nNext part."
    )
    assert drop_header("VERDICT: correct\nTONE: calm\nGo on.", "VERDICT:") == "TONE: calm\nGo on."
    assert drop_header("Just speech, no headers.", "INTENT:") == "Just speech, no headers."


def test_markers_before_the_headers_are_kept_and_the_headers_still_read() -> None:
    # Live, 18 Oct 2026: "[[knows: none]]" came first and "TONE: cheerful" was spoken.
    found, speech = split_headers("[[knows: none]]\nTONE: cheerful Right, both it is.")
    assert found == {"TONE:": "cheerful"}
    assert speech == "[[knows: none]] Right, both it is."
    assert parse_tone("[[knows: none]] TONE: cheerful Right, both it is.") == (
        "cheerful", "[[knows: none]] Right, both it is."
    )
    text = "[[knows: none]]\nINTENT: answer\nTONE: warm\nNo worries."
    assert parse_intent(text) == ("answer", "[[knows: none]]\nTONE: warm\nNo worries.")
    assert parse_intent_target("[[knows: s2]] INTENT: goto s9 Sure.") == "s9"
    assert drop_header(text, "TONE:") == "[[knows: none]]\nINTENT: answer\nNo worries."
    assert could_be_header("[[knows: none]] TON", "TONE:")
    assert not could_be_header("[[s1b2]] The image", "TONE:")
