"""A move with nothing to ask asks nothing, a backchannel is not a turn, the greeting's
question fills its name slot, a picture nobody can see is never said to be in front of
them nor asked about as imagined, and an exam fact is the document's (user decisions, 14 Oct
2026, from a Describe Image session: every step got a question even "imagine a chart" with no
chart shown, "I" and "Okay" from a quiet learner were answered, and "{name}" was spoken with
its braces; TCY, 6 Nov 2026: questions that ask the learner to imagine a scenario are not
relevant, and a lesson's cases and examples are the document's own)."""

from __future__ import annotations

from support import _target, blueprint, plan_of, speak, to_check
from tutor_agent.lesson.compiler import AUTHOR_SYSTEM
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import TUTOR_SYSTEM
from tutor_agent.lesson.turn_taking import NOISE_SOUNDS, noise_reason, sounds_like_noise
from tutor_agent.lesson.turns import opener_line


def test_a_middle_move_with_no_question_is_said_and_the_lesson_goes_straight_on():
    # A target that only teaches: its chunks said in one turn that asks nothing.
    engine = LessonEngine(plan_of([
        _target("s1", "Not a race", check=False, document=False, target_check=False),
        _target("s2", "Thought groups"),
    ]), learner_name="Rakesh")
    beat = engine.opening()
    # No question is made up for it: its chunks are said in passing, and the turn's one
    # question is the next target's own check.
    assert 'IN PASSING FIRST, from "Not a race", nothing asked on it' in beat.card
    assert beat.waits and beat.then.target.id == "s2" and beat.then.check_id == "s2c2k"
    assert beat.card.count("Write ONE short question") == 1
    speak(engine, beat, "Content is the gatekeeper: a zero there and the rest is skipped. "
                        "What would you keep steady?")
    assert engine.states["s1"].delivered[:2] == ("s1c1", "s1c2")
    assert engine.pending_check == "s2c2k"


def test_a_backchannel_is_dropped_over_the_tutor_and_reaches_the_model_once_free():
    # User decision, 18 Oct 2026: "so" or "theek hai" to an open question is an answer the
    # model reads; code drops a sound only while the tutor is speaking (noise taking the
    # floor), never while the floor is the learner's.
    for heard in ("so", "theek hai", "I", "Okay", "I mean,", "I Okay", "okay okay"):
        assert noise_reason(heard, tutor_speaking=True) == NOISE_SOUNDS, heard
        assert noise_reason(heard, tutor_speaking=False) == "", heard
        assert not sounds_like_noise(heard, tutor_speaking=False), heard
    for heard in ("so", "theek hai"):
        engine = LessonEngine(blueprint())
        to_check(engine)
        assert engine.floor_open
        beat = engine.on_learner(heard)
        assert beat.grades and f'"{heard}"' in beat.card, heard
    # A real short answer is kept too: an article, a yes, a word of the lesson.
    for heard in ("a", "an", "the", "yes", "no", "haan ji", "yeah", "I rush when I'm nervous"):
        assert not sounds_like_noise(heard, tutor_speaking=False), heard
        assert not sounds_like_noise(heard, tutor_speaking=True), heard


def test_the_greetings_question_fills_or_drops_its_name_slot():
    plan = blueprint().model_copy(
        update={
            "title": "PTE Describe Image",
            "opening_question": "Have you tried Describe Image before, {name}?",
        }
    )
    assert opener_line(plan, "Rakesh") == "Have you tried Describe Image before, Rakesh?"
    assert opener_line(plan) == "Have you tried Describe Image before?"
    assert "{name}" not in opener_line(plan, "")


def test_a_question_about_something_not_shown_is_never_asked_as_imagined():
    # User decision, 18 Oct 2026 (TCY, 15 Oct: "the table's in front of you" with no table
    # on the screen): the compiler writes a question only about what the learner can see,
    # and the tutor never says the thing is in front of them. TCY, 6 Nov 2026: a question
    # that asks the learner to imagine a scenario is not relevant, so neither the compiler
    # nor the tutor writes one, or asks them to imagine one. Prompt words, no pattern check.
    assert ("Never write a scenario and never ask the learner to imagine one: no imagined "
            "learner, candidate, friend, chart or situation") in AUTHOR_SYSTEM
    assert "Do not claim a visual or passage is on the screen when it is not" in AUTHOR_SYSTEM
    assert ("never say or imply it is in front of them, never ask them to imagine one, and "
            "never describe one of your own") in TUTOR_SYSTEM
    # Any sentence, not only a question (TCY, 23 Oct 2026: a taught point said "look at
    # the title and the axis labels" with no graph on the screen).
    assert "a point you teach as much as a question you ask" in TUTOR_SYSTEM
    assert "say plainly in one sentence that it is not on their screen" in TUTOR_SYSTEM
    # The tutor writes a check live: its card names the case it is built on, the instance
    # the check uses when one is up, else a case from the material (never one it does not
    # hold, and never the example the turn talks through), and never says something is on
    # the board when nothing is.
    bare = _target("s1", "Describe Image", chunks=1, example=False, document=False)
    beat = LessonEngine(plan_of([bare])).opening()  # the chunk taught, ending on its check
    move = beat.then
    assert move.check_id == "s1c1k" and move.instance is None and not move.media
    (check,) = [line for line in beat.card.splitlines() if line.startswith("CHECK s1c1k")]
    assert "a case from the MATERIAL, in words the MATERIAL holds" in check
    assert "written on the board as you ask" in check
    assert "now on the board" not in check and "already on the board" not in check
    # An example the check does not use is only an example: never the check's case.
    engine = LessonEngine(plan_of([_target("s1", "Describe Image", chunks=1)]))
    shown = engine.opening()  # taught with its example up, ending on the check
    assert shown.then.check_id == "s1c1k" and shown.then.examples
    (check,) = [line for line in shown.card.splitlines() if line.startswith("CHECK s1c1k")]
    assert "other than the example this turn shows" in check
    assert "now on the board" not in check and "already on the board" not in check
    # The instance the check uses is its case, named as on the board.
    used = _target("s1", "Describe Image", chunks=1)
    used["chunks"][0]["check"]["uses"] = "s1x1"
    engine = LessonEngine(plan_of([used]))
    shown = engine.opening()  # the chunk opens on its case
    (check,) = [line for line in shown.card.splitlines() if line.startswith("CHECK s1c1k")]
    assert "the case now on the board" in check


def test_an_exam_fact_comes_only_from_the_document():
    # TCY, 15 Oct 2026: "the tutor said 60 seconds for Describe Image; it is 40". A time,
    # a score, a count or a rule of the task is the document's; when it gives none the
    # tutor says so, and general teaching talk stays the tutor's own.
    rule = TUTOR_SYSTEM[TUTOR_SYSTEM.index("A fact about the exam or this task"):]
    assert "comes only from the card or the document's own words, never from memory" in rule
    assert "When the document gives none, say so in a few words rather than supply one" in rule
    assert "that general teaching talk is yours" in rule
