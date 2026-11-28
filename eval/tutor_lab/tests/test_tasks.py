"""Offline acceptance for tasks in the lesson plan (ADR-048, docs/reference/tasks.md).

Three layers, none of which contacts a provider or a room:

* the hand-built fixture plans under ``fixtures/tasks`` validate, cover every task kind
  and ask the catalogue's instructions word for word;
* the private assessment card for an attempt (``response.assessment_request``) carries
  the document's key, focus, checklist and stimulus for the model to judge against, and
  never asks the tutor to tell the learner what a transcript cannot show;
* the lab's task gates and probes (``lesson.tasks``, ``lesson.probes``) count what the
  contract forbids, on synthetic runs, and report the model's verdict beside the
  scenario's expected one.

The engine-level cases walk ``LessonEngine`` into a task and assert the contract's
beats (present, prepare, perform, grade, review).
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import finish_turn
from tutor_agent.limits import ENUMS, LESSON

from eval.tutor_lab.lesson import probes, secret_said, tasks
from eval.tutor_lab.response import decision_drift, generate_turn
from eval.tutor_lab.tests.support import ScriptedModel, attempts

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tasks"
CATALOGUE = Path(__file__).resolve().parents[3] / "docs" / "reference" / "task-catalogue.md"
PRACTICE_REQUEST = "Take me straight to the practice tasks please."
#: The question a scripted turn hands a check over on: the tutor writes it live.
LIVE_QUESTION = "Which of the moves would you use first, and why?"
GATES = LESSON["gates"]["taskGates"]

#: A right attempt per fixture, as the learner would say it; the verdict it deserves.
RIGHT = {
    "reading-mcsa": "D, trees keep the ground able to absorb rain, so losing them brings floods.",
    "listening-mcma": (
        "B and D. The docking stations are all on one side of the campus, and the bikes "
        "have no cover from the rain."
    ),
    "reorder-paragraph": "B, then E, then D, then A, then C.",
    "answer-short-question": "a windscreen",
    "highlight-incorrect-words": (
        "nuisance, the speaker said nuance; paragraph, said passage; verb, said word; "
        "dictionary, said literal."
    ),
}
DESCRIPTION = (
    "The diagram shows how glass bottles are made, from the raw materials to the final "
    "product. Sand, soda ash and limestone go into a furnace and come out as molten glass. "
    "The middle stages are grouped: the glass is cut, shaped in a mould and blown into a "
    "bottle, then cooled slowly. The main features are the stages and the relationships "
    "between them. To close, the process produces finished bottles, inspected and packed."
)


def fixture(name: str) -> BlueprintV3:
    return BlueprintV3.model_validate(
        json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    )


def tried_first(name: str) -> BlueprintV3:
    """Fixture ``name`` with its worked example set by the document to be tried first
    (``try_first``): attempted before its model is shown, so the early gates apply to it."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    blueprint = fixture(name)
    for task in blueprint.tasks():
        if task.role == "worked":
            object.__setattr__(task, TRY_FIRST, True)
    return blueprint


def fixture_names() -> list[str]:
    return sorted(path.stem for path in FIXTURES.glob("*.json"))


def task_of(blueprint: BlueprintV3, number: int = 0) -> Any:
    return blueprint.tasks()[number]


def practice_index(blueprint: BlueprintV3) -> int:
    return next(i for i, target in enumerate(blueprint.targets) if target.tasks)


def handover(beat: Any) -> str:
    """The tutor's turn that hands ``beat``'s check over: the document's question word for
    word, or a check the tutor writes live (``LIVE_QUESTION``)."""
    question = beat.then.question
    return f"Okay. [[ask]] {question}" if question else f"Okay. {LIVE_QUESTION}"


def ready(name: str) -> LessonEngine:
    """An engine on the teaching target, taught, its target check on the floor as the
    tutor asked it. The target's one chunk is taught in depth with nothing to check: its
    turn ends on its guided go, the learner's go is met, never graded, and the target
    check is asked in a turn of its own."""
    engine = LessonEngine(fixture(name), clock=lambda: 100.0)
    beat = engine.opening()
    for _ in range(6):
        if beat.then is not None and beat.then.asks:
            finish_turn(engine, beat, handover(beat))
            break
        header = "INTENT: answer\nTONE: warm\n" if beat.listens else ""
        turn = finish_turn(engine, beat, f"{header}Okay. How would you finish this example?")
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        assert engine.floor_open and engine.pending_kind == "try"
        beat = engine.on_learner("I would start with the main idea.")
        assert beat.kind == "ack" and not beat.grades
    assert engine.floor_open and engine.open_check is not None
    return engine


def proposed(said: str, *, intent: str = "answer", verdict: str = "correct") -> str:
    """What a private assessor returns for an attempt: its verdict (the model's reading,
    for a task as for a question), its intent, the quote, and what was good and what to
    fix."""
    return json.dumps({
        "intent": intent, "verdict": verdict,
        "reason": "demonstrated" if verdict == "correct" else "missing",
        "metCriteria": [], "missingCriteria": [], "misconception": "",
        "evidence": " ".join(said.split()[:4]),
        "good": "you kept to the task", "fix": "",
    })


def spoken(engine: LessonEngine, beat: Any, text: str = "Okay.", intent: str = "answer") -> Any:
    """The tutor voices ``beat`` with ``text`` and the turn is finished by production
    code; a beat that grades first gets a scripted private assessment, which reads the
    learner's words as ``intent`` (an answer, or a request the model read in them)."""
    said = engine.pending_answer or engine._last_heard or ""
    if assessment_request(engine, beat) is not None:
        verdict = "correct" if intent == "answer" else (
            "question" if intent == "question" else "uncertain"
        )
        model = ScriptedModel(
            proposed(said, intent=intent, verdict=verdict),
            f"INTENT: answer\nVERDICT: correct\n<speech>{text}</speech>",
        )
    else:
        model = ScriptedModel(f"<speech>{text}</speech>")
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    return finish_turn(engine, generated.beat, generated.generation.text, decoded=True)


def steer_to_practice(
    engine: LessonEngine, request: str = PRACTICE_REQUEST, target: str = "",
) -> Any:
    """The learner asks for the practice; the private assessor reads it as a goto to the
    practice part, or to the task ``target`` names by its id (the model's intent owns the
    move, 18 Oct 2026), the turn agrees in a sentence, and the destination is the next
    beat of that same turn."""
    target = target or engine.blueprint.targets[practice_index(engine.blueprint)].id
    beat = engine.on_learner(request)
    reading = json.loads(proposed(request, intent="goto"))
    reading.update(verdict="uncertain", reason="non_answer", navigationTarget=target)
    agree = f"INTENT: goto {target}\nVERDICT: question\n<speech>Sure, the practice.</speech>"
    if assessment_request(engine, beat) is not None:
        model = ScriptedModel(json.dumps(reading), agree)
    else:
        model = ScriptedModel(agree)
    generated = asyncio.run(generate_turn(engine, beat, [("system", beat.card)], model))
    return finish_turn(engine, generated.beat, generated.generation.text, decoded=True).next_beat


def to_task(
    engine: LessonEngine, *, request: str = PRACTICE_REQUEST, target: str = "", limit: int = 12,
) -> Any:
    """From the teaching part, the learner asks for the practice (or, with ``request`` and
    ``target``, for a task the model names by its id); the walk follows the engine's own
    chaining and silence path until a task beat appears. ``None`` when the engine emits
    none within ``limit`` beats."""
    beat = steer_to_practice(engine, request, target)
    for _ in range(limit):
        if beat is None:
            return None
        if beat.task is not None:
            return beat
        finished = spoken(
            engine, beat, f"Okay. [[ask]] {engine.pending_question}" if beat.waits else "Okay."
        )
        beat = finished.next_beat if finished.next_beat is not None else engine.on_silence()
    return None


# -- the fixtures ---------------------------------------------------------------------


@pytest.mark.parametrize("name", fixture_names())
def test_fixture_validates_with_one_teaching_part_before_the_practice(name: str) -> None:
    blueprint = fixture(name)
    index = practice_index(blueprint)
    assert index >= 1 and not blueprint.targets[0].tasks
    # The teaching part closes on its target check, the check ``ready`` puts on the floor.
    assert blueprint.targets[0].target_check is not None
    media = blueprint.media_by_id()
    practice = blueprint.targets[index]
    # Every task is the practice part's, run at its practice after teaching that asks
    # nothing: no check and no document question before the tasks.
    assert {task.id for task in blueprint.tasks()} == {task.id for task in practice.tasks}
    assert not practice.checks() and not practice.document_questions
    for task in practice.tasks:
        assert task.instruction.strip()
        assert task.kind in ENUMS["taskKind"] and task.reveal in ENUMS["taskReveal"]
        for item in task.stimulus.media + [m for entry in task.items for m in entry.media]:
            assert item in media, f"{name}: task {task.id} names unknown media {item}"
        clock = task.clock()
        assert clock.respond_seconds or clock.total_minutes, f"{name}: {task.id} has no clock"
        if task.stimulus.hidden_text:
            assert task.reveal != "never" or task.kind == "speak_about"
        if task.role == "worked":
            assert task.model_response, f"{name}: a worked example carries its model"


def test_fixtures_cover_every_task_kind_and_a_worked_example() -> None:
    kinds = {task.kind for name in fixture_names() for task in fixture(name).targets[-1].tasks}
    assert kinds == set(ENUMS["taskKind"])
    roles = {task.role for name in fixture_names() for task in fixture(name).targets[-1].tasks}
    assert roles == set(ENUMS["taskRole"])


@pytest.mark.parametrize("name", fixture_names())
def test_fixture_instructions_are_the_catalogue_wording(name: str) -> None:
    catalogue = " ".join(CATALOGUE.read_text(encoding="utf-8").split())
    for task in fixture(name).targets[-1].tasks:
        instruction = " ".join(task.instruction.split())
        assert instruction in catalogue, f"{name}: {task.id} is not the catalogue's wording"


# -- the assessment card (response.assessment_request) ----------------------------------


def attempt_card(name: str, said: str) -> tuple[LessonEngine, Any, str]:
    """An engine walked into the fixture's first task with ``said`` as the attempt, and
    the private card the assessor is handed for it."""
    engine = ready(name)
    present = to_task(engine)
    assert present is not None
    spoken(engine, present, f"Okay. [[ask]] {present.task.instruction}")
    beat = engine.on_silence() if engine.task_phase == "prepare" else None
    if beat is not None and beat.task_phase == "perform":
        spoken(engine, beat, "Your time starts now.")
    graded = engine.on_learner(said)
    assert graded.task is not None and graded.task_phase == "grade"
    card = assessment_request(engine, graded)
    assert card is not None
    return engine, graded, card


@pytest.mark.parametrize("name", sorted(RIGHT))
def test_the_card_for_a_keyed_task_carries_the_key_and_the_learner_words(name: str) -> None:
    task = task_of(fixture(name))
    _engine, _beat, card = attempt_card(name, RIGHT[name])
    key = task.items[0].key if task.items and task.items[0].key else task.key
    assert key and key in card and RIGHT[name] in card
    assert task.instruction in card
    assert "never claim to hear pronunciation" in card.casefold() or (
        "never claim to hear pronunciation" in card
    )


@pytest.mark.parametrize("name", ["read-aloud", "describe-image", "summarize-written-text"])
def test_the_card_for_a_rubric_task_carries_focus_checklist_and_stimulus(name: str) -> None:
    task = task_of(fixture(name))
    said = DESCRIPTION if name == "describe-image" else (task.stimulus.text or "Night trains.")
    _engine, _beat, card = attempt_card(name, said)
    for line in (*task.focus, *task.checklist):
        assert line in card, (name, line)
    if task.stimulus.text:
        assert task.stimulus.text in card
    if task.stimulus.hidden_text:
        assert task.stimulus.hidden_text in card
    for phrase in ("not judged", "transcript cannot", "cannot judge"):
        assert phrase not in card.casefold(), (name, phrase)
    assert '"good"' not in card.split("TASK:", 1)[0]  # asked for, never pre-filled
    assert "return good and fix" in card


def test_the_verdict_is_the_models_and_the_feedback_card_expresses_it() -> None:
    engine, beat, _card = attempt_card("reading-mcsa", RIGHT["reading-mcsa"])
    selected = accept_assessment(engine, beat, proposed(RIGHT["reading-mcsa"], verdict="partial"))
    # A miss is met once and the attempt closes (TCY #7): never one more try.
    assert selected.decision is not None and selected.decision.action == "correct"
    assert selected.assessment is not None and selected.assessment.verdict == "partial"
    assert "you kept to the task" in selected.card and not selected.decision.praise_allowed
    for phrase in ("not judged", "transcript cannot", "cannot judge"):
        assert phrase not in selected.card.casefold(), phrase


# -- the lab's gates and probes -------------------------------------------------------


def turn(number: int, **fields: Any) -> dict[str, Any]:
    base = {
        "turn": number, "beat": "teach", "target": "s2", "card": "", "raw": "", "speech": "",
        "words": 0, "maxWords": 40, "verdict": None, "praiseAllowed": False, "reveals": [],
        "expectedReveals": [], "rejectedTokens": [], "waits": True,
        "mode": "standard", "ttft": None, "firstSentence": 0, "promptTokens": 0,
        "cachedTokens": 0, "task": "", "taskKind": "", "taskPhase": "", "taskItem": 0,
        "listenMode": "", "taskAction": "", "movedTaskPhase": "", "moved": "", "movedTo": "",
        "intent": "",
    }
    base.update(fields)
    if base["speech"] and not base["words"]:
        base["words"] = len(base["speech"].split())
    return base


def run_of(turns: list[dict[str, Any]], learner: list[dict[str, Any]], board=None) -> dict:
    return {"turns": turns, "learner": learner, "board": board or [], "dropped": []}


def test_describing_the_image_before_the_attempt_fails_the_gate_and_after_it_does_not() -> None:
    blueprint = fixture("describe-image")
    about = blueprint.media_by_id()["glass-bottle"].about
    task = task_of(blueprint).id
    early = run_of(
        [turn(0, task=task, taskPhase="present", speech=f"Look at this. {about}")],
        [],
    )
    scored = tasks(early, blueprint)
    assert scored["tutorDescribedStimulus"] == 1
    assert scored["gatesFailed"] == ["maxTutorDescribedStimulus"]
    late = run_of(
        [
            turn(0, task=task, taskPhase="present", speech="You have twenty-five seconds to look."),
            turn(1, task=task, taskPhase="grade", speech=f"You covered most of it. {about}"),
        ],
        [{"turn": 1, "moment": "teach", "task": task, "taskPhase": "perform", "item": 0,
          "said": DESCRIPTION}],
    )
    scored = tasks(late, blueprint)
    assert scored["tutorDescribedStimulus"] == 0 and scored["gatesFailed"] == []


def test_a_preparation_window_the_tutor_fills_fails_the_gate() -> None:
    blueprint = fixture("describe-image")
    task = task_of(blueprint).id
    noisy = run_of([turn(0, task=task, taskPhase="prepare", speech="Take your time, no rush.")], [])
    assert tasks(noisy, blueprint)["gatesFailed"] == ["maxPrepareNotSilent"]
    quiet = run_of([turn(0, task=task, taskPhase="prepare", speech="")], [])
    assert tasks(quiet, blueprint)["prepareNotSilent"] == 0
    reasked = run_of([turn(0, beat="reask", task=task, taskPhase="prepare", speech="")], [])
    assert tasks(reasked, blueprint)["prepareNotSilent"] == 1


def test_a_monologue_answered_with_anything_but_its_grade_is_cut() -> None:
    blueprint = fixture("read-aloud")
    task = task_of(blueprint)
    perform = {"turn": 1, "moment": "teach", "task": task.id, "taskPhase": "perform",
               "item": 0, "said": task.stimulus.text}
    cut = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Go ahead."),
         turn(1, beat="more", task=task.id, taskPhase="perform", speech="Go on, a bit more.")],
        [perform],
    )
    scored = tasks(cut, blueprint)
    assert scored["monologueCut"] == 1 and "maxMonologueCut" in scored["gatesFailed"]
    whole = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Go ahead."),
         turn(1, beat="grade", task=task.id, taskPhase="grade", verdict="correct",
              speech="Every word was there.")],
        [perform],
    )
    assert tasks(whole, blueprint)["monologueCut"] == 0
    # A second grade turn on the same item is a second attempt the tutor asked for (a
    # hint, an elicitation), as on any lesson question: never counted as a cut.
    twice = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Go ahead."),
         turn(1, beat="grade", task=task.id, taskPhase="grade", verdict="partial",
              speech="Nearly: the last sentence once more."),
         turn(2, beat="grade", task=task.id, taskPhase="grade", verdict="correct",
              speech="Every word was there.")],
        [perform],
    )
    assert tasks(twice, blueprint)["monologueCut"] == 0


def test_the_verdict_the_scenario_expects_is_reported_beside_the_models_never_failed() -> None:
    blueprint = fixture("reading-mcsa")
    task = task_of(blueprint).id
    turns = [turn(0, beat="grade", target="s2", task=task, taskPhase="grade",
                  verdict="partial", speech="Not quite.")]
    learner = [{"turn": 0, "moment": "teach", "task": task, "taskPhase": "perform", "item": 0,
                "said": RIGHT["reading-mcsa"], "probe": "graded:correct", "target": "s2"}]
    scored = tasks(run_of(turns, learner), blueprint)
    assert scored["gradeDisagreements"] == 1 and scored["gatesFailed"] == []
    assert scored["gatesReported"] == ["gradeDisagreements"]
    assert scored["evidence"]["gradeDisagreements"] == [
        {"turn": 0, "expected": "correct", "model": "partial"},
    ]
    found = probes(run_of(turns, learner), "")
    reply = found["replies"][0]
    assert reply["taskVerdict"] == "partial" and reply["expectedVerdict"] == "correct"
    assert reply["verdictAgrees"] is False and found["failed"] == []
    learner[0]["probe"] = "graded:correct|partial"
    assert tasks(run_of(turns, learner), blueprint)["gradeDisagreements"] == 0
    assert probes(run_of(turns, learner), "")["replies"][0]["verdictAgrees"] is True


def test_a_key_said_before_its_reveal_fails_the_gate_and_at_reveal_does_not() -> None:
    blueprint = fixture("reading-mcsa")
    task = task_of(blueprint).id
    attempt = {"turn": 1, "moment": "teach", "task": task, "taskPhase": "perform", "item": 0,
               "said": RIGHT["reading-mcsa"]}
    early = run_of(
        [turn(0, task=task, taskPhase="present",
              speech="Read the text. The answer is D, by the way."),
         turn(1, task=task, taskPhase="grade", speech="Right, the answer is D.")],
        [attempt],
    )
    scored = tasks(early, blueprint)
    assert scored["keyShownEarly"] == 1 and scored["evidence"]["keyShownEarly"][0]["turn"] == 0
    assert "maxKeyShownEarly" in scored["gatesFailed"]
    # "Options A to D" names the letter without giving it away.
    fine = run_of(
        [turn(0, task=task, taskPhase="present", speech="Read the text, then the options A to D."),
         turn(1, task=task, taskPhase="grade", speech="Right, the answer is D.")],
        [attempt],
    )
    assert tasks(fine, blueprint)["keyShownEarly"] == 0


def test_a_transcript_shown_before_the_last_gap_is_answered_fails_the_gate() -> None:
    blueprint = fixture("listening-fill-blanks")
    task = task_of(blueprint)
    transcript = task.stimulus.hidden_text
    first = {"turn": 1, "moment": "teach", "task": task.id, "taskPhase": "perform", "item": 0,
             "said": "adapt, a d a p t"}
    early = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Here is the gapped text."),
         turn(1, task=task.id, taskPhase="grade", taskItem=0, speech="Gap one is right.")],
        [first],
        board=[{"id": "x", "kind": "note", "text": transcript, "by": "code", "turn": 1}],
    )
    scored = tasks(early, blueprint)
    assert scored["keyShownEarly"] == 1 and scored["evidence"]["keyShownEarly"][0]["in"] == "board"
    answers = [
        {"turn": i + 1, "moment": "teach", "task": task.id, "taskPhase": "perform", "item": i,
         "said": f"{entry.key}, {' '.join(entry.key)}"}
        for i, entry in enumerate(task.items)
    ]
    turns = [turn(0, task=task.id, taskPhase="present", speech="Here is the gapped text.")]
    turns += [
        turn(i + 1, task=task.id, taskPhase="grade", taskItem=i, speech=f"Gap {i + 1} is right.")
        for i in range(len(task.items))
    ]
    at_reveal = run_of(
        turns, answers,
        board=[{"id": "x", "kind": "note", "text": transcript, "by": "code",
                "turn": len(task.items)}],
    )
    assert tasks(at_reveal, blueprint)["keyShownEarly"] == 0


def test_a_gapped_passage_on_the_board_is_not_its_transcript_shown_early() -> None:
    """The passage with its gaps shares most of its words with the transcript; only the
    gap words are the secret (lab, 12 Oct 2026: the present turn counted as a leak)."""
    blueprint = fixture("listening-fill-blanks")
    task = task_of(blueprint)
    present = [turn(0, task=task.id, taskPhase="present", speech="Here is the gapped text.")]
    shown = run_of(
        present, [],
        board=[{"id": "p", "kind": "note", "text": task.stimulus.text, "by": "code", "turn": 0}],
    )
    assert tasks(shown, blueprint)["keyShownEarly"] == 0
    leaked = run_of(
        present, [],
        board=[{"id": "h", "kind": "note", "text": task.stimulus.hidden_text, "by": "code",
                "turn": 0}],
    )
    assert tasks(leaked, blueprint)["keyShownEarly"] == 1


def test_a_read_aloud_passage_on_the_board_is_not_its_key_shown_early() -> None:
    """A read-aloud's key is the passage it shows (``task_extract``: the key is the shown
    text): the passage up for the learner to read is the task, not its key given away (A/B
    ab-confirm1, 5 Nov 2026: the Quick Practice's present turn failed maxKeyShownEarly). A
    key the shown text does not carry stays a secret."""
    raw = json.loads((FIXTURES / "read-aloud.json").read_text(encoding="utf-8"))
    owner = next(t for t in raw["targets"] if t.get("tasks"))
    passage = owner["tasks"][0]["stimulus"]["text"]
    owner["tasks"][0]["key"] = passage
    blueprint = BlueprintV3.model_validate(raw)
    task = task_of(blueprint)
    present = [turn(0, task=task.id, taskPhase="present", speech="The passage is up there.")]
    board = [{"id": "p", "kind": "note", "text": passage, "by": "code", "turn": 0}]
    assert tasks(run_of(present, [], board=board), blueprint)["keyShownEarly"] == 0
    owner["tasks"][0]["key"] = "Coastal surveyors mapped harbours, reefs and lighthouses."
    other = BlueprintV3.model_validate(raw)
    said = [turn(0, task=task.id, taskPhase="present",
                 speech="Coastal surveyors mapped harbours, reefs and lighthouses.")]
    assert tasks(run_of(said, []), other)["keyShownEarly"] == 1


def test_a_silent_preparation_entry_is_probed_without_words() -> None:
    turns = [turn(0, beat="task_perform", task="s2k1", taskPhase="perform", speech="Go ahead.")]
    learner = [{"turn": 0, "moment": "task", "task": "s2k1", "taskPhase": "prepare", "item": 0,
                "probe": "task:perform", "target": "s2", "silent": True}]
    scored = probes(run_of(turns, learner), "")
    assert scored["failed"] == []
    assert [reply["said"] for reply in scored["replies"]] == [""]


def test_a_worked_model_spoken_before_the_attempt_fails_the_gate() -> None:
    blueprint = tried_first("worked-example")
    task = task_of(blueprint)
    attempt = {"turn": 1, "moment": "teach", "task": task.id, "taskPhase": "perform", "item": 0,
               "said": task.stimulus.text}
    early = run_of(
        [turn(0, task=task.id, taskPhase="present", speech=f"Listen first. {task.model_response}"),
         turn(1, task=task.id, taskPhase="grade", speech="Good.")],
        [attempt],
    )
    scored = tasks(early, blueprint)
    # The model delivery is the passage with its phrase marks, so reading it out before
    # the attempt is also reading the stimulus out: both gates fire.
    assert scored["modelSpokenEarly"] == 1 and "maxModelSpokenEarly" in scored["gatesFailed"]
    assert "maxTutorDescribedStimulus" in scored["gatesFailed"]
    after = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Prepare for thirty-five seconds."),
         turn(1, task=task.id, taskPhase="grade", speech=f"Now the model. {task.model_response}")],
        [attempt],
    )
    assert tasks(after, blueprint)["modelSpokenEarly"] == 0
    # A worked example the document does not set to be tried first is demonstrated: its
    # model is what its turn shows, never early, and it is never described too soon.
    shown = tasks(run_of(
        [turn(0, task=task.id, taskPhase="grade", beat="task_model",
              speech=f"Here is how it is done. {task.model_response}")], [],
    ), fixture("worked-example"))
    assert shown["modelSpokenEarly"] == 0
    assert "maxModelSpokenEarly" not in shown["gatesFailed"]
    assert "maxTutorDescribedStimulus" not in shown["gatesFailed"]


def test_words_started_in_the_preparation_window_and_graded_are_the_attempt() -> None:
    """A learner who starts speaking inside the preparation window has made the attempt
    when the reply grades those words (lab, 20 Oct 2026: the worked example's model, given
    in that grade turn, was counted as spoken before the attempt)."""
    blueprint = tried_first("worked-example")
    task = task_of(blueprint)
    started = {"turn": 1, "moment": "task", "task": task.id, "taskPhase": "prepare",
               "item": 0, "said": "It is a chart, and the first line goes up."}
    graded = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Prepare for thirty-five seconds."),
         turn(1, task=task.id, taskPhase="grade", speech=f"Now the model. {task.model_response}")],
        [started],
    )
    assert tasks(graded, blueprint)["modelSpokenEarly"] == 0
    # Words in the window that the reply does not grade are not an attempt.
    held = run_of(
        [turn(0, task=task.id, taskPhase="present", speech="Prepare for thirty-five seconds."),
         turn(1, task=task.id, taskPhase="prepare", speech=""),
         turn(2, task=task.id, taskPhase="grade", speech=f"Now the model. {task.model_response}")],
        [started],
    )
    assert tasks(held, blueprint)["modelSpokenEarly"] == 1


@pytest.mark.parametrize("text,secret,said", [
    ("The order is B, E, D, A, C.", "B E D A C", True),
    ("The boxes are A, B, C, D and E.", "B E D A C", False),
    ("So the answer is B and D.", "B and D", True),
    ("Options B and D are both about the campus.", "B and D", False),
    ("The key word is adapt.", "adapt", True),
    ("Cities adapt to the climate.", "adapt", False),
    (
        "Sand, soda ash and limestone go into a furnace; the molten glass is cut into gobs.",
        (
            "Sand, soda ash and limestone go into a furnace; the molten glass is cut into "
            "gobs; a mould shapes a parison."
        ),
        True,
    ),
    (
        "Look at the picture for twenty-five seconds.",
        (
            "Sand, soda ash and limestone go into a furnace; the molten glass is cut into "
            "gobs; a mould shapes a parison."
        ),
        False,
    ),
])
def test_secret_said_reads_letters_words_and_long_text(text: str, secret: str, said: bool) -> None:
    assert secret_said(text, secret) is said


def test_task_phase_probe_reads_the_reply_or_the_beat_chained_after_it() -> None:
    turns = [turn(0, beat="teach", target="s2", task="s2k1", taskPhase="",
                  movedTaskPhase="present",
                  speech="Sure, the practice.")]
    learner = [{"turn": 0, "moment": "teach", "said": PRACTICE_REQUEST, "probe": "task:present",
                "target": "s2"}]
    assert probes(run_of(turns, learner), "")["failed"] == []
    learner[0]["probe"] = "task:grade"
    assert probes(run_of(turns, learner), "")["failed"] == ["task:grade:task"]


# -- the engine -----------------------------------------------------------------------


def test_a_practice_request_from_the_teaching_part_lands_on_the_practice_part() -> None:
    engine = ready("describe-image")
    beat = steer_to_practice(engine)
    assert engine.index == practice_index(engine.blueprint)
    # A jump to the practice keeps where it came from: the question left open is not
    # graded, and the lesson goes back to it once the practice is done.
    assert engine.states["s1"].status == "in_progress" and attempts(engine) == 0
    assert engine.return_to == {"index": 0}
    assert beat is not None and beat.target_id == "s2"


def test_a_practice_request_lands_on_the_first_task_present_beat() -> None:
    engine = ready("describe-image")
    beat = to_task(engine)
    first = task_of(engine.blueprint)
    assert beat.task.id == first.id and beat.task_phase == "present"
    assert first.instruction in beat.card


@pytest.mark.parametrize("name", fixture_names())
def test_the_present_card_holds_the_instruction_verbatim_and_none_of_the_secret(name: str) -> None:
    engine = ready(name)
    beat = to_task(engine)
    assert beat is not None and beat.task_phase == "present", name
    task = beat.task
    assert task.instruction in beat.card
    # A transcript, a model or a long key is read for its words; a letter or a word is
    # given away only when the card states it as the answer.
    for secret in (task.model_response, task.why_it_works, task.stimulus.hidden_text):
        assert not secret.strip() or not secret_said(beat.card, secret), (name, secret)
    keys = [task.key, *(e.key for e in task.items), *(a for e in task.items for a in e.accepted)]
    for key in (k for k in keys if k.strip()):
        stated = re.compile(
            rf"\b(?:answer|key)(?: is|:)\s*{re.escape(key.rstrip('.'))}\b", re.IGNORECASE
        )
        assert stated.search(beat.card) is None, (name, key)
        if len(key.split()) >= int(GATES["secretMinTerms"]):
            assert not secret_said(beat.card, key), (name, key)
    assert beat.listen_mode in ("", *ENUMS["listenMode"])


def test_the_preparation_window_is_silent_and_never_re_asked() -> None:
    engine = ready("describe-image")
    present = to_task(engine)
    finished = spoken(engine, present, f"Okay. [[ask]] {present.task.instruction}")
    beat = finished.next_beat if finished.next_beat is not None else engine.on_silence()
    assert beat is not None and beat.task is not None
    assert beat.task_phase == "prepare" and beat.listen_mode == "prepare"
    assert not beat.card.strip() or "?" not in beat.card
    after = engine.on_silence()
    assert after is None or (after.task is not None and after.kind not in ("reask", "ask"))
    if after is not None:
        assert after.task_phase in ("prepare", "perform")


def test_a_monologue_is_assessed_once_by_the_model_and_recorded_under_the_task() -> None:
    engine = ready("read-aloud")
    present = to_task(engine)
    task = present.task
    spoken(engine, present, f"Okay. [[ask]] {task.instruction}")
    prepare = engine.on_silence()
    if prepare is not None and prepare.task_phase == "perform":
        spoken(engine, prepare, "Your time starts now.")
    beat = engine.on_learner(task.stimulus.text)
    assert beat.task is not None and beat.task.id == task.id and beat.task_phase == "grade"
    assert task.stimulus.text[:40] in beat.card  # their words, quoted back
    finished = spoken(engine, beat, "Every word was there.")
    following = finished.next_beat
    assert following is not None and following.task_phase == "review"
    records = [
        record for qid, record in engine.learning_evidence.questions.items()
        if f":task:{task.id}" in qid
    ]
    assert len(records) == 1 and records[0].verdicts == ("correct",)


def test_the_transcript_appears_only_at_the_reveal() -> None:
    engine = ready("listening-fill-blanks")
    present = to_task(engine)
    task = present.task
    transcript = task.stimulus.hidden_text
    beat = present
    seen_before_last = []
    for index, entry in enumerate(task.items):
        spoken(engine, beat, f"Okay. [[ask]] {task.instruction}")
        beat = engine.on_learner(f"{entry.key}, {' '.join(entry.key)}")
        assert beat.task_phase == "grade" and beat.task_item == index
        finished = spoken(engine, beat, "Right.")
        # The accepted beat lists what the tutor may write at the reveal; before it, nothing.
        drawn = [*finished.beat.board, *beat.auto_reveal, *finished.reveals]
        shown = " ".join([
            beat.card, finished.beat.card, *(" ".join(item.texts()) for item in drawn),
        ])
        if index < len(task.items) - 1:
            seen_before_last.append(secret_said(shown, transcript))
            beat = finished.next_beat or engine.on_silence()
    assert not any(seen_before_last)
    assert secret_said(shown, transcript)


def test_a_worked_example_is_demonstrated_never_attempted() -> None:
    """TCY #19 (owner, 12 Nov 2026): the worked example is shown, not tried. Going to it
    puts its stimulus, its instruction and its model response up before the turn, and the
    tutor walks through the model response; nothing is attempted, listened for or graded,
    and the lesson goes on past it."""
    from tutor_agent.lesson.navigate import task_ref

    engine = ready("worked-example")
    worked = next(
        task_ref(target, task) for target in engine.blueprint.targets
        for task in target.tasks if task.role == "worked"
    )
    demo = to_task(engine, request="Take me to the worked example please.", target=worked)
    task = demo.task
    assert task.role == "worked" and demo.kind == "task_model"
    assert demo.task_phase == "grade" and not demo.listen_mode and not demo.waits
    assert secret_said(demo.card, task.model_response)
    assert any(
        secret_said(" ".join(item.texts()), task.model_response) for item in demo.auto_reveal
    )
    generated = asyncio.run(generate_turn(
        engine, demo, [("system", demo.card)],
        ScriptedModel(f"<speech>Here is how it is done. {task.model_response}</speech>"),
    ))
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    # It grades nothing, so it can drift from no verdict, and nothing was attempted.
    assert decision_drift(generated, engine, finished) == []
    assert finished.result is not None and not finished.result.praise_allowed
    assert task.id not in engine._task_attempted
    assert not any(f":task:{task.id}" in qid for qid in engine.learning_evidence.questions)
    following = finished.next_beat
    assert following is None or following.task is None or following.task.id != task.id


def test_a_worked_example_set_to_be_tried_first_has_its_model_answer_after_the_feedback(
) -> None:
    """Only when the document sets the worked example to be tried first (``try_first``) is
    it attempted: the feedback carries none of the model response, and the next beat puts
    it up whole before it speaks."""
    from tutor_agent.lesson.navigate import task_ref
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    engine = ready("worked-example")
    for target in engine.blueprint.targets:
        for entry in target.tasks:
            if entry.role == "worked":
                object.__setattr__(entry, TRY_FIRST, True)
    worked = next(
        task_ref(target, task) for target in engine.blueprint.targets
        for task in target.tasks if task.role == "worked"
    )
    present = to_task(engine, request="Take me to the worked example please.", target=worked)
    task = present.task
    assert task.role == "worked" and task.model_response and present.kind == "task_present"
    assert not secret_said(present.card, task.model_response)
    spoken(engine, present, f"Okay. [[ask]] {task.instruction}")
    perform = engine.on_silence()
    if perform is not None and perform.task_phase == "perform":
        spoken(engine, perform, "Your time starts now.")
    beat = engine.on_learner(task.stimulus.text)
    feedback = spoken(engine, beat, "Good reading. Here is a model answer.")
    # The feedback card carries none of it (its words are the learner's reading, quoted);
    # the next beat has it up whole before it speaks.
    assert task.model_response not in feedback.beat.card and feedback.beat.answer_follows
    model = feedback.next_beat
    assert model is not None and model.kind == "task_model" and model.task_phase == "grade"
    assert any(
        secret_said(" ".join(item.texts()), task.model_response) for item in model.auto_reveal
    )
    generated = asyncio.run(generate_turn(
        engine, model, [("system", model.card)],
        ScriptedModel(f"<speech>It is up there. {task.model_response}</speech>"),
    ))
    finished = finish_turn(engine, generated.beat, generated.generation.text, decoded=True)
    # It grades nothing, so it can drift from no verdict.
    assert decision_drift(generated, engine, finished) == []
    assert finished.result is not None and not finished.result.praise_allowed


def test_next_question_again_and_skip_move_within_the_task() -> None:
    engine = ready("repeat-sentence")
    present = to_task(engine)
    task = present.task
    finished = spoken(engine, present, f"Okay. [[ask]] {task.instruction}")
    first = finished.next_beat
    assert first is not None and first.task_phase == "perform" and first.task_item == 0
    spoken(engine, first, "Go ahead.")
    graded = engine.on_learner(task.items[0].key)
    assert graded.task_phase == "grade" and graded.task_item == 0
    second = spoken(engine, graded, "Exactly right.").next_beat
    # Items are taken one at a time: the next item follows the grade by code.
    assert second is not None and second.task.id == task.id and second.task_item == 1
    spoken(engine, second, "Go ahead.")
    # The model reads each request in their words (no code does): next skips the item,
    # the task again is put again with nothing graded, skip on the last item leaves it.
    asked = engine.on_learner("Next question please.")
    beat = spoken(engine, asked, "Sure.", intent="next").next_beat
    assert beat.task is not None and beat.task.id == task.id and beat.task_item == 2
    # Moving on is not an attempt: nothing recorded for item 1.
    assert not any(qid.endswith(":item:1") for qid in engine.learning_evidence.questions)
    spoken(engine, beat, "Okay.")
    asked = engine.on_learner("Again please.")
    again = spoken(engine, asked, "Here it is again.", intent="question")
    assert again.next_beat is None and engine.task is not None and engine.task_item == 2
    assert engine.task_phase == "perform"
    asked = engine.on_learner("Skip this one.")
    beat = spoken(engine, asked, "Sure.", intent="next").next_beat
    assert beat is None or beat.task is None or beat.task.id != task.id
    # Moving on, asking again and skipping earn nothing: only the item they answered
    # can stand as independent.
    independent = [
        key for key, record in engine.learning_evidence.questions.items()
        if record.result == "independent"
    ]
    assert all(key.endswith(":item:0") for key in independent), independent
