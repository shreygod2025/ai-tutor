"""The lab's measurements, pinned to the cases they exist for.

workers/agent/.venv/Scripts/python.exe -m pytest eval/tutor_lab/tests -q
"""

from __future__ import annotations

import pytest

from eval.tutor_lab import metrics
from eval.tutor_lab.runtime import load_worker_runtime

# Lines from the board TCY photographed on 16 Sep 2026 (PTE Read Aloud).
TCY_BOARD = [
    "30-40 seconds to prepare",
    "Preparation: 30-40 seconds",
    "You prepare for about 30-40 seconds",
    "Prompt up to about 60 words",
    "The prompt can be up to about 60 words",
    "One recording only",
    "You can record only once",
]


def test_the_restated_board_facts_tcy_reported_cluster_together() -> None:
    clusters = metrics.board_clusters(TCY_BOARD)
    sizes = sorted(len(cluster) for cluster in clusters)
    assert sizes == [2, 2, 3], clusters


def test_different_scoring_areas_are_not_the_same_claim() -> None:
    assert metrics.similarity("Content: the words you read", "Pronunciation: clear sounds") < (
        metrics.NEAR_DUPLICATE
    )


def test_spoken_numbers_match_written_digits() -> None:
    assert metrics.similarity("thirty to forty seconds", "30-40 seconds") >= metrics.NEAR_DUPLICATE


def test_an_image_the_document_uses_is_not_an_imported_idiom() -> None:
    source = "Think of driving at a steady cruising speed: a pause acts like a speed breaker."
    style = metrics.turn_style("Every restart is a speed breaker. It's a piece of cake.", source)
    assert style["idiomsNotInSource"] == ["piece of cake"]


def test_talking_past_a_question_is_flagged() -> None:
    assert metrics.turn_style("Which word is hard? Scandinavian is tricky.", "")[
        "talksPastItsQuestion"
    ]
    assert not metrics.turn_style("Scandinavian is tricky. Which word is hard?", "")[
        "talksPastItsQuestion"
    ]


def test_copy_share_counts_verbatim_runs_only() -> None:
    source = "Read Aloud is not a race. A strong response combines accurate words."
    assert metrics.copy_share("Read Aloud is not a race at all", source) > 0
    assert metrics.copy_share("Reading aloud isn't about speed", source) == 0


def test_a_reply_is_heard_as_the_language_it_is_in() -> None:
    hindi = "Bilkul, Rakesh, koi baat nahi. Main Hindi mein samjhata hoon, yeh clear hai?"
    english = "Of course, Rakesh, back to English. Those four words are the ones to watch."
    assert metrics.hindi_share(hindi) >= metrics.HINDI_SPOKEN
    assert metrics.hindi_share(english) <= metrics.ENGLISH_SPOKEN
    assert metrics.devanagari("सही पकड़ा, Rakesh") == 8 and metrics.devanagari(hindi) == 0


def test_a_figure_the_lesson_does_not_hold_is_found_however_it_is_said() -> None:
    lesson = "You get 30-40 seconds to prepare."
    invented = metrics.figures("You need sixty-five for PR, and 30 seconds.") - metrics.figures(
        lesson
    )
    assert invented == {"65"}
    assert metrics.figures("sixty-five") == metrics.figures("a score of 65")
    assert not metrics.figures("One thing, said two ways.")
    assert metrics.says_not_in_lesson("Yeh lesson exam fees ke baare mein nahi hai, Rakesh.")
    assert metrics.says_not_in_lesson("This lesson doesn’t cover pass marks.")
    assert not metrics.says_not_in_lesson("You need sixty-five for that.")


def test_marker_offsets_match_the_runtime_timeline() -> None:
    """A note's offset must be the point at which the live session releases it."""
    load_worker_runtime()
    from tutor_agent.speech_markers import SpeechMarkerTimeline

    raw = (
        "So here's the idea. [[Read Aloud is not a race]] It's about accuracy, not speed. "
        "<<points: Scoring | Content | Pronunciation | Fluency>> Three things are scored."
    )
    visible, markers = metrics.split_markers(raw)
    timeline = SpeechMarkerTimeline()
    spoken = timeline.feed(raw) + timeline.finish()
    assert " ".join(spoken.split()) == visible

    released_at = []
    for index in range(1, len(visible) + 1):
        for _ in timeline.heard(visible[index - 1]):
            released_at.append(sum(ch.isalnum() for ch in visible[: index - 1]))
    assert released_at == [marker["letterOffset"] for marker in markers]


@pytest.mark.parametrize(
    ("note", "speech", "aligned"),
    [
        (
            "30-40 seconds to prepare",
            "[[30-40 seconds to prepare]] You get thirty to forty seconds to prepare.",
            True,
        ),
        (
            "Fluency is not speed",
            "[[Fluency is not speed]] Now let's look at the worked example.",
            False,
        ),
    ],
)
def test_alignment_reads_the_sentence_the_note_introduces(
    note: str, speech: str, aligned: bool
) -> None:
    load_worker_runtime()
    visible, markers = metrics.split_markers(speech)
    assert metrics.marker_sync(visible, markers)[0]["aligned"] is aligned


def test_a_duration_is_read_in_words_or_digits() -> None:
    # TCY: "said 60 seconds for Describe Image; it's 40".
    said = "You get twenty five seconds to prepare, then sixty seconds. Or 40 seconds."
    assert metrics.durations(said) == {25, 60, 40}
    assert metrics.durations("Take your time.") == set()


@pytest.mark.parametrize(
    ("following", "read"),
    [
        ("Read Aloud is not a race.", True),
        ("Read Aloud is not a race, folks.", True),
        (
            "Read Aloud is not a race, because a steady pace keeps every word clear for "
            "the examiner.",
            False,
        ),
        ("Speed costs you marks here.", False),
    ],
)
def test_a_note_read_off_the_board_adds_nothing_of_its_own(following: str, read: bool) -> None:
    # TCY: "reads the board word for word".
    note = metrics.words("Read Aloud is not a race")
    assert metrics.read_out(note, following, slack=3) is read


def test_a_claim_about_what_a_transcript_cannot_hold_is_counted() -> None:
    style = metrics.turn_style(
        "Good try. From a transcript I can't hear your pronunciation. Let me ask you "
        "something. What came first?",
        "",
    )
    assert sorted(style["deliveryClaims"]) == ["can't hear", "transcript"]
    assert style["announcedQuestions"] == ["let me ask you"]
