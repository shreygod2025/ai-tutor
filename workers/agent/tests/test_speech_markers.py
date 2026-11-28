import asyncio
from types import SimpleNamespace

import pytest

from tutor_agent.livekit_session import SessionTaskOwner, TutorCaptionOutput
from tutor_agent.speech_markers import SpeechMarkerTimeline, aligned_word_spacing


def test_word_batch_spacing_preserves_word_timestamps():
    from livekit.agents.types import TimedString

    word = TimedString("Next", start_time=2.1, end_time=2.4)
    spaced = aligned_word_spacing("sentence.", word)
    assert str(spaced) == " Next"
    assert spaced.start_time == word.start_time and spaced.end_time == word.end_time
    assert aligned_word_spacing("sentence. ", word) is word
    punctuation = TimedString("'s", start_time=2.1, end_time=2.4)
    assert aligned_word_spacing("John", punctuation) is punctuation


def test_silent_notes_do_not_consume_spoken_positions_across_token_boundaries():
    timeline = SpeechMarkerTimeline()
    raw = "[[Ocean floats]]Floats drift. <<flow: Cycle | Sink | Rise>>Then they rise."
    clean = "".join(timeline.feed(char) for char in raw) + timeline.finish()
    assert clean == "Floats drift. Then they rise."
    assert [marker.text for marker in timeline.heard("Floats ")] == ["Ocean floats"]
    assert timeline.heard("drift. ") == []
    assert [marker.text for marker in timeline.heard("Then ")] == ["flow: Cycle | Sink | Rise"]
    assert timeline.heard("they rise.") == []


def test_cancelled_synthesis_cannot_draw_in_the_next_utterance():
    async def exercise():
        published, drawings, work = [], [], []

        async def caption(**payload):
            published.append(payload)

        async def draw(text):
            drawings.append(text)

        output = TutorCaptionOutput(SimpleNamespace(publish_caption=caption), work.append,
                                    write_board=draw, speak_notes=False)
        old = SpeechMarkerTimeline()
        old.feed("Hello. [[Unspoken old note]]More text never played.")
        output.set_timeline(old)
        await output.capture_text("Hello.")
        output.flush()
        new = SpeechMarkerTimeline()
        new.feed("[[New note]]Welcome back.")
        output.set_timeline(new)
        await output.capture_text("Welcome back.")
        output.flush()
        for coroutine in work:
            await coroutine
        assert drawings == ["New note"]
        assert all("[[" not in p["text"] for p in published)

    asyncio.run(exercise())


def test_caption_delivery_does_not_wait_for_a_blocked_lesson_task():
    async def exercise():
        lesson, captions = SessionTaskOwner(), SessionTaskOwner()
        gate, published = asyncio.Event(), []
        lesson.enqueue(gate.wait())

        async def publish(**payload):
            published.append(payload)

        output = TutorCaptionOutput(SimpleNamespace(publish_caption=publish), lesson.enqueue,
                                    caption_schedule=captions.enqueue)
        await output.capture_text("Already audible.")
        output.flush()
        await captions.close()
        assert [p["final"] for p in published] == [False, True]
        assert not gate.is_set()
        gate.set()
        await lesson.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("token", ["supported", "answered", "followup: Which article fits?"])
def test_trailing_delivery_receipts_need_all_prior_words_and_no_following_word(token):
    timeline = SpeechMarkerTimeline()
    timeline.feed(f"Which article fits? [[{token}]]")
    assert timeline.heard("Which article ") == []
    assert [marker.text for marker in timeline.heard("fits?")] == [token]
    assert timeline.heard("") == []


@pytest.mark.parametrize("text", [
    "[[supported]] Not yet heard.",
    "[[answered]] Not yet heard.",
    "[[followup: Which article?]] Which article?",
    "[[followup: Which article?]]",
    "Which article? [[followup]]",
])
def test_a_misplaced_or_unspoken_receipt_is_not_turned_into_before_word_ink(text):
    timeline = SpeechMarkerTimeline()
    spoken = timeline.feed(text) + timeline.finish()
    assert timeline.heard(spoken) == []


def test_ordinary_trailing_ink_still_requires_a_following_audible_word():
    timeline = SpeechMarkerTimeline()
    timeline.feed("A rule. [[s1b1]]")
    assert timeline.heard("A rule.") == []
    assert timeline.heard("") == []
    assert [marker.text for marker in timeline.heard("Next")] == ["s1b1"]


def test_a_followup_receipt_keeps_the_models_own_words_for_the_question_it_just_asked():
    # 20 Oct 2026 lab: the model paraphrased its question in the marker. The receipt still
    # pairs the learner's next words with that question, as the lab seam does.
    timeline = SpeechMarkerTimeline()
    spoken = timeline.feed(
        "When you're reading through in your mind like that, where does it usually go "
        "wrong for you? [[followup: When you prepare in your mind, where does it usually "
        "go wrong for you?]]"
    ) + timeline.finish()
    assert [marker.text for marker in timeline.heard(spoken)] == [
        "followup: When you prepare in your mind, where does it usually go wrong for you?"
    ]


def test_a_marker_belongs_to_the_sentence_after_it_as_the_voice_placed_it():
    from tutor_agent.speech_markers import Sentence, letters

    timeline = SpeechMarkerTimeline()
    timeline.feed("[[a]]Heat lifts water. Then it [[b]]cools.")
    timeline.finish()
    first = Sentence(0, 0, letters("Heat lifts water."), 0.0, 1.5)
    second = Sentence(1, first.letters, letters("Then it cools."), 1.75, estimate_s=1.2)
    for sentence in (first, second, first):
        timeline.place(SimpleNamespace(tutor_sentence=sentence))
    timeline.place(SimpleNamespace())  # a record with no sentence is ignored
    ((_a, a_offset),) = timeline.reached("Heat ")
    assert timeline.sentence_of(a_offset) is first
    assert first.at(a_offset) == (0.0, 1.5)
    timeline.reached("lifts water. Then it ")
    ((_b, b_offset),) = timeline.reached("cools.")
    # Inside its sentence: placed by its share of the sentence's letters, at the estimate
    # until the voice has measured the sentence, then at the measurement.
    assert timeline.sentence_of(b_offset) is second
    onset, span = second.at(b_offset)
    share = (b_offset - second.letters_from) / second.letters
    assert onset == pytest.approx(1.75 + share * 1.2) and span == pytest.approx((1 - share) * 1.2)
    second.end_s = 2.75
    assert second.measured and second.at(b_offset)[1] == pytest.approx((1 - share) * 1.0)
    # Unmeasured and unestimated: its start stands for the place, the span is unknown.
    assert Sentence(2, 0, 4, 3.0).at(2) == (3.0, None)
    assert timeline.sentence_of(first.letters + second.letters) is None

