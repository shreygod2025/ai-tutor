"""Malformed expression is expressed again within one shared repair budget, from what was
heard (the boundary that starts it: ``test_session_lanes``)."""

import asyncio
import json

import pytest

from support import assessment, waiting
from tutor_agent.expression import ExpressionProtocolError
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.limits import LESSON
from tutor_agent.livekit_session import _assessed_lesson_response


def test_say_again_prioritises_the_accepted_action_and_uses_only_heard_text():
    async def run():
        live, _state, _ctx = waiting()
        proposed = json.loads(assessment(live))
        proposed.update(verdict="incorrect", reason="missing", metCriteria=[])
        selected = accept_assessment(live.engine, live.current, json.dumps(proposed))
        live.current = selected
        live.expression_failed = True
        live._turn_text = "UNHEARD GENERATED TEXT"
        await live.tutor_final("Think about the words.", interrupted=False)
        assert live.engine.floor_open
        cards = []

        async def start_reply(card):
            cards.append(card)

        live._start_reply = start_reply
        await live.say_again()
        assert live.current.attempt_recorded and live.current.assessment == selected.assessment
        assert live.current.decision == selected.decision
        assert "Think about the words." in cards[-1] and "RESUMING" in cards[-1]
        assert "UNHEARD GENERATED TEXT" not in cards[-1]
        # Owed, not counted: the go counts once the hint is heard whole.
        assert selected.question_id not in live.engine.learning_evidence.questions
        assert live.engine.answer_open

    asyncio.run(run())


def test_after_playout_repair_consumes_the_same_budget_and_never_reassesses():
    async def run():
        live, _state, ctx = waiting()
        proposed = json.loads(assessment(live))
        proposed.update(verdict="incorrect", reason="missing", metCriteria=[])
        calls = []

        async def first_generation(_ctx, _tools):
            calls.append(1)
            if len(calls) == 1:
                yield json.dumps(proposed)
            else:
                yield "TONE: calm\n<speech>Think about the words.</speech> "
                yield "<speech>Unclosed text"

        with pytest.raises(ExpressionProtocolError):
            async for _ in _assessed_lesson_response(
                live, ctx, [], generate=first_generation, halted=lambda: False,
                selected=lambda _beat: None,
            ):
                pass
        assert live.expression_repairs_remaining == LESSON["expressionProtocolRepairs"]
        await live.tutor_final("Think about the words.", interrupted=False)
        await live.say_again()
        repairs = []

        async def invalid_repair(_ctx, _tools):
            repairs.append(1)
            yield "TONE: calm\nUnlabelled text."

        with pytest.raises(ExpressionProtocolError):
            async for _ in _assessed_lesson_response(
                live, ctx, [], generate=invalid_repair, halted=lambda: False,
                selected=lambda _beat: pytest.fail("Recovery must not reassess"),
            ):
                pass
        assert len(repairs) == LESSON["expressionProtocolRepairs"]
        assert live.expression_repairs_remaining == 0
        # Never assessed again, and not counted while its feedback has not been heard.
        assert live.current.question_id not in live.engine.learning_evidence.questions
        live.user_turn("A fresh learner turn")
        assert live.expression_repairs_remaining is None and not live.expression_failed

    asyncio.run(run())


def test_manual_resume_of_failed_teaching_never_uses_unheard_generated_text():
    async def run():
        live, _state, _ctx = waiting()
        live.current = live.engine.opening()
        live.expression_failed = True
        live.expression_repairs_remaining = int(LESSON["expressionProtocolRepairs"])
        live._turn_text = "UNHEARD GENERATED TEXT"
        live._heard_text = ""
        cards = []

        async def start_reply(card):
            cards.append(card)

        live._start_reply = start_reply
        await live._resume()
        assert cards and "UNHEARD GENERATED TEXT" not in cards[-1]
        assert "RESUMING" not in cards[-1]

    asyncio.run(run())


def test_cancelling_an_inline_repair_does_not_restore_its_spent_budget():
    async def run():
        live, _state, ctx = waiting()
        # Unlabelled words need a repair only where the labels protect something: an
        # answer that may not be praised. When praise is permitted they are speech.
        judged = json.loads(assessment(live))
        judged.update(verdict="incorrect", reason="missing", metCriteria=[])
        proposed = json.dumps(judged)
        entered = asyncio.Event()
        calls = []

        async def generate(_ctx, _tools):
            calls.append(1)
            if len(calls) == 1:
                yield proposed
            elif len(calls) == 2:
                yield "TONE: calm\nUnlabelled text."
            else:
                entered.set()
                await asyncio.Event().wait()

        async def consume():
            return [part async for part in _assessed_lesson_response(
                live, ctx, [], generate=generate, halted=lambda: False,
                selected=lambda _beat: None,
            )]

        task = asyncio.create_task(consume())
        await entered.wait()
        assert live.expression_repairs_remaining == int(LESSON["expressionProtocolRepairs"]) - 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert live.expression_repairs_remaining == int(LESSON["expressionProtocolRepairs"]) - 1

    asyncio.run(run())
