"""The brain log: one line per decision, readable back, and never in the way of a turn."""

from __future__ import annotations

import logging

from support import HANDS_OVER, answer, blueprint, speak, to_check
from tutor_agent.lesson.brain_log import BRAIN, clip, format_line
from tutor_agent.lesson.engine import LessonEngine


def test_a_line_names_its_event_and_quotes_text_with_spaces():
    fields = {"said": "correct", "kept": "partial", "heard": 'she said "hi"', "n": 3}
    line = format_line("verdict", fields)
    assert line.startswith("brain event=verdict said=correct kept=partial ")
    assert 'heard="she said \\"hi\\""' in line and line.endswith(" n=3")


def test_empty_none_bool_and_list_values_are_spelled_plainly():
    fields = {"gone": None, "empty": "", "on": True, "off": False, "ids": ["a", "b"], "none": []}
    line = format_line("x", fields)
    assert "gone=" not in line
    assert 'empty=""' in line and "on=yes" in line and "off=no" in line
    assert "ids=a,b" in line and "none=-" in line


def test_text_is_clipped_to_the_limit():
    long = "word " * 200
    assert len(clip(long)) <= int(BRAIN["maxTextChars"])
    assert clip(long).endswith("…")


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "tutor-agent.brain"]


def test_the_engine_logs_each_decision_with_its_session_and_beat(caplog):
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = LessonEngine(blueprint())
    engine.session_id = "sess-1"
    to_check(engine)
    answer(engine, "partial", "because speed")
    lines = _lines(caplog)
    events = [line.split()[1] for line in lines]
    assert "event=beat" in events and "event=learner" in events and "event=verdict" in events
    assert "event=spoken" in events and "event=intent" in events
    assert "event=policy_move" in events and "event=assess" in events
    assert all("session=sess-1" in line and "turn=" in line for line in lines)
    verdict = next(line for line in lines if "event=verdict" in line)
    assert "said=partial" in verdict and "kept=partial" in verdict


def test_a_steer_is_logged_with_where_the_lesson_went(caplog):
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = LessonEngine(blueprint())
    to_check(engine)
    answer(engine, "question", "can we stop here?", "Sure. " + HANDS_OVER, intent="stop")
    steer = next(line for line in _lines(caplog) if "event=steer" in line)
    assert "intent=stop" in steer and "moved=recap" in steer and "from_stage=ask" in steer


def test_a_board_token_is_logged_drawn_or_refused(caplog):
    caplog.set_level(logging.INFO, logger="tutor-agent.brain")
    engine = LessonEngine(blueprint())
    speak(engine, engine.opening(), "[[s1b1]] Speed is not it. [[nope]] What matters most?")
    lines = [line for line in _lines(caplog) if "event=board" in line]
    assert any("token=s1b1" in line and "drawn=s1b1" in line for line in lines)
    refused = next(line for line in lines if "token=nope" in line)
    assert "drawn=none" in refused and 'reason="not listed on this card"' in refused


def test_logging_never_raises_on_odd_values():
    class Odd:
        def __str__(self) -> str:
            raise RuntimeError("no")

    from tutor_agent.lesson.brain_log import brain

    brain("odd", value=Odd())  # swallowed: a log line must not break a turn
