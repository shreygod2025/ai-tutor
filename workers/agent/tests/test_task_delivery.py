"""A timed spoken attempt's measured delivery (TCY D5, user decision 26 Oct 2026).

The voice detector that ends a monologue also times it: seconds spoken against the respond
time, a late start, the longest pause and the words before it, and whether their silence or
the clock ended it. The facts ride the grade beat to the feedback card as MEASURED; the
private assessment and the verdict never see them. Timelines here are synthetic, in seconds
since the respond window opened.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest

from support import TRANSCRIPT_WORDS, assessed, attempt, describe
from support import taught_task_plan as plan
from test_task_listening import World, _beat, _task
from tutor_agent.lesson.delivery import Delivery, measure
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.prompts import task_feedback_card
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turn_taking import (
    ENDED_CLOCK,
    ENDED_SILENCE,
    LISTEN_ITEMS,
    LISTEN_MONOLOGUE,
    LISTEN_PREPARE,
    LISTEN_TYPED,
    TASK_TURNS,
    TaskListener,
)

LONG = float(TASK_TURNS["longPauseSeconds"])


class Clock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += seconds


# -- measure: synthetic timelines ----------------------------------------------------------


def test_a_normal_attempt_is_its_spoken_time_against_the_time_allowed() -> None:
    delivery = measure(
        [(1.0, 12.0), (12.6, 30.4)],
        [(13.2, "The chart shows the number of tourists"), (31.5, "in three countries.")],
        allowed=40, time_ran_out=False,
    )
    assert delivery is not None
    assert delivery.facts() == {
        "spokeSeconds": 29, "allowedSeconds": 40, "ended": "they stopped",
    }  # a one-second start and a half-second break are not named


def test_a_late_start_is_named_from_the_long_pause_threshold() -> None:
    late = measure([(LONG + 3.2, 30.0)], [(31.0, "words")], allowed=40, time_ran_out=False)
    assert late is not None and late.facts()["startSeconds"] == round(LONG + 3.2)
    prompt = measure([(LONG - 0.5, 30.0)], [(31.0, "words")], allowed=40, time_ran_out=False)
    assert prompt is not None and "startSeconds" not in prompt.facts()


def test_a_long_pause_is_named_with_the_words_before_it() -> None:
    delivery = measure(
        [(0.5, 4.0), (4.0 + LONG + 0.6, 20.0)],
        [(5.0, "the chart shows"), (21.0, "a steady rise in sales.")],
        allowed=40, time_ran_out=False,
    )
    assert delivery is not None
    facts = delivery.facts()
    assert facts["longestPauseSeconds"] == round(LONG + 0.6)
    assert facts["pauseAfter"] == "the chart shows"
    # Under the threshold the pause is not named at all.
    short = measure(
        [(0.5, 4.0), (4.0 + LONG - 0.1, 20.0)],
        [(5.0, "the chart shows"), (21.0, "a rise.")],
        allowed=40, time_ran_out=False,
    )
    assert short is not None and "longestPauseSeconds" not in short.facts()
    assert "pauseAfter" not in short.facts()


def test_a_pause_whose_words_landed_after_the_voice_came_back_names_no_words() -> None:
    delivery = measure(
        [(0.5, 4.0), (4.0 + LONG + 1.0, 20.0)],
        [(21.0, "the chart shows a steady rise")],  # one transcript for both segments
        allowed=40, time_ran_out=False,
    )
    assert delivery is not None
    assert delivery.facts()["longestPauseSeconds"] == round(LONG + 1.0)
    assert "pauseAfter" not in delivery.facts()


def test_an_attempt_the_clock_stopped_counts_the_voice_it_cut_off() -> None:
    delivery = measure(
        [(0.8, 20.0), (20.6, 50.0)],  # still talking when the window closed
        [(21.0, "The lecture was about coral reefs")],
        allowed=40, time_ran_out=True,
    )
    assert delivery is not None
    assert delivery.facts() == {
        "spokeSeconds": 49, "allowedSeconds": 40, "ended": "the time ran out",
    }


def test_no_voice_or_only_noise_measures_nothing() -> None:
    assert measure([], [], allowed=40, time_ran_out=False) is None
    assert measure([], [], allowed=40, time_ran_out=True) is None
    # A cough no transcript followed is not their speech.
    assert measure([(2.0, 2.4)], [], allowed=40, time_ran_out=False) is None
    noise_after = measure(
        [(1.0, 10.0), (14.0, 14.3)], [(11.0, "my whole answer")],
        allowed=40, time_ran_out=False,
    )
    assert noise_after is not None and noise_after.facts()["spokeSeconds"] == 9
    assert "longestPauseSeconds" not in noise_after.facts()


def test_voice_before_the_window_counts_as_spoken_and_is_no_late_start() -> None:
    delivery = measure(
        [(-4.0, -0.5), (0.4, 12.0)], [(0.0, "Okay this picture shows"), (13.0, "a map.")],
        allowed=40, time_ran_out=False,
    )
    assert delivery is not None
    assert delivery.start == 0.0 and delivery.facts()["spokeSeconds"] == 16


def test_a_task_without_a_clock_has_no_time_allowed_and_numbers_round_half_up() -> None:
    delivery = measure([(0.0, 12.5)], [(13.0, "words")], allowed=0, time_ran_out=False)
    assert delivery is not None
    assert delivery.facts() == {"spokeSeconds": 13, "ended": "they stopped"}


# -- the listener records the timeline ------------------------------------------------------


def test_the_listener_times_a_monologue_from_its_voice_events() -> None:
    clock = Clock()
    listener = TaskListener(clock)
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    clock.tick(LONG + 2)  # a late start
    listener.speaking()
    clock.tick(6)
    listener.quiet()
    clock.tick(0.8)
    listener.heard("The chart shows")
    listener.pause()  # a recording played over the attempt: not their pause
    clock.tick(60)
    listener.resume()
    clock.tick(LONG)  # their own long pause
    listener.speaking()
    clock.tick(9)
    listener.quiet()
    clock.tick(0.8)
    listener.heard("a steady rise in sales.")
    delivery = listener.delivery(ENDED_SILENCE)
    assert delivery is not None
    assert delivery.facts() == {
        "spokeSeconds": round(6 + 0.8 + LONG + 9),
        "allowedSeconds": 40,
        "ended": "they stopped",
        "startSeconds": round(LONG + 2),
        "longestPauseSeconds": round(0.8 + LONG),
        "pauseAfter": "The chart shows",
    }
    assert listener.delivery(ENDED_CLOCK).facts()["ended"] == "the time ran out"


def test_a_voice_that_began_before_the_window_is_timed_from_its_opening() -> None:
    clock = Clock()
    listener = TaskListener(clock)
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)  # they started over the tutor
    clock.tick(5)
    listener.quiet()
    clock.tick(0.8)
    listener.heard("I think the graph")
    delivery = listener.delivery(ENDED_SILENCE)
    assert delivery is not None and delivery.start == 0.0
    assert delivery.facts()["spokeSeconds"] == 5


def test_speech_that_ended_the_preparation_opens_the_attempt_with_its_timing() -> None:
    clock = Clock()
    listener = TaskListener(clock)
    listener.arm(LISTEN_PREPARE, prepare_seconds=25)
    clock.tick(10)
    listener.speaking()
    clock.tick(4)
    listener.quiet()
    clock.tick(1)
    words = "Okay this map shows"
    listener.heard(words)
    text = listener.disarm()  # the window ended on their words
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    listener.carry_voice()
    listener.heard(text)
    clock.tick(0.5)
    listener.speaking()
    clock.tick(20)
    listener.quiet()
    clock.tick(0.8)
    listener.heard("a town in two years.")
    delivery = listener.delivery(ENDED_SILENCE)
    assert delivery is not None
    facts = delivery.facts()
    assert facts["spokeSeconds"] == round(4 + 1 + 0.5 + 20)
    assert "startSeconds" not in facts  # they began before their time started


def test_a_still_open_voice_carried_from_the_preparation_holds_the_silence_rule() -> None:
    clock = Clock()
    listener = TaskListener(clock)
    listener.arm(LISTEN_PREPARE, prepare_seconds=25)
    listener.speaking()
    clock.tick(2)
    listener.heard("Okay")
    listener.disarm()
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    listener.carry_voice()
    listener.heard("Okay")
    clock.tick(float(TASK_TURNS["monologueSilenceSeconds"]) * 2)
    assert listener.due() is None  # their voice is still going
    listener.quiet()
    clock.tick(0.8)
    listener.heard("this is a map of a town")
    assert listener.delivery(ENDED_SILENCE).facts()["spokeSeconds"] == round(
        2 + float(TASK_TURNS["monologueSilenceSeconds"]) * 2
    )


@pytest.mark.parametrize("mode", [LISTEN_ITEMS, LISTEN_TYPED, LISTEN_PREPARE])
def test_only_a_monologue_is_measured(mode: str) -> None:
    clock = Clock()
    listener = TaskListener(clock)
    listener.arm(mode, respond_seconds=40, prepare_seconds=25)
    listener.speaking()
    clock.tick(3)
    listener.quiet()
    listener.heard("Paris")
    assert listener.delivery(ENDED_SILENCE) is None


def test_words_carried_from_a_checkpoint_are_not_timed() -> None:
    clock = Clock()
    listener = TaskListener(clock)
    listener.restore({"mode": LISTEN_MONOLOGUE, "item": 0, "elapsed": 12, "text": "so far"})
    listener.arm(LISTEN_MONOLOGUE, respond_seconds=40)
    listener.speaking()
    clock.tick(5)
    listener.quiet()
    listener.heard("and the rest")
    assert listener.delivery(ENDED_SILENCE) is None


# -- the feedback card ------------------------------------------------------------------------


MEASURED = {
    "spokeSeconds": 31, "allowedSeconds": 40, "ended": "they stopped",
    "longestPauseSeconds": 4, "pauseAfter": "the chart shows",
}


def _card(**overrides: Any) -> str:
    engine = LessonEngine(plan([describe()]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    fields: dict[str, Any] = {
        "item": 0, "action": "advance", "verdict": "correct", "intent": "answer",
        "asked": beat.task.instruction, "answer": TRANSCRIPT_WORDS,
        "good": "you named the raw materials", "fix": "group the middle stages",
    }
    fields.update(overrides)
    return task_feedback_card(engine.target, beat.task, **fields)


@pytest.mark.parametrize("action,verdict", [("advance", "correct"), ("elicit", "partial"),
                                            ("hint", "incorrect"), ("correct", "incorrect")])
def test_the_card_carries_measured_timing_as_data_and_one_fact_at_most(
    action: str, verdict: str,
) -> None:
    card = _card(action=action, verdict=verdict, measured=MEASURED)
    assert "MEASURED, from their voice, approximate, for feedback only" in card
    assert json.dumps(MEASURED) in card
    assert "and their timing as MEASURED gives it" in card
    assert "Use at most ONE of these facts, and only when it serves the one fix" in card
    assert 'Say each number as "about"' in card
    assert "Timing never changes the verdict" in card
    assert "no measured duration is provided" not in card
    assert "Say nothing about how anything sounded" in card
    assert "pronunciation" not in card.casefold()


def test_without_a_measurement_the_card_says_none_was_provided() -> None:
    card = _card()
    assert "no measured duration is provided" in card
    assert "MEASURED" not in card and "timing" not in card
    # TCY #12: the card points to the one statement of what the tutor can judge.
    assert ("Talk about what they said, as WHAT YOU CAN JUDGE has it: its content, its order, "
            "the words they chose, anything they left out or changed.") in card
    assert "Say nothing about how anything sounded" in card
    assert "pronunciation" not in card.casefold()
    assert "could not hear" not in card


@pytest.mark.parametrize("overrides", [
    {"action": "clarify", "verdict": "uncertain"},
    {"steering": True},
])
def test_a_clarify_or_steering_turn_gets_no_timing(overrides: dict[str, Any]) -> None:
    card = _card(measured=MEASURED, **overrides)
    assert "MEASURED" not in card and "spokeSeconds" not in card


# -- the response path: the feedback card sees it, the verdict does not -----------------------


def test_the_grade_beats_delivery_reaches_the_feedback_card_and_never_the_assessor() -> None:
    engine = LessonEngine(plan([describe()]))
    beat = attempt(engine, TRANSCRIPT_WORDS)
    delivery = Delivery(spoke=30.6, allowed=40, start=1.0)
    beat = replace(beat, delivery=delivery)
    private = assessment_request(engine, beat)
    assert private is not None
    assert "MEASURED" not in private and "spokeSeconds" not in private
    selected = accept_assessment(engine, beat, assessed(TRANSCRIPT_WORDS, verdict="partial"))
    assert selected.decision.verdict == "partial"  # the model's reading of the words
    assert selected.delivery is delivery
    assert json.dumps(delivery.facts()) in selected.card
    assert '"spokeSeconds": 31, "allowedSeconds": 40' in selected.card


# -- the live session: the monologue's timing rides its grade beat ---------------------------


class _GradingEngine:
    """The fake engine's grade beat, with the task on it as the real engine's has."""

    def __init__(self, task: Any) -> None:
        self.task = task

    def __call__(self, text: str) -> Beat:
        return Beat("task_grade", "GRADE the attempt", "s1", grades=True, task=self.task,
                    task_phase="grade", listen_mode=LISTEN_MONOLOGUE)


def test_the_live_session_puts_the_monologues_timing_on_its_grade_beat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tick = 0.02
    monkeypatch.setitem(TASK_TURNS, "monologueSilenceSeconds", tick)
    monkeypatch.setitem(TASK_TURNS, "monologueGraceSeconds", 0)

    async def run() -> World:
        world = World()
        task = _task(timing={"prepareSeconds": 0, "respondSeconds": 40})
        world.engine.on_performance = _GradingEngine(task)  # type: ignore[method-assign]
        await world.spoken(_beat(task, listen=LISTEN_MONOLOGUE))
        world.live.learner_speaking()
        await asyncio.sleep(tick * 3)  # over the platform clock's resolution
        world.live.learner_quiet()
        assert world.live.heard_voice("The chart shows a rise.")
        await world.settle(tick * 4)
        return world

    world = asyncio.run(run())
    beat = world.live.current
    assert beat is not None and beat.kind == "task_grade"
    assert beat.delivery is not None and beat.delivery.allowed == 40
    assert beat.delivery.facts()["ended"] == "they stopped"
    world.close()
