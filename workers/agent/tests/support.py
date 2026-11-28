"""What the worker tests share: lessons, turns, scripted models and small fakes.

A test module imports what it needs from here, never from another test module. Every
helper is a plain function, constant or class; none is a pytest fixture.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

import aiohttp

from tutor_agent.board_ledger import parse_brain_line
from tutor_agent.config import PROVIDERS
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.prompts import task_clock_line
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.source import from_sources
from tutor_agent.lesson.tone import TONES
from tutor_agent.lesson.turns import finish_turn
from tutor_agent.limits import LESSON
from tutor_agent.speech_markers import Sentence, SpeechMarkerTimeline, letters

# -- a two-target lesson and the learner's turns in it -----------------------------------

ANSWER = "it keeps the rhythm steady and clear for the listener"
HANDS_OVER = "Here is the idea. What do you think?"
#: The mastery question each target of ``blueprint()`` closes on: the document's own.
CHECK = "Why does steady reading score better than fast reading?"
#: The document's instance each target of ``blueprint()`` shows, after its last chunk.
EXAMPLE = "Astronomy is a multifaceted scientific discipline"
#: The slice of the document each chunk of ``blueprint()`` rests on (``chunk.material``).
MATERIAL = (
    "Read at a steady pace, not a fast one: hesitations and restarts break fluency. "
    f"Read this line steadily: {EXAMPLE}."
)


def check_intent(
    ident: str, intent: str, *says: str, kind: str = "apply", uses: str = "",
) -> dict[str, Any]:
    """A check intent as the compiler writes it: what a check written live must verify
    (never the question), its criteria ``<id>.1``, ``<id>.2``... each citing P1."""
    return {
        "id": ident, "intent": intent, "kind": kind, "uses": uses,
        "criteria": [
            {"id": f"{ident}.{n}", "says": text, "cites": ["P1"]}
            for n, text in enumerate(says, start=1)
        ],
    }


def document_question(
    ident: str, prompt: str, expected: str, *, stage: str = "mastery", chunk: str = "",
    accept: list[str] | None = None, criteria: list[str] | None = None, block: str = "P1",
    keyed: bool = True,
) -> dict[str, Any]:
    """The document's own question, asked word for word, with the document's own key (none
    when ``keyed`` is False: it is asked ungraded)."""
    return {
        "id": ident, "blockId": block, "prompt": prompt, "chunk": chunk, "stage": stage,
        "key": {
            "expected": expected, "accept": list(accept or []),
            "criteria": list(criteria or [expected]), "cites": [block],
        } if keyed else None,
    }


def _target(
    sid: str, title: str, chunks: int = 2, *, check: bool = True, example: bool = True,
    document: bool = True, target_check: bool | None = None, **plan: Any,
) -> dict[str, Any]:
    """A learning target in the shape the compiler writes (Blueprint v3): ``chunks`` chunks
    of one point each, taught one a turn (the first point writes a note and a list); the
    last chunk shows the document's example and has its check, written live (``check``);
    the target closes on the document's own question at mastery, keyed (``document``), or
    on its target check written live (``target_check``, which a target with no document
    question has unless it is False). ``plan`` replaces any field."""
    with_target_check = (not document) if target_check is None else target_check
    built: list[dict[str, Any]] = []
    # Each target writes its own notes, as a compiled plan does: a turn heard to its end
    # puts up what it taught and never wrote, so a later target's note is never one up.
    own = "" if sid == "s1" else f" ({title})"
    for n in range(1, chunks + 1):
        chunk: dict[str, Any] = {
            "id": f"{sid}c{n}",
            "points": [{
                "id": f"{sid}c{n}p1",
                "text": f"Idea {n} of {title} in plain words.",
                "cites": ["P1"],
                "board": [
                    {"id": f"{sid}b1", "kind": "note",
                     "text": f"Fluency = steady pace, not speed{own}"},
                    {"id": f"{sid}b2", "kind": "key_points", "title": f"Three things{own}",
                     "lines": ["Content", "Pronunciation", "Fluency"]},
                ] if n == 1 else [],
            }],
            "altAngle": f"Picture {title} as a train that never stops between stations, take {n}.",
            "material": {"blockIds": ["P1"], "text": MATERIAL},
            "examples": [],
            "check": None,
        }
        if n == chunks and example:
            chunk["examples"] = [{
                "id": f"{sid}x1", "kind": "passage", "text": EXAMPLE, "cites": ["P1"],
                "use": "Notice the flow.",
            }]
        if n == chunks and check:
            chunk["check"] = check_intent(
                f"{sid}c{n}k", f"They say what matters most in {title}, on the line shown.",
                "names a steady pace",
            )
        built.append(chunk)
    return {
        "id": sid, "kind": "know",
        "capability": f"Explain why {title} matters",
        "evidence": "Says how steady reading keeps fluency",
        "focus": "meaning", "needs": [], "difficulty": "core", "priority": "core",
        "displayTitle": title, "sourceHeading": title,
        "bridge": "One stumble on test day can cost you marks.",
        "sources": [{"blockId": "P1", "role": "teach"}],
        "chunks": built,
        "targetCheck": check_intent(
            f"{sid}k", f"They explain why {title} matters when they read aloud.",
            "says hesitations or restarts break fluency", kind="explain",
        ) if with_target_check else None,
        "documentQuestions": [document_question(
            f"{sid}q1", CHECK, "Because hesitations and restarts break fluency.",
            accept=["hesitations", "fluency"],
            criteria=["says hesitations or restarts break fluency"],
        )] if document else [],
        "misconceptions": [],
        "tasks": [],
        **plan,
    }


def case_first(target: dict[str, Any]) -> dict[str, Any]:
    """``target`` with its last chunk's check worked on a practice case of its own: that
    chunk opens on its case (case first), so a response goes on to its brief chunks, the
    case and its check in the same turn."""
    check = target["chunks"][-1]["check"]
    case = f"{check['id']}c"
    check["uses"] = case
    check["case"] = {"id": case, "kind": "case", "cites": ["P1"],
                     "text": "A line to read: the train leaves at six in the morning."}
    return target


def feedback_runs_on() -> BlueprintV3:
    """``blueprint()`` with s2 opening on its case: a right answer to s1's last question
    goes straight on, in the same turn, into s2's first chunk and its note."""
    return blueprint(targets=[_target("s1", "Not a race", difficulty="foundation"),
                              case_first(_target("s2", "Thought groups", chunks=3))])


def plan_of(targets: list[dict[str, Any]], *, stated: bool = True, **top: Any) -> BlueprintV3:
    """A Blueprint v3 plan over ``targets``, one section each taught in depth, and one
    stated briefly for each target's chunks that nothing checks: those are said in passing,
    which a chunk's sections decide (``Chunk.said_in_passing``). ``stated`` False: they stay
    in the section taught in depth, each taught whole in a turn of its own (a list on one
    goes up line by line, each with its sentence)."""
    for n, target in enumerate(targets, start=1):
        for chunk in target["chunks"]:
            if stated and chunk.get("check") is None and not chunk.get("checkedBy"):
                for point in chunk["points"]:
                    point["cites"] = [f"P{100 + n}"]
    return BlueprintV3.model_validate({
        "schemaVersion": LESSON["blueprintSchemaVersion"],
        "compilerVersion": LESSON["compilerVersion"],
        "pedagogyVersion": LESSON["pedagogy"]["policyVersion"],
        "sourceDigest": "test",
        "title": "PTE Read Aloud",
        "goal": "Read aloud fluently.",
        "gist": "Today is about reading aloud at a steady pace, because that is what scores.",
        "locale": "en",
        "sections": [
            section
            for n, target in enumerate(targets, start=1)
            for section in (
                {"blockIds": [f"P{n}"], "heading": target.get("displayTitle", ""),
                 "treatment": "in_depth", "reason": "What the lesson teaches.",
                 "targetIds": [target["id"]]},
                {"blockIds": [f"P{100 + n}"], "heading": "",
                 "treatment": "brief", "reason": "Said in passing.",
                 "targetIds": [target["id"]]},
            )
        ],
        "targets": targets,
        **top,
    })


def blueprint(*, optional: bool = False, targets: list[dict[str, Any]] | None = None,
              stated: bool = True, **top: Any) -> BlueprintV3:
    """Two targets, "Not a race" (two chunks) and "Thought groups" (three), each closing
    on the document's question; ``optional`` adds an optional third and a fourth."""
    if targets is None:
        targets = [_target("s1", "Not a race", difficulty="foundation"),
                   _target("s2", "Thought groups", chunks=3)]
        if optional:
            targets.append(_target("s3", "Shadowing", priority="optional",
                                   difficulty="stretch"))
            targets.append(_target("s4", "Your turn"))
    return plan_of(targets, stated=stated, **top)


def judgment(
    engine: LessonEngine, beat: Any, verdict: str = "incorrect", *, intent: str = "answer",
    target: str = "", misconception: str = "", reason: str = "",
) -> str:
    """The private assessor's reading of the learner's answer, as JSON."""
    context = engine.assessment_context(beat)
    return json.dumps({
        "verdict": verdict,
        "reason": reason or ("demonstrated" if verdict == "correct" else "missing"),
        "intent": intent, "navigationTarget": target, "evidence": context["answer"],
        "metCriteria": list(context["criteria"]) if verdict == "correct" else [],
        "missingCriteria": list(context["criteria"]) if verdict != "correct" else [],
        "misconception": misconception,
    })


def unasked(text: str) -> str:
    """``text`` without the ``[[ask]]`` code puts before a live check's hand-over when the
    turn asked no question (``turns.handover_marked``, ``instruction``): the turn's last
    sentence is the check as heard, and the mark is the board's, never speech. A test
    whose subject is not the hand-over may stream a turn that asks nothing."""
    return text.replace("[[ask]] ", "")


def speak(engine: LessonEngine, beat: Any, text: str = HANDS_OVER) -> Any:
    return finish_turn(engine, beat, text)


def answer(
    engine: LessonEngine,
    verdict: str = "correct",
    said: str = ANSWER,
    speech: str = HANDS_OVER,
    intent: str = "answer",
    target: str = "",
) -> tuple[Beat, Any]:
    """The learner answers the open check: it is assessed privately (``verdict``,
    ``intent``), and the tutor speaks the selected feedback."""
    beat = engine.on_learner(said)
    if beat.grades:
        beat = accept_assessment(
            engine, beat, judgment(engine, beat, verdict, intent=intent, target=target),
        )
    header = f"INTENT: {intent}" + (f" {target}" if target else "") + "\n"
    return beat, speak(engine, beat, f"{header}{speech}")


def to_check(engine: LessonEngine, beat: Any = None) -> Any:
    """Speak teaching turns until a check is open; the last turn spoken."""
    beat = beat if beat is not None else engine.opening()
    turn = speak(engine, beat)
    for _ in range(20):
        if engine.floor_open or turn.next_beat is None:
            return turn
        turn = speak(engine, turn.next_beat)
    raise AssertionError("no check was ever asked")


def answer_opening(
    engine: LessonEngine, said: str, *, claims: list[str] | tuple[str, ...] | None = (),
    credits: list[dict[str, str]] | tuple[dict[str, str], ...] = (),
) -> Beat:
    """The learner answers the greeting's question (``open_with``): their answer is read
    privately first, as the session reads it, the reading naming the whole parts they say
    they know (``claims``; None names none, so what they claimed before stands) and the
    criteria their words show or claim (``credits``). Returns the place beat that meets it,
    with the gist and the first move."""
    beat = engine.on_learner(said)
    assert beat.kind == "place" and beat.grades
    assert assessment_request(engine, beat) is not None
    reading: dict[str, Any] = {"credits": list(credits)}
    if claims is not None:
        reading["claims"] = list(claims)
    return accept_assessment(engine, beat, json.dumps(reading))


# -- the same lesson, reshaped -----------------------------------------------------------


def _three() -> BlueprintV3:
    """The fixture's two targets and a third, so there is something to skip and to teach;
    each closes on its target check, written live, not on the document's question."""
    return blueprint(targets=[
        _target("s1", "Not a race", document=False),
        _target("s2", "Thought groups", chunks=3, document=False),
        _target("s3", "Stress the key words", chunks=3, document=False),
    ])


def _theory(sid: str, title: str) -> dict[str, Any]:
    return _target(sid, title, document=False)


def _describe_image_plan(*, practice_title: str = "Worked example and practice") -> BlueprintV3:
    """Nine targets shaped like a Describe Image lesson: target 5 is theory that closes on
    one of the document's own questions; target 9 is the practice, three tasks on a bar
    chart, a process diagram and a map."""
    identify = _target("s5", "Step 1: Identify the topic and image type")
    identify["documentQuestions"] = [document_question(
        "s5q1", "What type of image is this?", "A bar chart", accept=["bar"],
        criteria=["names a bar chart"], block="P5",
    )]
    tasks = [
        {"id": f"T{n}", "kind": "speak_about", "heading": f"Task {n}",
         "instruction": f"Describe the {picture}.", "responseMode": "spoken_monologue",
         "stimulus": {"kind": "image", "media": [media]}}
        for n, (media, picture) in enumerate(
            [("m-bar", "bar chart"), ("m-process", "process diagram"), ("m-map", "map")],
            start=1,
        )
    ]
    practice = _target(
        "s9", practice_title, chunks=1, check=False, example=False, document=False,
        target_check=False, tasks=tasks,
    )
    return blueprint(
        targets=[
            _theory("s1", "What is Describe Image?"),
            _theory("s2", "How the task is scored"),
            _theory("s3", "Timing: 25 seconds to prepare, 40 to speak"),
            _theory("s4", "The template"),
            identify,
            _theory("s6", "Step 2: Describe the main features"),
            _theory("s7", "Step 3: Compare and contrast"),
            _theory("s8", "Step 4: Conclude"),
            practice,
        ],
        title="Describe Image", goal="Describe an image in 40 seconds.",
        media=[
            {"id": "m-bar", "kind": "image", "assetId": "a1", "title": "Bar chart"},
            {"id": "m-process", "kind": "image", "assetId": "a2", "title": "Process diagram"},
            {"id": "m-map", "kind": "image", "assetId": "a3", "title": "Map"},
        ],
    )


def _table_item():
    from tutor_agent.lesson.blueprint import BoardItem

    return BoardItem(
        id="s1b3",
        kind="table",
        title="Who cooks",
        headers=["Mother", "Daughter", "Speciality"],
        rows=[["A", "B", "cooking"], ["C", "D", "baking"]],
    )


# -- the lesson live, over a board that records what it is asked to draw -----------------


async def _record(store: list[str], card: str) -> None:
    store.append(card)


class _Document:
    def __init__(self) -> None:
        self.log: list[str] = []
        self.inks: list[tuple[str, str, Any]] = []

    def start_step(self, segment_id: str) -> None:
        self.log.append(f"step:{segment_id}")

    async def heading(self, title: str) -> None:
        self.log.append(f"heading:{title}")

    async def write(
        self, text: str, marks: Any = None, color: str = "", flow: bool = True
    ) -> None:
        self.log.append(f"note:{text}")
        self.inks.append((text, color, marks or []))

    async def diagram(self, kind: str, marks: Any = None, **spec: Any) -> None:
        # A lesson picture goes up untitled; its name is its alt text.
        self.log.append(f"diagram:{spec.get('title') or spec.get('alt')}")
        self.diagrams = [*getattr(self, "diagrams", []), (kind, spec)]

    async def mark(self, kind: str, phrase: str) -> bool:
        # The tutor's pen on words already up: placed when a line written holds them.
        self.log.append(f"{kind}:{phrase}")
        return any(phrase.casefold() in text.casefold() for text, _ink, _marks in self.inks)


def _live(done: list[int] | None = None, scheduled: list[Any] | None = None,
          plan: BlueprintV3 | None = None) -> Any:
    waits: list[float] = []  # nothing arms a silence timer any more: this stays empty
    lifecycle = SimpleNamespace(current_step=None)
    state = SimpleNamespace(
        speak_in=lambda locale: None,
        paused=False,
        document=_Document(),
        lifecycle=lifecycle,
        plan=SimpleNamespace(units=[]),
    )

    async def complete() -> None:
        if done is not None:
            done.append(1)

    live = LiveLesson(
        plan if plan is not None else blueprint(),
        state=state,
        learner_name="Rakesh",
        session_seconds=None,
        start_reply=lambda card: _record([], card),
        schedule=(scheduled.append if scheduled is not None else (lambda coro: coro.close())),
        session_id="test",
        on_complete=complete,
        known=["drops word endings when reading quickly"],
    )
    return live, state, waits


async def begin(live: Any) -> None:
    """The greeting's question is answered with nothing claimed: the lesson starts from
    its first step (a test shortcut past the placement turn)."""
    await live.start()
    await live.begin(live.engine.opening())


# -- the lesson live with no board, recording the voice tone of each turn ----------------

PRAISE_ONLY = TONES["allowed"]["correct"][0]
GENTLE = TONES["allowed"]["incorrect"][0]


async def _noop(_card: str) -> None:
    return None


def _tone_live(tones: list[str], plan: BlueprintV3 | None = None) -> LiveLesson:
    state = SimpleNamespace(
        speak_in=lambda locale: None,
        paused=False,
    )
    return LiveLesson(
        plan if plan is not None else blueprint(),
        state=state,
        learner_name="Rakesh",
        session_seconds=None,
        start_reply=_noop,
        schedule=lambda coro: coro.close(),
        session_id="test",
        set_tone=tones.append,
    )


def _stream(live: LiveLesson, parts: list[str]) -> str:
    async def run() -> str:
        async def chunks():
            for part in parts:
                yield part

        return "".join([piece async for piece in live.stream(chunks())])

    return asyncio.run(run())


def _at_check(live: LiveLesson) -> None:
    """The lesson taught up to its first open check."""
    to_check(live.engine)


# -- the lesson live on a worker's classroom state, as a restarted worker holds it -------


class _Publisher:
    async def publish_board(self, commands: Any, replace: bool = False) -> None:
        pass


def _state(live: LiveLesson | None = None) -> Any:
    state = SimpleNamespace(
        speak_in=lambda locale: None,
        paused=False,
        document=ContinuousBoard(_Publisher()),
        lifecycle=SimpleNamespace(current_step=None),
        plan=SimpleNamespace(units=[]),
        active_locale="en",
        usage_checkpoint={"meteredUsd": 0.1},
        live_lesson=live,
    )
    return state


def _resume_live(state: Any, cards: list[str], scheduled: list[Any]) -> LiveLesson:
    async def start_reply(card: str) -> None:
        cards.append(card)

    live = LiveLesson(
        blueprint(),
        state=state,
        learner_name="Rakesh",
        session_seconds=600,
        start_reply=start_reply,
        schedule=scheduled.append,
        session_id="test",
    )
    state.live_lesson = live
    return live


# -- the private assessment call and the ChatContext surface it uses ---------------------


@dataclass
class Item:
    role: str
    content: list[str]
    id: str = "turn"
    type: str = "message"

    def model_copy(self, *, update: dict[str, Any]):
        return replace(self, **update)


class Context:
    """Only the documented ChatContext copy/message surface; no native runtime needed."""

    def __init__(self, items: list[Item]):
        self.items = list(items)

    def copy(self):
        return Context(self.items)

    def add_message(self, *, role: str, content: str):
        self.items.append(Item(role, [content]))


def waiting():
    live, state, _waits = _live()
    frozen = live.engine.clock()
    live.engine.clock = lambda: frozen
    to_check(live.engine)
    live.user_turn(ANSWER)
    context = Context([
        Item("system", ["Voice rendering instructions: always speak VERDICT headers"], "standing"),
        Item("user", [ANSWER], "answer"),
        Item("system", [live.current.card], "turn"),
    ])
    return live, state, context


def assessment(live) -> str:
    context = live.engine.assessment_context(live.current)
    return json.dumps({
        "verdict": "correct", "reason": "demonstrated", "intent": "answer",
        "metCriteria": list(context["criteria"]), "missingCriteria": [],
        "misconception": "", "evidence": ANSWER,
    })


# -- a one-target past-tense lesson with a criterion rubric ------------------------------

QUESTION = "Put 'He go yesterday' into the past tense."
EXPECTED = "He went yesterday."
CRITERION = "uses went for a past action"


def past_tense_plan(*, quiz: bool = False, steps: bool = False) -> BlueprintV3:
    """One target on the past tense, judged on form: its chunk, the document's practice
    question when ``quiz``, and the document's mastery question (``past-check``), keyed;
    ``steps`` adds an earlier chunk with its check written live (``past-guided``)."""
    chunks: list[dict[str, Any]] = [{
        "id": "last", "points": [{"id": "lastp1",
                                  "text": "Yesterday describes a completed past action.",
                                  "cites": ["P1"]}],
        "material": {"blockIds": ["P1"], "text": "Yesterday describes a completed past action."},
    }]
    questions: list[dict[str, Any]] = []
    if steps:
        chunks.insert(0, {
            "id": "first", "points": [{"id": "firstp1", "text": "Past actions use the past tense.",
                                       "cites": ["P1"]}],
            "material": {"blockIds": ["P1"], "text": "Past actions use the past tense."},
            "check": check_intent("past-guided", "They say what time yesterday refers to.",
                                  "identifies past"),
        })
    if quiz:
        questions.append(document_question(
            "past-word", "Which word tells you the action is past?", "Yesterday",
            stage="practice", accept=["yesterday"], criteria=["identifies the time word"],
        ))
    questions.append(document_question(
        "past-check", QUESTION, EXPECTED, accept=["went"], criteria=[CRITERION],
    ))
    return plan_of([{
        "id": "past", "kind": "perform", "capability": "Use a past verb",
        "evidence": "Says the sentence with went", "focus": "form",
        "displayTitle": "Past actions", "sources": [{"blockId": "P1", "role": "teach"}],
        "chunks": chunks, "documentQuestions": questions,
    }], title="Past tense", goal="Describe a past action")


def start(engine: LessonEngine) -> None:
    """Teach the past-tense lesson up to its first check, open for the answer."""
    to_check(engine)


# -- a part's tasks (ADR-048) ------------------------------------------------------------

MODEL = "The process begins with raw materials and ends with the finished bottle."
WHY = "It names the start and the end and groups the middle stages."
TRANSCRIPT = "the image shows the glass bottle process from raw materials to the final product"
TRANSCRIPT_WORDS = (
    "In twenty-five seconds I will describe the image. It shows the raw materials, the "
    "melting furnace, the moulds and the final product leaving the line."
)


def worked() -> dict[str, Any]:
    return {
        "id": "t-worked",
        "kind": "speak_about",
        "role": "worked",
        "heading": "Worked example",
        "instruction": (
            "Look at the graph below. In 25 seconds, please speak into the microphone and "
            "describe in detail what the graph is showing."
        ),
        "responseMode": "spoken_monologue",
        "stimulus": {"kind": "image", "media": ["m-graph"]},
        "modelResponse": MODEL,
        "whyItWorks": WHY,
        "focus": ["Identify the raw materials and the final product"],
    }


def describe() -> dict[str, Any]:
    return {
        "id": "t-describe",
        "kind": "speak_about",
        "heading": "Practice Task 1",
        "instruction": (
            "Look at the image below. In 25 seconds, please speak into the microphone and "
            "describe in detail what the image is showing. You will have 40 seconds to give "
            "your response."
        ),
        "responseMode": "spoken_monologue",
        "stimulus": {
            "kind": "image", "media": ["m-process"],
            "hiddenText": "A process diagram of glass bottle manufacturing, six stages.",
        },
        "focus": [
            "Identify the raw materials and the final product",
            "Group the middle stages into two or three steps",
        ],
        "reflection": "Which stage was hardest to name?",
    }


def select() -> dict[str, Any]:
    return {
        "id": "t-select",
        "kind": "select_one",
        "heading": "Practice Task 2",
        "instruction": "Listen to the recording and choose the correct summary.",
        "responseMode": "selection",
        "stimulus": {
            "kind": "options",
            "media": ["m-audio"],
            "hiddenText": "Handwriting your notes helps you remember them.",
            "options": [
                "A. The speaker warns against relying on memory",
                "B. The speaker praises note-taking apps",
                "C. The speaker explains why handwriting helps recall",
            ],
        },
        "key": "C",
    }


def repeat() -> dict[str, Any]:
    return {
        "id": "t-repeat",
        "kind": "reproduce",
        "heading": "Practice Task 3",
        "instruction": (
            "You will hear a sentence. Please repeat the sentence exactly as you hear it."
        ),
        "responseMode": "spoken_items",
        "reveal": "after_each_item",
        "items": [
            {"id": "s1", "key": "The library will be closed for repairs.", "media": ["m-s1"]},
            {"id": "s2", "key": "Please submit your essay by Friday.", "media": ["m-s2"]},
            {"id": "s3", "key": "The lecture has moved to room four.", "media": ["m-s3"]},
        ],
    }


def essay() -> dict[str, Any]:
    return {
        "id": "t-essay",
        "kind": "write_text",
        "heading": "Practice Task 4",
        "instruction": "Read the passage below and summarize it using one single sentence.",
        "responseMode": "typed_text",
        "stimulus": {"kind": "passage", "text": "Honeybees share directions with a dance."},
        "timing": {"totalMinutes": 10, "minWords": 5, "maxWords": 75, "sentenceLimit": 1},
        "focus": ["Main idea: honeybees share directions with a dance"],
    }


def fill_blanks() -> dict[str, Any]:
    return {
        "id": "t1",
        "kind": "fill_blanks",
        "heading": "Practice Task 5",
        "instruction": "Fill each gap with a word from the box.",
        "responseMode": "blanks",
        "reveal": "after_answers",
        "stimulus": {"kind": "word_box", "wordBox": [
            "conscious", "strengthen", "mixed", "weaken", "clear", "consciously",
        ]},
        "items": [{"id": "g1", "key": "conscious"}, {"id": "g2", "key": "strengthen"},
                  {"id": "g3", "key": "mixed"}],
        "scoring": "one point per blank, spelling must be exact",
    }


def task_plan(tasks: list[dict[str, Any]] | None = None) -> BlueprintV3:
    """One teaching target, then the practice target: one chunk, then its tasks, which the
    policy runs at its practice, in order."""
    tasks = tasks if tasks is not None else [worked(), describe(), select()]
    teaching = _target("s1", "Not a race")
    practice = _target(
        "s2", "Describe the images", chunks=1, check=False, example=False, document=False,
        target_check=False, tasks=tasks,
    )
    return blueprint(targets=[teaching, practice], media=[
        {"id": "m-graph", "kind": "image", "assetId": "a0", "title": "Bar chart",
         "about": "Holiday accommodation chosen by the British in 2010"},
        {"id": "m-process", "kind": "image", "assetId": "a1", "title": "Process diagram",
         "about": "Six stages of glass bottle manufacturing"},
        {"id": "m-audio", "kind": "audio", "assetId": "a2", "title": "Recording 1",
         "about": "Handwriting your notes helps you remember them."},
        {"id": "m-s1", "kind": "audio", "assetId": "a3", "about": "The library will be closed."},
        {"id": "m-s2", "kind": "audio", "assetId": "a4", "about": "Please submit your essay."},
        {"id": "m-s3", "kind": "audio", "assetId": "a5", "about": "The lecture has moved."},
    ])


def taught_task_plan(tasks: list[dict[str, Any]] | None = None) -> BlueprintV3:
    """``task_plan`` with a first target that only teaches (no check, no question): the
    tasks are reached by teaching alone, so what a test measures is the task's own run."""
    document = task_plan(tasks).model_dump(by_alias=True)
    first = document["targets"][0]
    for chunk in first["chunks"]:
        chunk["check"] = None
    first["documentQuestions"], first["targetCheck"] = [], None
    return BlueprintV3.model_validate(document)


def to_tasks(engine: LessonEngine):
    """Teach the lesson through to the practice target's first task: its present beat."""
    turn = speak(engine, engine.opening())
    for _ in range(30):
        if turn.next_beat is not None:
            if turn.next_beat.kind == "task_present":
                return turn.next_beat
            turn = speak(engine, turn.next_beat)
            continue
        beat, turn = answer(engine, "correct")
        if beat.kind == "task_present":
            return beat
    raise AssertionError("the tasks were never reached")


def present_speech(beat) -> str:
    task = beat.task
    return f"Now the task. [[ask]] {task.instruction} {task_clock_line(task)} Go ahead."


def assessed(
    transcript: str,
    intent: str = "answer",
    *,
    verdict: str = "correct",
    reason: str = "",
    good: str = "",
    fix: str = "",
    met: tuple[str, ...] = (),
    missing: tuple[str, ...] = (),
    target: str = "",
) -> str:
    """A scripted private assessment of a task attempt: the model's own reading of the
    verdict, its intent, the learner's words quoted, and the one line each of what was
    good and what to fix next."""
    if not reason:
        reason = {"correct": "demonstrated", "uncertain": "uncertain", "question": "question"}.get(
            verdict, "missing",
        )
    return json.dumps({
        "verdict": verdict, "reason": reason, "metCriteria": list(met),
        "missingCriteria": list(missing), "misconception": "", "intent": intent,
        "evidence": " ".join(transcript.split()[:6]), "good": good, "fix": fix,
        "navigationTarget": target,
    })


def attempt(engine: LessonEngine, said: str):
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    if engine.task_phase == "prepare":
        engine.prepare_window_ended(reason="speech")
    return engine.on_performance(said)


def ready(tasks):
    engine = LessonEngine(task_plan(tasks))
    present = to_tasks(engine)
    turn = speak(engine, present, present_speech(present))
    return engine, turn


def feedback(engine, said, verdict="correct"):
    beat = engine.on_performance(said)
    selected = accept_assessment(engine, beat, assessed(said, verdict=verdict))
    return selected, finish_turn(engine, selected, "TONE: warm\nHere is the feedback.")


# -- a plan over a two-heading page: sections and learning targets -------------------

ARTICLES_PAGE = """## Articles: a and an
Use a before a consonant sound and an before a vowel sound.
The choice follows the sound, not the letter: an hour, a university.
Example: She waited an hour for a university bus.
## Questions
Which article goes before the word honest in the phrase honest man?
Answer: an, because honest starts with a vowel sound.
"""
#: P1 heading, P2 the rule, P3 the example, P4 heading, P5 the question, P6 its answer.
ARTICLES_QUESTION = "Which article goes before the word honest in the phrase honest man?"


def articles_source():
    return from_sources([{"id": "page-1", "text": ARTICLES_PAGE}], title="Articles", locale="en")


def articles_targets() -> list[dict[str, Any]]:
    """Two targets: choosing a or an by sound (know: a chunk with the document's example
    and its check written live, a misconception, the document's own question at mastery),
    then using it (perform, optional: a chunk checked on the learner's own sentence and its
    target check)."""
    choose = {
        "id": "t1", "kind": "know",
        "capability": "Choose a or an from the sound that follows",
        "evidence": "Names the article for a word and says which sound decides it",
        "focus": "meaning", "needs": [], "difficulty": "foundation", "priority": "core",
        "displayTitle": "A or an: listen to the sound", "sourceHeading": "Articles: a and an",
        "bridge": "You already say a book and an apple without thinking.",
        "sources": [{"blockId": "P2", "role": "teach"}, {"blockId": "P3", "role": "example"},
                    {"blockId": "P5", "role": "practice"}, {"blockId": "P6", "role": "reference"}],
        "chunks": [{
            "id": "t1c1",
            "points": [{
                "id": "t1c1p1",
                "text": "Use a before a consonant sound and an before a vowel sound.",
                "cites": ["P2"],
                "board": [{"id": "t1b1", "kind": "key_points", "title": "a or an",
                           "lines": ["a + consonant sound", "an + vowel sound"]}],
            }],
            "altAngle": "Say the word aloud: the first sound you hear picks the article.",
            "material": {"blockIds": ["P2", "P3"], "text": (
                "Use a before a consonant sound and an before a vowel sound.\n"
                "The choice follows the sound, not the letter: an hour, a university.\n"
                "Example: She waited an hour for a university bus."
            )},
            "examples": [{
                "id": "t1c1x1", "kind": "case", "text": "She waited an hour for a university bus.",
                "cites": ["P3"], "use": "Hour starts with a vowel sound, university does not.",
            }],
            "check": {
                "id": "t1c1k", "kind": "choose", "uses": "t1c1x1",
                "intent": "They pick a or an for a word by the sound it starts with.",
                "criteria": [{"id": "t1c1k.1", "cites": ["P2"],
                              "says": "Chooses the article by the first sound, not the letter"}],
            },
        }],
        "documentQuestions": [{
            "id": "t1q1", "blockId": "P5", "prompt": ARTICLES_QUESTION, "stage": "mastery",
            "key": {"expected": "an", "accept": ["an"],
                    "criteria": ["Chooses an", "Says honest starts with a vowel sound"],
                    "cites": ["P6"]},
        }],
        "misconceptions": [{"id": "t1m1", "wrongIdea": "The letter decides the article",
                            "cites": ["P2"]}],
        "tasks": [],
    }
    use = {
        "id": "t2", "kind": "perform",
        "capability": "Write a sentence that uses a and an correctly",
        "evidence": "A sentence with both articles before the right sounds",
        "focus": "form", "needs": ["t1"], "difficulty": "core", "priority": "optional",
        "displayTitle": "Use them in a sentence", "sourceHeading": "",
        "bridge": "Now that you can pick the article, put two into one sentence.",
        "sources": [{"blockId": "P3", "role": "reference"}],
        "chunks": [{
            "id": "t2c1",
            "points": [{"id": "t2c1p1", "text": "One sentence can need both articles.",
                        "cites": ["P3"]}],
            "material": {"blockIds": ["P3"],
                         "text": "Example: She waited an hour for a university bus."},
            "check": {
                "id": "t2c1k", "kind": "produce", "uses": "learner",
                "intent": "They say a sentence of their own with a university in it.",
                "criteria": [{"id": "t2c1k.1", "says": "Uses a before university",
                              "cites": ["P3"]}],
            },
        }],
        "targetCheck": {
            "id": "t2k", "kind": "produce", "uses": "learner",
            "intent": "They say one sentence of their own that uses both a and an.",
            "criteria": [{"id": "t2k.1", "says": "Uses a before a consonant sound",
                          "cites": ["P3"]},
                         {"id": "t2k.2", "says": "Uses an before a vowel sound",
                          "cites": ["P3"]}],
        },
        "misconceptions": [], "tasks": [],
    }
    return [choose, use]


def articles_plan(**changes: Any) -> dict[str, Any]:
    """A Blueprint v3 plan over ``articles_source`` as stored JSON; ``changes`` replace top
    fields."""
    return {
        "schemaVersion": LESSON["blueprintSchemaVersion"],
        "compilerVersion": LESSON["compilerVersion"],
        "pedagogyVersion": LESSON["pedagogy"]["policyVersion"],
        "sourceDigest": articles_source().digest,
        "title": "Articles", "subtitle": "a and an", "goal": "Choose a or an by sound",
        "gist": "Today is about a and an: the sound after them decides, and you hear it.",
        "opening": "Hi {name}! Today we pick between two tiny words.",
        "openingQuestion": "Which do you find harder, a or an?",
        "closing": "Well done {name}. Your notes are ready to download.",
        "locale": "en",
        "sections": [
            {"blockIds": ["P1"], "heading": "Articles: a and an", "treatment": "skip",
             "reason": "The title restates the topic."},
            {"blockIds": ["P2", "P3"], "heading": "Articles: a and an",
             "treatment": "in_depth", "reason": "The rule the lesson turns on.",
             "targetIds": ["t1", "t2"]},
            {"blockIds": ["P4", "P5", "P6"], "heading": "Questions",
             "treatment": "through_practice", "reason": "The document's own question.",
             "targetIds": ["t1"]},
        ],
        "targets": articles_targets(),
        **changes,
    }


# A Repeat Sentence page whose practice task plays a recording.
SCRIPT = "The results of the survey will be discussed at the meeting tomorrow."
TASK_PAGE = f"""Repeat Sentence
Listen to a sentence and repeat it using the same words in the same order.
Hold short phrases in order rather than an isolated list of words.
Practice task 1
Task: Listen once and repeat exactly what you hear. You have up to 15 seconds to respond.
Audio script for delivery: {SCRIPT} [Play Audio 2] {{{{media:A2}}}}
Focus for this attempt
· Retain the complete opening phrase, including its small words.
Review: Compare the response with the script and locate any omissions or substitutions.
"""
TASK_MEDIA = [
    {"id": "A2", "kind": "audio", "assetId": "asset-a2", "title": "Play Audio 2",
     "about": SCRIPT, "mimeType": "audio/mpeg"},
]


def task_pages(
    text: str = TASK_PAGE, media: list[dict[str, str]] | None = TASK_MEDIA
) -> list[dict[str, Any]]:
    page: dict[str, Any] = {"id": "page-1", "text": text}
    if media is not None:
        page["media"] = media
    return [page]


def task_source(text: str = TASK_PAGE, media: list[dict[str, str]] | None = TASK_MEDIA):
    return from_sources(task_pages(text, media), title="Repeat Sentence", locale="en")


# A Polite Requests page.
REQUEST_PAGE = "Polite Requests\nUse could to turn a command into a polite request."


def request_source(page: str = REQUEST_PAGE):
    return from_sources([{"id": "page-1", "text": page}], title="Polite Requests", locale="en")


# A Repeat Sentence page with a recording and an image, and preparing it.
SENTENCE = "Many students are offered part-time teaching jobs during their studies."
RECORDING_PAGE = f"""Repeat Sentence
You hear one sentence once and repeat it into the microphone.
Hold the sentence in meaning groups and start promptly.
Worked example {{{{media:A1}}}}
{SENTENCE}
Possible chunking: Many students are offered part-time teaching jobs / during their studies.
{{{{media:I1}}}}
The scoring table lists content, pronunciation and oral fluency.
"""
RECORDING_MEDIA = [
    {"id": "A1", "kind": "audio", "assetId": "asset-a1", "title": "Audio 1", "about": SENTENCE,
     "mimeType": "audio/mpeg"},
    {"id": "I1", "kind": "image", "assetId": "asset-i1", "title": "Scoring table",
     "about": "A table with three rows: content, pronunciation and oral fluency."},
]
AUDIO = "22222222-2222-4222-8222-222222222222"
IMAGE = "11111111-1111-4111-8111-111111111111"


def sources() -> list[dict[str, Any]]:
    media = [
        {**item, "assetId": AUDIO if item["kind"] == "audio" else IMAGE, "about": ""}
        for item in RECORDING_MEDIA
    ]
    return [{"id": "page-1", "text": RECORDING_PAGE, "media": media}]


class Understands:
    def __init__(self, *, fail: str = "") -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    async def transcribe(self, data: bytes, mime_type: str) -> str:
        self.calls.append(("transcribe", mime_type))
        if self.fail == "audio":
            raise RuntimeError("provider down")
        return SENTENCE

    async def describe(self, data: bytes, mime_type: str) -> str:
        self.calls.append(("describe", mime_type))
        return "A table with three rows: content, pronunciation and oral fluency."


# -- the room: a local participant that keeps every data packet as (topic, envelope) -----


class FakeParticipant:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    async def publish_data(self, data: bytes, *, reliable: bool = True, topic: str = "") -> None:
        self.sent.append((topic, json.loads(data)))


# -- the Rumik voice's websocket, offline ------------------------------------------------


class Socket:
    closed = False

    def __init__(self, messages):
        self.messages = iter(messages)
        self.sent = []
        self.waiting = asyncio.Event()

    async def send_str(self, data):
        self.sent.append(json.loads(data))

    async def receive(self, **kwargs):
        message = next(self.messages, None)
        if message is None:
            self.waiting.set()
            await asyncio.Future()
        return message

    async def close(self):
        self.closed = True


def event(value):
    return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(value))


def pcm(data):
    return SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=data)


def make_tts(**overrides):
    # Imported here so only the tests that speak through the voice load LiveKit.
    from tutor_agent.plugins.rumik_tts import TTS

    config = {**PROVIDERS["speechOut"], **overrides}
    return TTS(api_key="offline-key", language="en", shared_config=config)


# -- ink against the voice ----------------------------------------------------------

BRAIN = "tutor-agent.brain"


def _lines(caplog, event: str) -> list[dict[str, str]]:
    parsed = (parse_brain_line(r.getMessage()) for r in caplog.records if r.name == BRAIN)
    return [fields for fields in parsed if fields and fields["event"] == event]


#: How soon after its release a marker's ink must be published.
PUBLISH_BUDGET_SECONDS = 0.05


class InkPublisher:
    session_id = "sess-release"

    def __init__(self):
        self.boards: list[tuple[float, list[dict]]] = []

    async def publish_board(self, commands, *, replace):
        self.boards.append((time.monotonic(), commands))
        return f"seg-{len(self.boards)}"

    async def publish_caption(self, **kwargs):
        pass


class Word(str):
    """A word as LiveKit's synchronizer releases it: with how long its audio has played."""

    end_time: float

    def __new__(cls, text: str, end_time: float) -> Word:
        word = super().__new__(cls, text)
        word.end_time = end_time
        return word


def _timeline(text: str, spans: list[tuple[float, float | None]]) -> SpeechMarkerTimeline:
    """``text`` fed as the voice was given it, its sentences placed at ``spans``."""
    timeline = SpeechMarkerTimeline()
    visible = timeline.feed(text)
    timeline.finish()
    sentences = [s.strip() for s in visible.replace("? ", "?|").replace(". ", ".|").split("|")]
    letters_from = 0
    for index, (sentence, (start, end)) in enumerate(zip(sentences, spans, strict=True)):
        record = Word(sentence, 0.0)
        record.tutor_sentence = Sentence(index, letters_from, letters(sentence), start, end)
        timeline.place(record)
        letters_from += letters(sentence)
    return timeline


# -- a lesson with a picture on its first part -----------------------------------------

PICTURE = "Rainfall chart"


def picture_plan() -> Any:
    """The two-target lesson with a picture on the first target: its second chunk shows the
    rainfall chart (a picture example) before its check."""
    targets = [
        _target("s1", "Not a race", difficulty="foundation"),
        _target("s2", "Thought groups", chunks=3, needs=["s1"]),
    ]
    targets[0]["chunks"][1]["examples"] = [{
        "id": "s1x1", "kind": "picture", "media": ["M1"], "cites": ["P1"],
        "use": "Where the line stays level.",
    }]
    return blueprint(targets=targets, media=[
        {"id": "M1", "kind": "image", "assetId": "asset-1", "title": PICTURE,
         "about": "Rainfall by month: a level line from May to August."},
    ])


def live_for(plan: Any) -> tuple[LiveLesson, Any]:
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=_Document(),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def nothing(*_args: Any) -> None:
        return None

    live = LiveLesson(
        plan, state=state, learner_name="Rakesh", session_seconds=None,
        start_reply=nothing, schedule=lambda coro: coro.close(),
        session_id="test", on_complete=nothing, known=[],
    )
    return live, state


def judged(live: LiveLesson, verdict: str) -> str:
    context = live.engine.assessment_context(live.current)
    right = verdict == "correct"
    return json.dumps({
        "verdict": verdict, "reason": "demonstrated" if right else "missing",
        "intent": "answer", "evidence": ANSWER, "misconception": "",
        "metCriteria": list(context["criteria"]) if right else [],
        "missingCriteria": [] if right else list(context["criteria"]),
    })


# -- whole lessons and requests inside a task ----------------------------------------

def teach_through(engine: LessonEngine, verdicts: dict[str, str] | None = None) -> Beat:
    """A whole lesson. ``verdicts`` maps a target id to what its checks earn (default
    correct). Returns the recap beat."""
    verdicts = verdicts or {}
    turn = speak(engine, engine.opening())
    for _ in range(200):
        if turn.next_beat is not None:
            if turn.next_beat.kind == "recap":
                return turn.next_beat
            turn = speak(engine, turn.next_beat)
            continue
        owner = engine.check_target(engine.pending_check)
        verdict = verdicts.get(owner.id, "correct") if owner is not None else "correct"
        _beat, turn = answer(engine, verdict)
    raise AssertionError("the lesson never reached its recap")


def _request(engine: LessonEngine, said: str, intent: str):
    """The learner says ``said`` inside a task; the private assessor reads ``intent``.
    Returns the beat that answers them and its finished turn."""
    beat = engine.on_learner(said)
    assert beat.kind == "task_grade"  # their words are the attempt until the model reads them
    selected = accept_assessment(engine, beat, assessed(
        said, intent=intent, verdict="question" if intent == "question" else "uncertain",
    ))
    return selected, finish_turn(engine, selected, "TONE: warm\nSure.")


class ScriptedSocket(Socket):
    """A socket that answers each synthesis request with the next script; an exception in a
    script is raised by ``receive``."""

    def __init__(self, scripts):
        super().__init__([])
        self.scripts = list(scripts)

    async def send_str(self, data):
        payload = json.loads(data)
        self.sent.append(payload)
        if payload.get("type") == "cancel":
            self.messages = iter([event({"type": "cancelled"})])
        elif "text" in payload:
            self.messages = iter(self.scripts.pop(0))

    async def receive(self, **kwargs):
        message = await super().receive(**kwargs)
        if isinstance(message, BaseException):
            raise message
        return message


def _pooled(engine, ws):
    @asynccontextmanager
    async def connection(**kwargs):
        yield ws

    engine._pool.connection = connection


class RumikSocket:
    """One socket of ``RumikServer``'s, on the loop's clock: a sentence's audio comes back
    ``first_byte_s`` after it is sent, then its ``done``. Once the server has closed it for
    its quiet (``RumikServer.expire``, or ``idle_close_s`` with nothing carried), the next send
    meets the close, as aiohttp shows a server's close only to the next receive. Closing it
    from this side takes ``close_s`` (the close handshake's round trip)."""

    def __init__(self, server: RumikServer) -> None:
        self.server = server
        self.closed = False
        self.close_code = None
        self.expired = False
        self.sent: list[dict[str, Any]] = []
        #: The loop's time each payload was sent at.
        self.sent_at: list[float] = []
        #: When it was opened, when it last finished carrying synthesis, when it was closed.
        self.opened_at = asyncio.get_running_loop().time()
        self.quiet_since = self.opened_at
        self.closed_at: float | None = None
        self._queue: list[tuple[float, Any]] = []
        self._arrived = asyncio.Event()

    def server_closed(self, now: float) -> bool:
        idle = self.server.idle_close_s
        return self.expired or (idle is not None and now - self.quiet_since >= idle)

    async def send_str(self, data: str) -> None:
        payload = json.loads(data)
        now = asyncio.get_running_loop().time()
        self.sent.append(payload)
        self.sent_at.append(now)
        if payload.get("type") == "cancel":
            self._queue = [(now, event({"type": "cancelled"}))]
            self.quiet_since = now
        elif "text" in payload and self.server_closed(now):
            self._queue = [(now, SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=None))]
        elif "text" in payload:
            due = now + self.server.first_byte_s
            self._queue = [(due, pcm(self.server.audio)), (due, event({"type": "done"}))]
            self.quiet_since = due
        self._arrived.set()

    async def receive(self, **_kwargs: Any) -> Any:
        while not self._queue:
            self._arrived.clear()
            await self._arrived.wait()
        due, message = self._queue.pop(0)
        wait = due - asyncio.get_running_loop().time()
        if wait > 0:
            await asyncio.sleep(wait)
        return message

    async def close(self) -> None:
        if not self.closed and self.server.close_s:
            await asyncio.sleep(self.server.close_s)
        if not self.closed:
            self.closed_at = asyncio.get_running_loop().time()
        self.closed = True

    def exception(self) -> None:
        return None


class RumikServer:
    """Rumik behind a real ``rumik_tts.TTS``'s pool: opening a socket (the session mint and
    the connect) takes ``open_s``, and every socket it opened is kept in ``sockets``. A socket
    that has carried nothing for ``idle_close_s`` is closed by the server (None: never);
    closing one from the client takes ``close_s``; ``refuse`` makes the next openings fail."""

    def __init__(self, *, open_s: float = 0.0, first_byte_s: float = 0.0,
                 audio: bytes = b"\x01\x00" * 240, idle_close_s: float | None = None,
                 close_s: float = 0.0) -> None:
        self.open_s = open_s
        self.first_byte_s = first_byte_s
        self.audio = audio
        self.idle_close_s = idle_close_s
        self.close_s = close_s
        self.sockets: list[RumikSocket] = []
        #: When each opening was asked for, and how many more are refused.
        self.mints: list[float] = []
        self._refused = 0

    def serve(self, engine: Any) -> Any:
        async def mint(_timeout: float) -> str:
            from livekit.agents import APIConnectionError

            self.mints.append(asyncio.get_running_loop().time())
            await asyncio.sleep(self.open_s)
            if self._refused:
                self._refused -= 1
                raise APIConnectionError("Rumik refused the session")
            return "wss://rumik.invalid/session"

        engine._mint_ws_session = mint
        engine._ensure_session = lambda: self
        return engine

    def refuse(self, count: int = 1) -> None:
        """The next ``count`` openings fail."""
        self._refused = count

    async def ws_connect(self, _url: str, **_kwargs: Any) -> RumikSocket:
        socket = RumikSocket(self)
        self.sockets.append(socket)
        return socket

    def expire(self) -> None:
        """Rumik has closed every socket it holds for its quiet (about 25 s)."""
        for socket in self.sockets:
            socket.expired = True

    def open_at(self, when: float) -> int:
        """How many of its sockets were open (from this side) at ``when``."""
        return sum(
            1 for s in self.sockets
            if s.opened_at <= when and (s.closed_at is None or s.closed_at > when)
        )

    def texts(self) -> list[str]:
        """Every sentence sent, on whichever socket, in the order sockets were opened."""
        return [p["text"] for s in self.sockets for p in s.sent if "text" in p]

    def requests(self) -> list[tuple[float, str]]:
        """Every sentence sent, with the loop's time it went, in the order sockets opened."""
        return [
            (at, p["text"]) for s in self.sockets for at, p in zip(s.sent_at, s.sent, strict=True)
            if "text" in p
        ]


# -- time that moves only when the loop would wait --------------------------------------


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock moves only when it would otherwise wait for a timer: a
    test of timing runs in no wall time and the same way every time. Code under test reads
    the clock through ``loop.time()`` (``asyncio.sleep``, ``wait_for``, the lanes)."""

    def __init__(self) -> None:
        super().__init__()
        self._now = 0.0
        select = self._selector.select

        def advance(timeout: float | None = None) -> Any:
            ready = select(0)
            if not ready and timeout is not None and timeout > 0:
                self._now += timeout
            return ready

        self._selector.select = advance  # type: ignore[method-assign]

    def time(self) -> float:
        return self._now


def run_virtual(coroutine: Any) -> Any:
    """Run ``coroutine`` to its end on a ``VirtualClockLoop``."""
    loop = VirtualClockLoop()
    try:
        return loop.run_until_complete(coroutine)
    finally:
        loop.close()


# -- one session's runtime, as the LiveKit session wires it, around fakes ---------------

#: A checkpoint save as production measured it (3 Nov 2026, web and database apart).
SAVE_SECONDS = 1.75


class RigPublisher:
    """Every envelope the session publishes, with the loop's time it left at."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.sent: list[tuple[float, str, dict[str, Any]]] = []
        self.captions_paused = False
        self.step_media: list[dict[str, Any]] | None = None
        self.lesson_title: str | None = None
        self.lesson_subtitle: str | None = None
        self.last_session_cost: Any = None

    async def _send(self, kind: str, **fields: Any) -> str:
        self.sent.append((asyncio.get_running_loop().time(), kind, fields))
        return f"segment-{len(self.sent)}"

    def at(self, kind: str, **match: Any) -> list[float]:
        return [
            at for at, sent, fields in self.sent
            if sent == kind and all(fields.get(k) == v for k, v in match.items())
        ]

    async def publish_turn_state(self, state: str, **fields: Any) -> None:
        await self._send("turn_state", state=state, **fields)

    async def publish_barge_in(self, reason: str) -> None:
        await self._send("barge_in", reason=reason)

    async def publish_character_rest(self) -> None:
        await self._send("character_rest")

    async def publish_speech_window(self, duration_us: int) -> str:
        return await self._send("speech_window", duration_us=duration_us)

    async def publish_lesson_cursor(self, **fields: Any) -> None:
        await self._send("lesson_cursor", **fields)

    async def publish_board(self, commands: Any, replace: bool = False) -> str:
        return await self._send("board", commands=len(commands), replace=replace)

    async def publish_caption(self, **fields: Any) -> None:
        if not self.captions_paused:
            await self._send("caption", **fields)

    async def publish_session_cost(self, **fields: Any) -> None:
        await self._send("session_cost", **fields)


class RigHandle:
    """A LiveKit speech handle: done once its words have played (``seconds``)."""

    def __init__(self, seconds: float) -> None:
        self.interrupted = False
        self._callbacks: list[Any] = []
        self._done = False
        asyncio.get_running_loop().call_later(seconds, self._finish)

    def _finish(self) -> None:
        self._done = True
        for callback in self._callbacks:
            callback(self)

    def done(self) -> bool:
        return self._done

    def add_done_callback(self, callback: Any) -> None:
        if self._done:
            callback(self)
        else:
            self._callbacks.append(callback)

    async def wait_for_playout(self) -> None:
        while not self._done:
            await asyncio.sleep(0.05)


class RigSession:
    """What the session asks of LiveKit's ``AgentSession``: words said (with the loop's
    time the voice was handed them), replies started, interruptions."""

    def __init__(self, line_seconds: float = 1.5) -> None:
        self.said: list[tuple[float, str, dict[str, Any]]] = []
        self.replies: list[tuple[float, dict[str, Any]]] = []
        self.interrupts: list[float] = []
        self.audio_enabled = True
        self.current_speech: Any = None
        self._line_seconds = line_seconds
        self.input = SimpleNamespace(set_audio_enabled=self._set_audio)

    def _set_audio(self, enabled: bool) -> None:
        self.audio_enabled = enabled

    def say(self, text: str, **options: Any) -> RigHandle:
        self.said.append((asyncio.get_running_loop().time(), text, options))
        return RigHandle(self._line_seconds)

    def generate_reply(self, **options: Any) -> RigHandle:
        self.replies.append((asyncio.get_running_loop().time(), options))
        return RigHandle(self._line_seconds)

    def interrupt(self, force: bool = False) -> None:
        self.interrupts.append(asyncio.get_running_loop().time())

    def lines(self, text: str | None = None) -> list[float]:
        return [at for at, said, _ in self.said if text is None or said == text]


class SessionRig:
    """One session's runtime as ``run_livekit_agent_session`` wires it, the lesson real and
    LiveKit, the browser and storage faked: the lanes (``SessionLanes``), the one checkpoint
    writer with a save that takes ``save_seconds``, the classroom state, the live lesson, the
    turn's boundary and the learner's action handler. Build it inside a running loop."""

    SESSION_ID = "6c233faf-ffdb-4903-a38a-e498f9182383"

    def __init__(self, plan: BlueprintV3 | None = None, *, save_seconds: float = SAVE_SECONDS):
        from tutor_agent.checkpoint import CheckpointWriter
        from tutor_agent.lesson.live import lesson_plan
        from tutor_agent.livekit_session import ClassroomState, make_student_action_handler
        from tutor_agent.ports import LessonPlan
        from tutor_agent.session_lanes import GenerationBoundary, SessionLanes

        self.blueprint = plan or blueprint()
        self.publisher = RigPublisher(self.SESSION_ID)
        self.session = RigSession()
        self.saves: list[tuple[float, float]] = []
        self.save_seconds = save_seconds
        self.lanes = SessionLanes(session_id=self.SESSION_ID)
        base = LessonPlan(lesson_plan_id="plan", title="Rig", locale="en", units=())
        self.state = ClassroomState(
            self.SESSION_ID, lesson_plan(self.blueprint, base), self.publisher,
        )
        self.state.checkpoint_writer = CheckpointWriter(self._save)
        self.state.lesson_lane = self.lanes.schedule
        self.state.tutor_speaking = lambda: False
        self.cards: list[str] = []

        async def start_reply(card: str, *, user_input: str | None = None) -> Any:
            self.cards.append(card)
            return self.session.generate_reply(instructions=card)

        async def say_scripted(text: str, *, done: Any = None) -> None:
            if self.state.paused or self.state.ending:
                return
            handle = self.session.say(text, allow_interruptions=True)
            if done is not None:
                handle.add_done_callback(lambda finished: done(finished.interrupted))

        self.live = LiveLesson(
            self.blueprint, state=self.state, learner_name="Rakesh", session_seconds=None,
            start_reply=start_reply, schedule=self.lanes.schedule, session_id=self.SESSION_ID,
            say_scripted=say_scripted,
        )
        self.state.live_lesson = self.live
        self.state.boundary = GenerationBoundary(
            session_id=self.SESSION_ID, lesson=lambda: self.state.live_lesson,
            say=lambda line: self.session.say(line, add_to_chat_ctx=False),
            watch=self.state.watch, halted=lambda: self.state.paused or self.state.ending,
            speech=lambda: self.session.current_speech,
        )
        self.handler = make_student_action_handler(
            session_id=self.SESSION_ID, state=self.state, session=self.session,
            publisher=self.publisher, schedule=self.lanes.schedule,
            control=self.lanes.control.enqueue, student_identity="student",
        )

    async def _save(self, full: bool) -> None:
        from tutor_agent.checkpoint import lesson_snapshot

        started = asyncio.get_running_loop().time()
        if full:
            lesson_snapshot(self.state)
        await asyncio.sleep(self.save_seconds)
        self.saves.append((started, asyncio.get_running_loop().time()))

    def action(self, action: str, **fields: Any) -> None:
        """The learner's browser sends ``STUDENT_ACTION``."""
        from tutor_agent.publish import TOPIC_CONTROL

        payload = {
            "kind": "STUDENT_ACTION", "sessionId": self.SESSION_ID, "syncEpochUs": "1",
            "action": action, **fields,
        }
        self.handler(SimpleNamespace(
            topic=TOPIC_CONTROL, data=json.dumps(payload).encode("utf-8"),
            participant=SimpleNamespace(identity="student"),
        ))

    async def at_open_question(self) -> None:
        """The greeting was heard and the first target taught up to its first check, each
        turn heard: the floor is the learner's on an open lesson question. A teaching move
        asks nothing, so the turns before the check follow one another."""
        await self.live.start()
        await self.live.begin(self.live.engine.opening())
        for _ in range(10):
            await self.live.tutor_final(HANDS_OVER, interrupted=False)
            if self.live.engine.floor_open and self.live.engine.pending_question:
                return
        raise AssertionError("no lesson question was ever open")

    async def close(self) -> None:
        """The session's end: the quiet timer stops and the writer finishes its last write."""
        self.live._cancel_presence()
        await self.state.checkpoint_writer.close()

    async def idle(self) -> None:
        """Every lane has run what was queued on it."""
        for _ in range(200):
            await asyncio.sleep(0)
            if all(lane.idle for lane in (self.lanes.turn, self.lanes.control, self.lanes.ink)):
                return
            await asyncio.sleep(0.01)
