"""The production model adapter assesses privately before streaming selected feedback."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from support import Context, Item, assessment, speak, waiting
from tutor_agent.livekit_session import _assessed_lesson_response, _replace_lesson_card


def test_private_assessment_then_expression_use_two_generations_and_frozen_verdict():
    async def run():
        live, state, context = waiting()
        original = [list(item.content) for item in context.items]
        calls = []
        selected = []
        reservations = []
        closed = []
        proposed = assessment(live)

        async def generate(ctx, tools):
            number = len(calls)
            calls.append((ctx, tools))
            reservations.append(number)
            try:
                if number == 0:
                    yield proposed[:len(proposed) // 2]
                    yield proposed[len(proposed) // 2:]
                else:
                    # Even adversarial rendering headers have no academic authority.
                    yield "INTENT: dont_know\nVERDICT: incorrect\nTONE: calm\n"
                    yield "<praise>Exactly.</praise>"
                    yield "<speech>Keep the thought group together.</speech>"
                    yield "<speech>What do you think?</speech>"
            finally:
                closed.append(number)

        response = _assessed_lesson_response(
            live, context, ["existing-tool"], generate=generate,
            halted=lambda: state.paused, selected=selected.append,
        )
        out = "".join([chunk async for chunk in response])
        assert len(calls) == len(reservations) == 2 and closed == [0, 1]
        assert calls[0][1] == [] and calls[1][1] == ["existing-tool"]
        private_system = [item.content for item in calls[0][0].items if item.role == "system"]
        assert len(private_system) == 1 and "ASSESS THE CURRENT RESPONSE" in private_system[0][0]
        assert "Voice rendering instructions" not in private_system[0][0]
        assert calls[1][0].items[-1].content == [live.current.card]
        assert [item.content for item in context.items] == original
        assert len(selected) == 1 and selected[0].assessment.verdict == "correct"
        assert live._verdict == "correct" and live._intent == "answer"
        assert "Exactly" in out
        private_headers = ("metCriteria", "demonstrated", "VERDICT", "INTENT")
        assert not any(secret in out for secret in private_headers)
        assert proposed not in " ".join(text for item in context.items for text in item.content)

    asyncio.run(run())


def test_a_correction_receives_the_private_missing_dimension_without_disclosing_its_key():
    from support import describe, present_speech, to_tasks
    from support import taught_task_plan as plan
    from tutor_agent.lesson.engine import LessonEngine

    secret = "The private model ends with bottles inspected and packed for transport"
    known = "Names the raw materials"
    missing = f"Closes with the result: {secret}"

    async def run():
        live, state, _context = waiting()
        task = describe()
        # A key the document never shows: the miss is met once, its answer withheld.
        task.update(key=secret, focus=[known], checklist=[missing], reveal="never")
        live.engine = LessonEngine(plan([task]))
        live.blueprint = live.engine.blueprint
        present = to_tasks(live.engine)
        speak(live.engine, present, present_speech(present))
        live.engine.prepare_window_ended(reason="speech")
        said = "The diagram starts with sand and other raw materials."
        live.current = live.engine.on_performance(said)
        context = Context([
            Item("user", [said]), Item("system", [live.current.card]),
        ])
        calls = []

        async def generate(ctx, _tools):
            calls.append(ctx)
            if len(calls) == 1:
                yield json.dumps({
                    "verdict": "partial", "reason": "missing", "intent": "answer",
                    "metCriteria": [known], "missingCriteria": [missing],
                    "misconception": "", "evidence": said,
                    "good": "", "fix": "Close with what the process produces",
                })
            else:
                private = ctx.items[-1].content[0]
                assert missing in private and '"missingCriteria"' in private
                assert "answer is not shown" in private
                # Adversarial expression still passes through the existing disclosure guard.
                yield f"TONE: encourage\n<speech>[[note: {secret}]] {secret}.</speech>"
                yield "<speech>What does the process produce at the end? [[supported]]</speech>"

        out = "".join([chunk async for chunk in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: False,
            selected=lambda _beat: None,
        )])
        assert len(calls) == 2 and live.current.decision.action == "correct"
        assert "What does the process produce" in out and secret not in out
        assert secret not in " ".join(state.document.log)
        assert not live.current.board and "t-describek" not in live.engine.revealed
        assert live.current.assessment.missing_criteria == (missing,)

    asyncio.run(run())


@pytest.mark.parametrize("change", ["pause", "replace"])
def test_pause_or_replaced_turn_discards_completed_assessment(change):
    async def run():
        live, state, context = waiting()
        proposed = assessment(live)
        before = live.engine.snapshot()
        original_beat = live.current
        calls = []
        selected = []

        async def generate(_ctx, _tools):
            calls.append(1)
            if change == "pause":
                state.paused = True
            else:
                live.current = replace(live.current, card="A newer turn is pending")
            yield proposed

        response = _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: state.paused,
            selected=selected.append,
        )
        assert [chunk async for chunk in response] == []
        assert calls == [1] and not selected
        assert original_beat.assessment is None and live.current.assessment is None
        assert live.engine.snapshot() == before

    asyncio.run(run())


def test_cancelled_assessment_closes_provider_without_selecting_or_progressing():
    async def run():
        live, state, context = waiting()
        before = live.engine.snapshot()
        entered = asyncio.Event()
        closed = []
        selected = []

        async def generate(_ctx, _tools):
            try:
                entered.set()
                await asyncio.Event().wait()
                yield "{}"
            finally:
                closed.append(1)

        async def consume():
            return [chunk async for chunk in _assessed_lesson_response(
                live, context, [], generate=generate, halted=lambda: state.paused,
                selected=selected.append,
            )]

        task = asyncio.create_task(consume())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed == [1] and not selected
        assert live.current.assessment is None and live.engine.snapshot() == before

    asyncio.run(run())


def test_ungraded_teaching_needs_only_one_provider_generation():
    async def run():
        live, state, context = waiting()
        live.current = live.engine.opening()
        calls = []

        async def generate(_ctx, _tools):
            calls.append(1)
            yield "TONE: calm\n<speech>Here is one idea.</speech>"
            yield "<speech>What do you think?</speech>"

        result = [chunk async for chunk in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: state.paused,
            selected=lambda _beat: pytest.fail("No assessment is needed for teaching"),
        )]
        assert calls == [1] and result

    asyncio.run(run())


def test_the_assessments_first_token_and_the_first_sentence_released_are_logged(
    caplog, monkeypatch,
):
    """Step 0 of the latency work (4 Nov 2026): the private assessment's first token rides
    its ``llm`` line, and the expression's first token and the moment its first sentence
    goes to the voice ride one ``first_sentence`` line, once a turn. Times only: no text."""
    import logging
    import time

    from support import BRAIN, VirtualClockLoop, _lines

    caplog.set_level(logging.INFO, logger=BRAIN)
    loop = VirtualClockLoop()
    monkeypatch.setattr(time, "monotonic", loop.time)

    async def run():
        live, state, context = waiting()
        proposed = assessment(live)
        calls = []

        async def generate(_ctx, _tools):
            calls.append(1)
            if len(calls) == 1:
                await asyncio.sleep(0.8)  # the assessor's first token
                yield proposed[: len(proposed) // 2]
                await asyncio.sleep(0.6)
                yield proposed[len(proposed) // 2 :]
            else:
                await asyncio.sleep(0.9)  # the expression's first token
                yield "TONE: calm\n"
                await asyncio.sleep(0.2)
                yield "<speech>Keep the thought group together.</speech>"
                await asyncio.sleep(0.3)
                yield "<speech>What do you think?</speech>"

        return [chunk async for chunk in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: state.paused,
            selected=lambda _beat: None,
        )]

    try:
        assert loop.run_until_complete(run())
    finally:
        loop.close()
    (graded,) = [f for f in _lines(caplog, "llm") if f.get("phase") == "assessment"]
    assert float(graded["ttft"]) == pytest.approx(0.8) and float(graded["seconds"]) == 1.4
    (first,) = _lines(caplog, "first_sentence")
    assert float(first["ttft"]) == pytest.approx(0.9)
    assert float(first["seconds"]) == pytest.approx(1.1) and first["repair"] == "0"
    assert set(first) == {"event", "session", "turn", "ttft", "seconds", "repair"}


def test_card_replacement_preserves_standing_instructions_and_original_context():
    original = Context([
        Item("system", ["Standing voice rules"], "standing"),
        Item("user", ["Learner answer"], "answer"),
        Item("system", ["Previous turn card"], "turn"),
    ])
    rendered = _replace_lesson_card(original, "Accepted feedback action")
    assert original.items[-1].content == ["Previous turn card"]
    assert rendered.items[0].content == ["Standing voice rules"]
    assert rendered.items[-1].content == ["Accepted feedback action"]


@pytest.mark.parametrize("unlabelled", ["Exactly right.", "Great job on that answer."])
def test_unlabelled_praise_is_repaired_without_regrading_or_losing_the_attempt(unlabelled):
    async def run():
        live, state, context = waiting()
        proposed = json.loads(assessment(live))
        proposed.update(verdict="incorrect", reason="missing", metCriteria=[])
        calls, persisted, selected = [], [], []
        # The session's writer takes the snapshot when its write begins; a request is all
        # the reply does.
        state.request_save = lambda: persisted.append(live.engine.snapshot())

        async def generate(ctx, _tools):
            number = len(calls)
            calls.append(ctx)
            if number == 0:
                yield json.dumps(proposed)
            elif number == 1:
                yield "TONE: calm\n" + unlabelled
            else:
                assert "EXPRESSION REPAIR" in ctx.items[-1].content[0]
                yield "TONE: calm\n<speech>Think about the words that belong together.</speech>"
                yield "<speech>Which words make one idea?</speech>"

        out = "".join([chunk async for chunk in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: False,
            selected=selected.append,
        )])
        # The accepted attempt's checkpoint was asked for alongside the reply.
        assert persisted and persisted[-1]["acceptedResponse"] is not None
        assert len(calls) == 3 and len(selected) == 1
        assert unlabelled not in out and "Think about" in out
        assert "<speech>" not in out and "<praise>" not in out
        assert not live.current.decision.praise_allowed
        # Frozen, not yet counted: the go counts once the repaired feedback is heard.
        question_id = live.current.question_id
        assert live.engine.answer_open
        assert question_id not in live.engine.learning_evidence.questions
        await live.tutor_final(out, interrupted=False)
        record = live.engine.learning_evidence.questions[question_id]
        assert record.attempts == 1 and record.result == "shown"
        # The repaired correction was heard: help on the chunk's check, its answer shown.
        assert question_id == "s1c2k" and record.assisted
        assert live.engine.states["s1"].check(question_id).help == ("correct",)

    asyncio.run(run())


def test_late_protocol_failure_preserves_the_accepted_action_without_replaying_speech():
    from tutor_agent.expression import ExpressionProtocolError

    async def run():
        live, _state, context = waiting()
        proposed = json.loads(assessment(live))
        proposed.update(verdict="incorrect", reason="missing", metCriteria=[])
        calls, out = [], []

        async def generate(_ctx, _tools):
            number = len(calls)
            calls.append(number)
            if number == 0:
                yield json.dumps(proposed)
            else:
                yield "TONE: calm\n<speech>Think about the words.</speech> "
                yield "<speech>This span was cut off"

        with pytest.raises(ExpressionProtocolError):
            async for chunk in _assessed_lesson_response(
                live, context, [], generate=generate, halted=lambda: False,
                selected=lambda _beat: None,
            ):
                out.append(chunk)
        assert calls == [0, 1] and "Think about" in "".join(out)
        assert live.expression_failed
        question_id = live.current.question_id
        cursor = live.engine.index, live.engine.stage, live.engine.pending_check
        await live.tutor_final("Think about the words.", interrupted=False)
        assert (live.engine.index, live.engine.stage, live.engine.pending_check) == cursor
        # The accepted action is kept for its repair, uncounted: a go counts once, when
        # its feedback is heard whole.
        assert live.engine.snapshot()["acceptedResponse"] is not None and live.engine.answer_open
        assert question_id not in live.engine.learning_evidence.questions
        assert live.engine.states["s1"].check(question_id).attempts == 0

    asyncio.run(run())


def test_accepted_feedback_streams_without_waiting_for_its_checkpoint_write():
    from tutor_agent.checkpoint import CheckpointWriter

    async def run():
        live, state, context = waiting()
        proposed = assessment(live)
        started, release, saved, calls = asyncio.Event(), asyncio.Event(), [], []

        async def write(_full):
            started.set()
            snapshot = live.engine.snapshot()
            await release.wait()  # storage is slow; the learner's feedback never waits on it
            saved.append(snapshot)

        state.request_save = CheckpointWriter(write).request

        async def generate(_ctx, _tools):
            calls.append(1)
            if len(calls) == 1:
                yield proposed
            else:
                yield "TONE: warm\n<speech>Keep that thought group together.</speech>"

        out = [part async for part in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: False,
            selected=lambda _beat: None,
        )]
        assert out and calls == [1, 1] and saved == []
        await asyncio.wait_for(started.wait(), 1)
        release.set()
        for _ in range(3):
            await asyncio.sleep(0)
        assert saved and saved[-1]["acceptedResponse"] is not None
        assert saved[-1]["acceptedResponse"]["counted"] is False

    asyncio.run(run())


def test_a_superseded_renderer_cannot_mutate_or_stream_under_the_new_turn():
    async def run():
        live, _state, context = waiting()
        proposed = assessment(live)
        calls, closed = [], []
        new_beat = None

        async def generate(_ctx, _tools):
            nonlocal new_beat
            number = len(calls)
            calls.append(number)
            try:
                if number == 0:
                    yield proposed
                else:
                    await asyncio.sleep(0)
                    live.user_turn("A fresh answer replaces the old expression")
                    new_beat = live.current
                    yield "INTENT: next\nVERDICT: correct\nTONE: excited\n" \
                        "<speech>Stale speech must never reach the new question.</speech>"
            finally:
                closed.append(number)

        result = [part async for part in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: False,
            selected=lambda _beat: None,
        )]
        assert result == [] and closed == calls == [0, 1]
        assert live.current is new_beat and live.current.assessment is None
        assert live._verdict is None and live._intent is None and live._turn_text == ""
        assert not live.expression_failed and live.expression_repairs_remaining is None

    asyncio.run(run())


def test_an_accepted_attempt_reaches_a_coalesced_checkpoint_without_holding_the_reply():
    from tutor_agent.checkpoint import CheckpointWriter

    async def run():
        live, state, context = waiting()
        proposed = assessment(live)
        snapshots, commits, calls = [], [], []
        entered = [asyncio.Event(), asyncio.Event()]
        release = [asyncio.Event(), asyncio.Event()]

        async def write(_full):
            number = len(snapshots)
            snapshots.append(live.engine.snapshot())
            entered[number].set()
            await release[number].wait()
            commits.append(snapshots[number])

        writer = CheckpointWriter(write)
        state.request_save = writer.request
        writer.request()
        await entered[0].wait()
        assert snapshots[0]["acceptedResponse"] is None

        async def generate(_ctx, _tools):
            calls.append(1)
            if len(calls) == 1:
                yield proposed
            else:
                yield "TONE: warm\n<speech>Keep that thought group together.</speech>"

        # An earlier write is still in flight; the reply streams anyway.
        result = [part async for part in _assessed_lesson_response(
            live, context, [], generate=generate, halted=lambda: False,
            selected=lambda _beat: None,
        )]
        assert result and calls == [1, 1] and commits == []
        release[0].set()
        await entered[1].wait()
        # The next write took the newest state: the accepted attempt.
        assert snapshots[1]["acceptedResponse"] is not None
        release[1].set()
        await writer.flush()
        assert commits[1]["acceptedResponse"] is not None
        # The decision is checkpointed; the go counts once its feedback is heard.
        assert commits[1]["acceptedResponse"]["counted"] is False

    asyncio.run(run())
