"""Delivery receipts belong to the captioned question before queued board work runs."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from support import ANSWER, _live, _target, blueprint, live_for, to_check
from tutor_agent.lesson.prompts import SUPPORT_TOKEN
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn
from tutor_agent.livekit_session import TutorCaptionOutput
from tutor_agent.speech_markers import SpeechMarkerTimeline


def _at_mastery():
    """The lesson live with its first check open: the first target's mastery question, the
    document's own (its chunks ask nothing), so help is the only thing that can make its
    answer assisted."""
    live, state = live_for(blueprint(targets=[
        _target("s1", "Not a race", check=False),
        _target("s2", "Thought groups", chunks=3),
    ]))
    to_check(live.engine)
    assert live.engine.pending_check == "s1q1"
    return live, state


def _missed(live):
    """The learner's answer, assessed as a miss: the selected beat sets it right (a miss
    is met once, with help, and the lesson goes on)."""
    beat = live.engine.on_learner(ANSWER)
    context = live.engine.assessment_context(beat)
    selected = accept_assessment(live.engine, beat, json.dumps({
        "verdict": "incorrect", "reason": "missing", "intent": "answer",
        "metCriteria": [], "missingCriteria": list(context["criteria"]),
    }))
    assert selected.decision.action == "correct"
    return selected


def test_caption_receipt_commits_before_a_new_learner_turn_and_never_spends_an_attempt():
    async def run():
        live, _state = _at_mastery()
        selected = _missed(live)
        live.current = selected
        queued = live.board_token(SUPPORT_TOKEN)
        record = live.engine.learning_evidence.questions[selected.question_id]
        assert record.assisted and record.attempts == 1
        live.current = live.engine.on_learner(ANSWER)
        await queued
        assert live.engine.learning_evidence.questions[selected.question_id] == record

    asyncio.run(run())


def test_repetition_request_is_context_for_a_reply_and_is_never_copied_by_code():
    live, _state = _at_mastery()
    request = "Could you repeat that more slowly?"
    beat = live.engine.on_learner(request)
    selected = accept_assessment(live.engine, beat, json.dumps({
        "verdict": "question", "reason": "question", "intent": "question",
        "metCriteria": [], "missingCriteria": [], "evidence": request,
    }))
    assert request in selected.card
    assert "never write the request itself" in selected.card
    result = finish_turn(
        live.engine, selected, "Keep words that express one idea together.", decoded=True,
    )
    assert not result.reveals and not result.rejected_tokens
    assert request not in result.speech


def test_personal_diagnostic_is_not_automatically_written_as_a_curriculum_question():
    async def run():
        live, _state, _waits = _live()
        live.engine.open_with("What feels hard about this topic?")
        live.user_turn("Finding ideas")
        personal = "Where do you lose track of your ideas?"

        async def chunks():
            yield "INTENT: answer\nTONE: warm\n<speech>We can work on choosing ideas.</speech>"
            yield f"<speech>{personal} [[followup: {personal}]]</speech>"

        out = "".join([part async for part in live.stream(chunks(), labelled=True)])
        assert "[[ask" not in out and personal in out
        assert "[[followup:" in out

    asyncio.run(run())


def _caption_output(live):
    queued = []

    async def publish_caption(**_payload):
        pass

    return TutorCaptionOutput(
        SimpleNamespace(session_id=live.session_id, publish_caption=publish_caption),
        queued.append, write_board=live.board_token, speak_notes=False,
    ), queued


def test_timeline_caption_tail_commits_a_personal_question_before_turn_end():
    async def run():
        live, _state, _waits = _live()
        live.engine.open_with("What feels hard about this topic?")
        live.user_turn("Finding ideas")
        question = "Where do you lose track of your ideas?"
        timeline = SpeechMarkerTimeline()
        clean = timeline.feed(f"{question} [[followup: {question}]]")
        output, queued = _caption_output(live)
        output.set_timeline(timeline)
        await output.capture_text(clean)
        # The marker attests the question just heard; no later word/turn-end is needed.
        assert live.engine.listening_question == question
        assert not live.state.document.log
        output.flush()
        for coroutine in queued:
            await coroutine

    asyncio.run(run())


def test_marker_only_final_chunk_is_drained_by_flush_without_advancing_audio():
    async def run():
        live, _state, _waits = _live()
        live.engine.open_with("What feels hard about this topic?")
        live.user_turn("Finding ideas")
        question = "Where do you lose track of your ideas?"
        timeline = SpeechMarkerTimeline()
        output, queued = _caption_output(live)
        output.set_timeline(timeline)
        await output.capture_text(timeline.feed(question))
        assert live.engine.listening_question != question
        assert timeline.feed(f" [[followup: {question}]]") == " "
        output.flush()
        assert live.engine.listening_question == question
        for coroutine in queued:
            await coroutine

    asyncio.run(run())


@pytest.mark.parametrize("heard", ["", "Think about"])
def test_zero_audio_and_cancelled_partial_speech_never_commit_a_trailing_hint(heard):
    async def run():
        live, _state = _at_mastery()
        live.current = _missed(live)
        question_id = live.current.question_id
        timeline = SpeechMarkerTimeline()
        timeline.feed("Think about the words that belong together. [[supported]]")
        output, queued = _caption_output(live)
        output.set_timeline(timeline)
        if heard:
            await output.capture_text(heard)
        output.flush()
        # The hint was never heard: no help is recorded and no go is counted.
        assert question_id not in live.engine.learning_evidence.questions
        assert live.engine.answer_open
        for coroutine in queued:
            await coroutine

    asyncio.run(run())


def test_a_completed_hint_receipt_reaches_evidence_at_the_final_spoken_word():
    async def run():
        live, _state = _at_mastery()
        live.current = _missed(live)
        question_id = live.current.question_id
        timeline = SpeechMarkerTimeline()
        clean = timeline.feed("Think about the words. [[supported]]")
        output, queued = _caption_output(live)
        output.set_timeline(timeline)
        await output.capture_text(clean)
        record = live.engine.learning_evidence.questions[question_id]
        assert record.assisted and record.attempts == 1
        output.flush()
        for coroutine in queued:
            await coroutine

    asyncio.run(run())


def test_cancelled_generation_without_a_receipt_never_fabricates_one_on_flush():
    async def run():
        live, _state, _waits = _live()
        live.engine.open_with("What feels hard about this topic?")
        live.user_turn("Finding ideas")
        original = live.engine.listening_question
        timeline = SpeechMarkerTimeline()
        clean = timeline.feed("Where do you lose track of your ideas?")
        output, queued = _caption_output(live)
        output.set_timeline(timeline)
        await output.capture_text(clean)
        output.flush()
        assert live.engine.listening_question == original
        for coroutine in queued:
            await coroutine

    asyncio.run(run())
