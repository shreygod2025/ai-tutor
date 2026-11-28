"""A pen mark stands where its words are said: ``[[highlight: words]]`` speaks ``words``.

Live, 3 Nov 2026 (run15): "And [[highlight: one recording, two scores]] is the reason the
flow you told me about matters" reached the voice as "And is the reason the flow...": the
scanner dropped every ``[[...]]`` from speech, the pen's words with it. The grammar is now
the parser's: a pen mark (``ink_markers.PEN_MARKS``) releases its words to the voice and
is made as the first of them is heard; every other marker stays silent. No regex reads
the tutor's speech for it.
"""

from __future__ import annotations

import re

from support import blueprint, speak
from tutor_agent.continuous_board import MARK_TOOLS
from tutor_agent.ink_markers import INK_WRITE, PEN_MARKS, MarkerScanner, pen_words, voiced
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import TUTOR_SYSTEM
from tutor_agent.speech_markers import SpeechMarkerTimeline, letters

LINE = "And [[highlight: one recording, two scores]] is the reason it matters."


def test_a_pen_mark_speaks_its_words_and_a_note_stays_silent() -> None:
    assert MARK_TOOLS == PEN_MARKS == ("highlight", "circle", "underline")
    scanner = MarkerScanner(speak_notes=False)
    visible, markers = scanner.feed(LINE + " [[note: two scores]] [[t2b1]] Next.")
    visible += scanner.flush()
    assert " ".join(visible.split()) == (
        "And one recording, two scores is the reason it matters. Next."
    )
    assert [m.text for m in markers if m.mode == INK_WRITE] == [
        "highlight: one recording, two scores", "note: two scores", "t2b1",
    ]
    assert pen_words("circle: never skip") == "never skip"
    assert pen_words("note: a note") is None and pen_words("highlight:") is None
    said = voiced("Say [[circle: never skip]] a word. [[ask]] Why?")
    assert " ".join(said.split()) == "Say never skip a word. Why?"


def test_streamed_a_character_at_a_time_the_mark_sits_before_its_first_word() -> None:
    timeline = SpeechMarkerTimeline()
    said = "".join(timeline.feed(char) for char in LINE)
    assert said == "And one recording, two scores is the reason it matters."
    assert timeline.reached("And") == []  # nothing of the marked words is heard yet
    [(marker, offset)] = timeline.reached(" o")
    assert marker.text == "highlight: one recording, two scores" and offset == letters("And")


def test_the_lab_speech_and_the_record_keep_the_marked_words() -> None:
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    turn = speak(engine, beat, "Steady wins. [[highlight: Three things]] are what counts here.")
    assert "Three things are what counts here." in turn.speech
    assert "highlight" not in turn.speech


def test_the_prompt_says_the_marked_words_are_spoken_once() -> None:
    # A ring inside a chart is silent: only the pen's marks on words say their words.
    assert (
        "The words inside a highlight, circle or underline mark are spoken where it stands"
        in TUTOR_SYSTEM
    )
    assert "never again beside it" in TUTOR_SYSTEM
    assert "The ring mark is silent: its name is never said." in TUTOR_SYSTEM


# -- a mark between two sentences says nothing (live, 5 Nov 2026, session c97eccc0) -------------

#: Turn 13 as the model wrote it: each board line pointed at before the sentence about it.
HINT_TURN = (
    "A memorised answer doesn't cost you a few fluency marks.  "
    "[[highlight: Irrelevant, too limited, memorised → Content 0]] It sends Content to zero.  "
    "[[highlight: Pronunciation not scored]] And once Content is zero, Pronunciation isn't "
    "scored either.  [[highlight: Oral fluency not scored]] Neither is Oral fluency."
)
HINT_HEARD = (
    "A memorised answer doesn't cost you a few fluency marks. It sends Content to zero. And "
    "once Content is zero, Pronunciation isn't scored either. Neither is Oral fluency."
)
#: Turn 9: a flow's title pointed at between two sentences.
CLARIFY_TURN = (
    "So the Content score comes first in the sense that it decides whether there's anything "
    "to score after it.  [[highlight: If Content is 0]]  Your friend is asking what the task "
    "is, how long you get, and what happens with a memorised answer."
)
#: 4 Nov (session 267898af): the mark put before its sentence with no space at all.
GLUED_TURN = (
    "That is the sound side. [[highlight: swallowed syllables]]A swallowed syllable still "
    "counts as a Pronunciation problem."
)


def _streamed(text: str) -> str:
    timeline = SpeechMarkerTimeline()
    return "".join(timeline.feed(char) for char in text) + timeline.finish()


def test_a_board_line_pointed_at_between_sentences_is_marked_and_not_said() -> None:
    for turn, heard in (
        (HINT_TURN, HINT_HEARD),
        (CLARIFY_TURN, "So the Content score comes first in the sense that it decides whether "
                       "there's anything to score after it. Your friend is asking what the task "
                       "is, how long you get, and what happens with a memorised answer."),
        (GLUED_TURN, "That is the sound side. A swallowed syllable still counts as a "
                     "Pronunciation problem."),
    ):
        assert " ".join(voiced(turn).split()) == heard
        assert " ".join(_streamed(turn).split()) == heard
        scanner = MarkerScanner(speak_notes=False)
        visible, markers = scanner.feed(turn)
        assert " ".join((visible + scanner.flush()).split()) == heard
        # The mark is still made: it is drawn as the next sentence begins.
        assert [m.text for m in markers if m.mode == INK_WRITE] == [
            found.group(1).strip() for found in re.finditer(r"\[\[([^\]]*)\]\]", turn)
        ]
    assert "→" not in voiced(HINT_TURN)


def test_a_silent_mark_is_made_as_the_next_sentence_is_heard() -> None:
    timeline = SpeechMarkerTimeline()
    said = "".join(timeline.feed(char) for char in CLARIFY_TURN)
    before = "So the Content score comes first in the sense that it decides whether there's " \
        "anything to score after it."
    assert " ".join(said.split()).startswith(before + " Your friend")
    assert timeline.reached(before) == []
    [(marker, offset)] = timeline.reached(" Y")
    assert marker.text == "highlight: If Content is 0" and offset == letters(before)


def test_a_mark_inside_a_sentence_or_a_sentence_itself_is_still_said() -> None:
    for turn, heard in (
        ("Option B [[highlight: picks the main feature]] and then shows how the parts relate.",
         "Option B picks the main feature and then shows how the parts relate."),
        ("Read it. [[highlight: The process begins]] with raw materials.",
         "Read it. The process begins with raw materials."),
        ("Look at the rule. [[highlight: Content can be scored zero.]] That is the risk.",
         "Look at the rule. Content can be scored zero. That is the risk."),
        ("The plan you carry in is [[highlight: the route]]",
         "The plan you carry in is the route"),
        ("The colour is a detail, and [[highlight: Hotels are the most popular choice]] shows "
         "the pattern.",
         "The colour is a detail, and Hotels are the most popular choice shows the pattern."),
        ("That is the rule. [[highlight: Content 0]]", "That is the rule."),
        ("It drops on [[highlight: swallowed syllables]]and on long pauses.",
         "It drops on swallowed syllables and on long pauses."),
    ):
        assert " ".join(voiced(turn).split()) == heard
        assert " ".join(_streamed(turn).split()) == heard


# -- a mark set aside from its sentence (live, 5 Nov 2026, session e4a587d2, ledger 4.1) ------

#: Turn 4.1 as the model wrote it (the session's journal): two marks quote the example's
#: line beside the sentence's own words, the first closed by a bracket that opens nothing.
#: The voice said "Once example selects Hotels were the most popular choice in every
#: country) and then shows except Northern Ireland, where caravans were highest one place
#: where the pattern breaks", and the ")" reached the captions.
QUOTED_TURN = (
    "There's an example up on the board of what that looks like.  Once example selects "
    "[[highlight: Hotels were the most popular choice in every country]]) and then shows "
    "[[highlight: except Northern Ireland, where caravans were highest]] one place where the "
    "pattern breaks, and that is how the parts are shown to relate.  [[t1c3b1]] So your "
    "description needs to be clear and original, and it runs for thirty to forty seconds."
)
QUOTED_HEARD = (
    "There's an example up on the board of what that looks like. Once example selects and "
    "then shows one place where the pattern breaks, and that is how the parts are shown to "
    "relate. So your description needs to be clear and original, and it runs for thirty to "
    "forty seconds."
)


def _in_words(text: str) -> str:
    """``text`` fed to the scanner a word or a space at a time, as the model streams it."""
    scanner = MarkerScanner(speak_notes=False)
    said = "".join(scanner.feed(piece)[0] for piece in re.findall(r"\S+|\s+", text))
    return said + scanner.flush()


def test_a_mark_quoting_its_line_beside_the_sentence_is_set_aside_with_its_bracket() -> None:
    for said in (voiced(QUOTED_TURN), _streamed(QUOTED_TURN), _in_words(QUOTED_TURN)):
        assert " ".join(said.split()) == QUOTED_HEARD
        assert ")" not in said and "Hotels" not in said and "Northern" not in said
    # The marks are still made, as the words after them are heard.
    timeline = SpeechMarkerTimeline()
    "".join(timeline.feed(char) for char in QUOTED_TURN)
    timeline.finish()
    made = [marker.text for marker, _offset in timeline.reached(QUOTED_HEARD)]
    assert made == [
        "highlight: Hotels were the most popular choice in every country",
        "highlight: except Northern Ireland, where caravans were highest",
        "t1c3b1",
    ]
    # The captions read the same words: no stray bracket where the mark stood.
    assert "selects and then shows one place" in _streamed(QUOTED_TURN)


def test_a_mark_in_brackets_of_its_own_is_an_aside_and_a_sentence_s_own_brackets_stay() -> None:
    for turn, heard in (
        # Brackets of its own: the mark is a quote set beside the sentence.
        ("One example selects ([[highlight: Hotels were the most popular]]) and then shows "
         "the break.", "One example selects and then shows the break."),
        # A closing bracket the sentence never opened is the mark's.
        ("It names [[circle: Content 0]]] first.", "It names first."),
        # The text ends on the bracket opened before the mark: it is the mark's too.
        ("It picks ([[highlight: the main pattern]]", "It picks"),
        # A bracket the sentence opened with words of its own is the sentence's: the mark
        # inside it is said, brackets and all.
        ("The main pattern (that is, [[highlight: Hotels were the most popular]]) comes "
         "first.", "The main pattern (that is, Hotels were the most popular) comes first."),
        # An aside is the sentence's: the next sentence's mark is said again.
        ("Then [[highlight: the top bar]]) and [[highlight: the break]] go. Next "
         "[[highlight: the exception]] matters.", "Then and go. Next the exception matters."),
    ):
        assert " ".join(voiced(turn).split()) == heard, turn
        assert " ".join(_streamed(turn).split()) == heard, turn
        assert " ".join(_in_words(turn).split()) == heard, turn


def test_the_prompt_marks_a_quoted_line_before_the_sentence_about_it() -> None:
    assert (
        "a mark inside a sentence holds only words that sentence says as its own"
        in TUTOR_SYSTEM
    )
    assert "never set inside the sentence beside your own words, in brackets or as a quote" \
        in TUTOR_SYSTEM
    assert "as you reach them" not in TUTOR_SYSTEM


# -- a run of marks between two sentences (live, 5 Nov 2026, session e09b1075, 13.1) -------

#: Turn 13.1 as the model wrote it: two marks back to back, nothing said between them, before
#: the sentence about them. The voice and the captions said "...the things to watch. group
#: the words into meaningful phrases stress the key information You named...".
RUN_TURN = (
    "What it does say is that hesitations, repetitions and false starts spoil the natural "
    "sound, so those are the things to watch.  [[highlight: group the words into meaningful "
    "phrases]] [[highlight: stress the key information]] You named the grouping and the "
    "stress yourself, and those are exactly the two habits that make a response sound "
    "natural."
)
RUN_HEARD = (
    "What it does say is that hesitations, repetitions and false starts spoil the natural "
    "sound, so those are the things to watch. You named the grouping and the stress yourself, "
    "and those are exactly the two habits that make a response sound natural."
)


def test_a_run_of_marks_between_two_sentences_says_none_of_its_words() -> None:
    for said in (voiced(RUN_TURN), _streamed(RUN_TURN), _in_words(RUN_TURN)):
        assert " ".join(said.split()) == RUN_HEARD
    # Both marks are still made, as the sentence after them begins.
    timeline = SpeechMarkerTimeline()
    "".join(timeline.feed(char) for char in RUN_TURN)
    timeline.finish()
    before = RUN_HEARD[: RUN_HEARD.index(" You named")]
    assert timeline.reached(before) == []
    assert [marker.text for marker, _offset in timeline.reached(" Y")] == [
        "highlight: group the words into meaningful phrases",
        "highlight: stress the key information",
    ]


def test_a_run_of_marks_the_sentence_goes_on_from_is_said() -> None:
    """The run's place decides: inside a sentence, or carried on by the words after it, every
    mark of it is said; a run at the text's end after a full stop says nothing."""
    for turn, heard in (
        ("Option B [[highlight: picks the main]] [[highlight: feature]] and then relates them.",
         "Option B picks the main feature and then relates them."),
        ("Read it. [[highlight: The process]] [[highlight: begins]] with raw materials.",
         "Read it. The process begins with raw materials."),
        ("That is the rule. [[highlight: Content 0]] [[highlight: no other score]]",
         "That is the rule."),
        ("Look again. [[highlight: Hotels]][[highlight: all four regions]] is the pattern.",
         "Look again. Hotels all four regions is the pattern."),
    ):
        assert " ".join(voiced(turn).split()) == heard, turn
        assert " ".join(_streamed(turn).split()) == heard, turn
        assert " ".join(_in_words(turn).split()) == heard, turn
