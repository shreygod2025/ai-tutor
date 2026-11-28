"""The voice tone of a turn: the model proposes a locked preset, code keeps what is allowed."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from support import (
    GENTLE,
    PRAISE_ONLY,
    _at_check,
    _noop,
    _stream,
    blueprint,
    judged,
    judgment,
    to_check,
    unasked,
)
from support import _tone_live as _live
from tutor_agent.lesson.prompts import TUTOR_SYSTEM, VERDICT_PREFIX, parse_verdict
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.tone import (
    TONE_PREFIX,
    TONES,
    UNGRADED,
    choose_tone,
    default_tone,
    parse_tone,
    tone_names,
)
from tutor_agent.lesson.turns import finish_turn

FIRM = TONES["allowed"]["incorrect"][-1]
NORMAL = TONES["default"]


def test_every_rule_names_a_locked_preset():
    names = set(tone_names())
    assert TONES["default"] in names
    assert set(TONES["byBeat"].values()) <= names
    for situation, allowed in TONES["allowed"].items():
        assert allowed and set(allowed) <= names, situation
    # The voice twin of the praise gate: only a correct answer may be celebrated.
    assert [s for s, allowed in TONES["allowed"].items() if PRAISE_ONLY in allowed] == ["correct"]
    assert UNGRADED in TONES["allowed"]


def test_the_tutor_prompt_lists_the_locked_tones():
    for name in tone_names():
        assert f"{name} = " in TUTOR_SYSTEM
    assert TONE_PREFIX in TUTOR_SYSTEM


def test_code_owned_beats_ignore_a_proposal():
    for kind, tone in TONES["byBeat"].items():
        assert choose_tone(kind, None, FIRM) == tone


@pytest.mark.parametrize(
    ("verdict", "proposed", "kept"),
    [
        ("correct", PRAISE_ONLY, PRAISE_ONLY),
        ("correct", None, PRAISE_ONLY),
        ("partial", PRAISE_ONLY, GENTLE),
        ("incorrect", NORMAL, GENTLE),
        ("incorrect", FIRM, FIRM),
        ("question", GENTLE, GENTLE),
        ("question", "sarcastic", default_tone("question")),
        (None, PRAISE_ONLY, default_tone(UNGRADED)),
        (None, FIRM, FIRM),
    ],
)
def test_a_proposal_is_kept_only_where_the_situation_allows_it(verdict, proposed, kept):
    kind = "grade" if verdict else "reply"
    assert choose_tone(kind, verdict, proposed) == kept


def test_the_tone_line_is_a_header_and_never_speech():
    assert parse_tone(f"{TONE_PREFIX} {FIRM}\nLet's carry on.") == (FIRM, "Let's carry on.")
    assert parse_tone(f"tone: {FIRM.upper()}.\nOkay.") == (FIRM, "Okay.")
    assert parse_tone(f"{TONE_PREFIX} sarcastic\nOkay.") == (None, "Okay.")
    assert parse_tone("Tonight we practise.") == (None, "Tonight we practise.")
    said, speech = parse_verdict(f"{VERDICT_PREFIX} partial\n{TONE_PREFIX} {GENTLE}\nNearly.")
    assert (said, speech) == ("partial", "Nearly.")


def test_a_harness_turn_strips_the_tone_line_too():
    engine = _taught_engine()
    beat = _asked_back(engine, "fluency means what exactly")
    turn = finish_turn(
        engine, beat, f"{VERDICT_PREFIX} question\n{TONE_PREFIX} {NORMAL}\nGood one."
    )
    assert turn.speech == "Good one."
    # A question is the model's to see: the INTENT and VERDICT lines are headers too.
    beat = _asked_back(engine, "what does fluency mean?")
    assert beat.listens
    raw =f"INTENT: question\n{VERDICT_PREFIX} question\n{TONE_PREFIX} {NORMAL}\nAn even pace."
    assert finish_turn(engine, beat, raw).speech == "An even pace."


def _taught_engine() -> Any:
    from tutor_agent.lesson.engine import LessonEngine

    engine = LessonEngine(blueprint())
    to_check(engine)  # taught up to the first check, which is open
    return engine


def _asked_back(engine: Any, said: str) -> Any:
    """The learner asks a question while a check is open: it is assessed as one, and the
    selected beat clarifies with the check still open."""
    beat = engine.on_learner(said)
    assert beat.kind == "grade"
    selected = accept_assessment(
        engine, beat, judgment(engine, beat, "question", intent="question", reason="question"),
    )
    assert selected.decision.action == "clarify"
    return selected


def _assessed(live: Any, said: str, verdict: str) -> None:
    """The learner answers the open check live and the private assessment reads
    ``verdict``: the turn streamed next expresses the selected feedback."""
    live.user_turn(said)
    live.current = accept_assessment(live.engine, live.current, judged(live, verdict))


def test_a_wrong_answer_is_heard_gently_whatever_the_model_proposed():
    tones: list[str] = []
    live = _live(tones)
    _at_check(live)
    _assessed(live, "Reading slowly is better maybe.", "partial")
    out = _stream(
        live,
        [f"{VERDICT_PREFIX} par", f"tial\n{TONE_PREFIX[:2]}", f"{TONE_PREFIX[2:]} {PRAISE_ONLY}\n"]
        + ["Nearly there. ", "Add one more idea."],
    )
    # The help is spoken as the model wrote it; code adds no question of its own and
    # cuts nothing (14 Oct 2026). The card asks for the question last.
    assert out.rstrip() == "Nearly there. Add one more idea."
    assert tones[-1] == GENTLE


def test_a_right_answer_is_celebrated_and_the_headers_are_never_spoken():
    tones: list[str] = []
    live = _live(tones)
    _at_check(live)
    # The first chunk check, written live: its criterion is "names a steady pace".
    assert live.engine.open_check is not None and live.engine.open_check.check_id == "s1c2k"
    _assessed(live, "a steady pace, because it keeps the flow going", "correct")
    out = _stream(
        live, [f"{VERDICT_PREFIX} correct\n{TONE_PREFIX} {PRAISE_ONLY}\nYes, ", "spot on."]
    )
    assert out == "Yes, spot on."
    assert tones[-1] == PRAISE_ONLY


def test_a_rude_learner_is_answered_in_the_firm_voice_mid_teaching():
    tones: list[str] = []
    live = _live(tones)
    live.engine.opening()
    live.user_turn("this is stupid and so are you")
    assert tones[-1] == default_tone(UNGRADED)  # the default until the turn's header arrives
    out = _stream(live, ["TO", f"NE: {FIRM}", "\nLet's keep this ", "respectful."])
    assert unasked(out) == "Let's keep this respectful."
    assert tones[-1] == FIRM


def test_a_reply_without_a_tone_line_passes_through_in_the_normal_voice():
    tones: list[str] = []
    live = _live(tones)
    live.engine.opening()
    live.user_turn("can you give an example?")
    out = _stream(live, ["To", "day's example ", "is simple."])
    assert unasked(out) == "Today's example is simple."
    assert tones[-1] == default_tone(UNGRADED)


def test_a_teaching_turn_starts_in_the_teaching_default_and_may_pick_its_own():
    tones: list[str] = []
    live = _live(tones)

    async def run() -> None:
        live.state.lifecycle = SimpleNamespace(current_step=None)
        live.state.plan = SimpleNamespace(units=())
        live.state.document = SimpleNamespace(start_step=lambda _id: None, heading=_noop)
        await live.begin(live.engine.opening())

    asyncio.run(run())
    assert tones == [default_tone("teach")]
    # The model's TONE line then picks the feeling of the moment, within what teaching allows.
    assert choose_tone("teach", None, "excited") == "excited"
    assert choose_tone("teach", None, PRAISE_ONLY) == default_tone("teach")
