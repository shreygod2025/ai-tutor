"""Teach first, and the learner gets the floor early (the tutor redesign's root fix for
long monologues; the confirm trial's floors ran 451-679 words, the bar is
``LIMITS.lesson.gates.maxMonologueSeconds``).

Every chunk is taught first (TCY #4, owner 12 Nov 2026): explained with its examples, then
its case up raw and its check asked on it, in one turn. Only a check the document sets to
be tried first (``try_first``) opens on its case before any teaching, and the response
teaches the chunk from what the learner found. A response never teaches a whole next
chunk: it goes on only to an asking (the next case and its question, the document's
question, the target check), else the next turn teaches. A chunk taught in depth with
nothing to check ends its turn on its guided go. A brief chunk is said in passing with the
turn that follows it.

Driven through whole lessons on lane A's Describe Image and Read Aloud plans with scripted
learners, the structure is held, never a word count: no floor holds more than one
teaching move before the learner gets it."""

from __future__ import annotations

import json

import pytest

from test_blueprint_v3 import cut, fixture, reading, stored
from tutor_agent.lesson.blueprint import BlueprintV3, Chunk
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn

#: The scripted learners: what they answer on each asking of a check, by its count.
LEARNERS = {
    "weak": ("incorrect", "partial", "correct"),
    "mixed": ("partial", "correct"),
    "expert": ("correct",),
}
#: The owner's opening answer (session 30b8ffda): it claims Describe Image's main idea.
KNOWS = "I normally see the highs and the lows of a graph, the main features of an image."


def teaching(beat: Beat) -> int:
    """The chunks taught whole in ``beat``: the one its move teaches, and the one a response
    teaches from the learner's first try. A brief chunk said in passing and a case put up
    raw teach nothing whole."""
    then = beat.then
    return int(bool(then is not None and then.points)) + int(beat.taught is not None)


def tried_first(plan: BlueprintV3) -> BlueprintV3:
    """``plan`` with every check worked on a case marked as the document's own try-first
    question (``target.TRY_FIRST``). The plans carry no such mark yet: it is set on a
    copy."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST, has_case

    copy = plan.model_copy(deep=True)
    for target in copy.targets:
        for chunk in target.chunks:
            if chunk.check is not None and has_case(chunk.check):
                object.__setattr__(chunk.check, TRY_FIRST, True)
    return copy


def walk(name: str, learner: str, *, claims: tuple[dict[str, str], ...] = (),
         first: bool = False) -> list[list[Beat]]:
    """A whole lesson on fixture ``name``, every turn heard, every check answered as
    ``learner`` answers, every task skipped: its floors, each the tutor's turns before the
    learner got it. ``first``: every check on a case is the document's try-first."""
    plan, source = fixture(name)
    if first:
        plan = tried_first(plan)
    engine = LessonEngine(plan, learner_name="Asha", source=source)
    engine.open_with(plan.opening_question, greeting="Hello Asha.")
    beat = engine.on_learner(KNOWS if claims else "I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": list(claims)}))
    floors: list[list[Beat]] = [[]]
    askings: dict[str, int] = {}
    for _ in range(300):
        while beat.task is not None:
            beat = engine._emit(engine._task_skip())
        header = "INTENT: answer\nTONE: warm" if beat.kind in ("place", "ack") else "TONE: warm"
        floors[-1].append(beat)
        turn = finish_turn(engine, beat, f"{header}\nHere it is. What would you say?")
        if beat.kind == "recap" or engine.stage == "done":
            break
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        assert engine.floor_open, beat.card.splitlines()[0]
        floors.append([])
        check = engine.pending_check
        askings[check] = askings.get(check, 0) + 1
        verdicts = LEARNERS[learner]
        verdict = verdicts[min(askings[check], len(verdicts)) - 1]
        beat = engine.on_learner("I would start with what stands out and compare it.")
        if beat.grades:
            criteria = list(engine.assessment_context(beat)["criteria"])
            met = criteria if verdict == "correct" else criteria[:1] if verdict == "partial" else []
            beat = accept_assessment(engine, beat, json.dumps({
                "verdict": verdict, "reason": "demonstrated" if verdict == "correct" else "missing",
                "metCriteria": met, "missingCriteria": [c for c in criteria if c not in met],
                "misconception": "", "intent": "answer", "evidence": "", "navigationTarget": "",
                "learnerQuestion": "", "formSlip": "", "credits": [],
            }))
    else:
        raise AssertionError("the lesson never reached its recap")
    return [floor for floor in floors if floor]


LESSONS = [(name, learner, first) for name in ("describe-image", "read-aloud")
           for learner in LEARNERS for first in (False, True)]


@pytest.mark.parametrize(("name", "learner", "first"), LESSONS)
def test_no_floor_holds_more_than_one_teaching_move(name: str, learner: str,
                                                    first: bool) -> None:
    floors = walk(name, learner, first=first)
    assert len(floors) > 3
    for floor in floors:
        assert sum(teaching(beat) for beat in floor) <= 1, [
            beat.card.splitlines()[0] for beat in floor
        ]


@pytest.mark.parametrize(("name", "learner", "first"), LESSONS)
def test_a_response_never_teaches_a_whole_next_chunk(name: str, learner: str,
                                                     first: bool) -> None:
    for floor in walk(name, learner, first=first):
        for beat in floor:
            if beat.kind in ("grade", "ack"):
                # What a response goes on to is an asking, after any chunks in passing.
                assert beat.then is None or not beat.then.points, beat.card.splitlines()[0]
                assert "TURN CARD — EXAMPLE" not in beat.card


@pytest.mark.parametrize("name", ["describe-image", "read-aloud"])
def test_every_chunk_with_a_case_is_taught_before_its_check_is_asked_on_it(name: str) -> None:
    """TCY #4: nothing is asked before it is taught. The plans carry no try-first mark, so
    every chunk's check, its case up with it, comes after that chunk's teaching."""
    plan, _source = fixture(name)
    with_case = {
        chunk.check.id: chunk.id for target in plan.targets for chunk in target.chunks
        if chunk.check is not None and chunk.check.uses and chunk.check.uses != "learner"
    }
    assert with_case, "the plan has chunks whose check works on a case"
    opened: set[str] = set()
    for floor in walk(name, "mixed"):
        for beat in floor:
            then = beat.then
            if then is None or then.check is None or then.check["id"] not in with_case:
                continue
            if then.check["id"] in opened:
                continue
            opened.add(then.check["id"])
            # The first asking: after its chunk's teaching, in the same turn, on its case.
            assert then.purpose == "check" and then.why == "", then.check["id"]
            assert then.chunk_id == with_case[then.check["id"]] and then.points
            assert then.case is not None
    assert opened == set(with_case)


@pytest.mark.parametrize("name", ["describe-image", "read-aloud"])
def test_a_check_the_document_sets_to_be_tried_first_opens_on_its_case(name: str) -> None:
    plan, _source = fixture(name)
    with_case = {
        chunk.check.id: chunk.id for target in plan.targets for chunk in target.chunks
        if chunk.check is not None and chunk.check.uses and chunk.check.uses != "learner"
    }
    opened: set[str] = set()
    for floor in walk(name, "mixed", first=True):
        for beat in floor:
            then = beat.then
            if then is None or then.check is None or then.check["id"] not in with_case:
                continue
            if then.check["id"] in opened:
                continue
            opened.add(then.check["id"])
            # The first asking: before any teaching of its chunk, on its case.
            assert then.purpose == "check_first" and then.why == "case", then.check["id"]
            assert then.chunk_id != with_case[then.check["id"]] or not then.points
            assert then.case is not None
    assert opened == set(with_case)


@pytest.mark.parametrize("name", ["describe-image", "read-aloud"])
def test_a_first_try_that_misses_is_taught_from_and_the_lesson_goes_on(name: str) -> None:
    taught = [
        beat for floor in walk(name, "mixed", first=True) for beat in floor
        if beat.taught is not None
    ]
    assert taught
    for beat in taught:
        assert beat.decision is not None and beat.decision.action == "acknowledge"
        assert "now you teach it from what they found" in beat.card
        assert "TEACH, from their answer" in beat.card and beat.taught.points
        # Its notes may go up in this turn.
        assert {item.id for item in beat.taught.board} <= {item.id for item in beat.board}


def test_read_aloud_s_first_check_is_in_the_place_turn_after_the_gist() -> None:
    """Read Aloud's first part asks nothing (brief chunks only): the place turn says them in
    passing with the gist, their notes up whole, and goes on in the same turn to t2c1,
    taught first, then its case and its question (the gates lane's turnsToFirstNewCheck was
    4 on knows-early; the bar is 3)."""
    floors = walk("read-aloud", "mixed")
    first = floors[0]
    assert [beat.kind for beat in first] == ["place"]
    place = first[0]
    assert place.then is not None and place.waits
    assert [part.chunk_id for part in place.then.briefs] == ["t1c1", "t1c2", "t1c3"]
    assert {part.of for part in place.then.briefs} == {"What Read Aloud is and why it matters"}
    assert place.whole == {"t1c1b1", "t1c2b1", "t1c3b1"}
    assert place.then.check["id"] == "t2c1k" and place.then.why == ""
    assert place.then.chunk_id == "t2c1" and place.then.points
    card = place.card
    assert card.index("THE GIST") < card.index("IN PASSING FIRST") < card.index("CHECK t2c1k")


def test_describe_image_s_first_check_is_in_the_place_turn() -> None:
    """The owner's opening claims t1c2's main idea: the place turn says t1c1 in passing and
    asks t1c2's check on the bar chart, in the same turn."""
    claimed = ({"criterion": "t1c2k.1", "quote": "the main features of an image",
                "kind": "claimed"},)
    floors = walk("describe-image", "mixed", claims=claimed)
    (place,) = floors[0]
    assert place.kind == "place" and place.waits and place.then.check["id"] == "t1c2k"
    assert place.then.why == "claimed" and [b.chunk_id for b in place.then.briefs] == ["t1c1"]


def test_a_chunk_s_treatment_comes_from_its_sections_not_from_having_a_check() -> None:
    """Live, 5 Nov 2026 (session c97eccc0): chunks with no check of their own were said in
    passing whatever their sections, so in-depth material went by in one long floor before
    any try. A chunk the plan only states (brief or reference sections) that nothing checks
    is said in passing; a chunk of a section taught in depth is taught, check or none."""
    plan = stored("describe-image")
    step = next(t for t in plan["targets"] if t["id"] == "t3")
    step["chunks"][1]["check"] = None  # t3c2: in depth, its check gone on review
    lesson = BlueprintV3.model_validate(plan)
    chunks = {c.id: c for t in lesson.targets for c in t.chunks}
    assert all(chunks[c].said_in_passing for c in ("t2c1", "t2c2", "t2c3"))
    assert not chunks["t3c2"].said_in_passing
    assert chunks["t1c1"].said_in_passing  # a brief section's chunk, as the plan states it
    # A chunk nothing checks on a practice section (the worked example's) is in passing too.
    practice = next(t for t in plan["targets"] if t["id"] == "t2")
    practice["chunks"][0]["points"][0]["cites"] = ["P65"]
    assert BlueprintV3.model_validate(plan).target("t2").chunks[0].said_in_passing
    mixed = next(t for t in plan["targets"] if t["id"] == "t2")
    mixed["chunks"][0]["points"][0]["cites"] = ["P13", "P11"]  # brief and in depth
    assert not BlueprintV3.model_validate(plan).target("t2").chunks[0].said_in_passing
    # Read outside a plan there are no sections: a chunk nothing checks is said in passing.
    alone = Chunk.model_validate(plan["targets"][2]["chunks"][1])
    assert alone.said_in_passing


@pytest.mark.parametrize("learner", list(LEARNERS))
def test_an_in_depth_chunk_with_no_check_is_taught_whole_never_in_passing(learner: str) -> None:
    plan = stored("describe-image")
    step = next(t for t in plan["targets"] if t["id"] == "t3")
    step["chunks"][1]["check"] = None
    lesson = BlueprintV3.model_validate(plan)
    source = cut(reading("describe-image"), plan)
    engine = LessonEngine(lesson, learner_name="Asha", source=source)
    engine.open_with(lesson.opening_question, greeting="Hello Asha.")
    beat = engine.on_learner("I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    taught_whole = 0
    askings: dict[str, int] = {}
    for _ in range(300):
        while beat.task is not None:
            beat = engine._emit(engine._task_skip())
        for move in (beat.then, beat.taught):
            if move is None:
                continue
            assert "t3c2" not in {part.chunk_id for part in move.briefs}, beat.card
            if move.chunk_id == "t3c2" and move.points:
                taught_whole += 1
        header = "INTENT: answer\nTONE: warm" if beat.kind in ("place", "ack") else "TONE: warm"
        turn = finish_turn(engine, beat, f"{header}\nHere it is. What would you say?")
        if beat.kind == "recap" or engine.stage == "done":
            break
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        check = engine.pending_check
        askings[check] = askings.get(check, 0) + 1
        verdicts = LEARNERS[learner]
        verdict = verdicts[min(askings[check], len(verdicts)) - 1]
        beat = engine.on_learner("I would start with what stands out and compare it.")
        if beat.grades:
            criteria = list(engine.assessment_context(beat)["criteria"])
            met = criteria if verdict == "correct" else criteria[:1] if verdict == "partial" else []
            beat = accept_assessment(engine, beat, json.dumps({
                "verdict": verdict, "reason": "demonstrated" if verdict == "correct" else "missing",
                "metCriteria": met, "missingCriteria": [c for c in criteria if c not in met],
                "misconception": "", "intent": "answer", "evidence": "", "navigationTarget": "",
                "learnerQuestion": "", "formSlip": "", "credits": [],
            }))
    # t3c2 is taught whole, once, a move of its own, never in passing; an expert, asked
    # t3's target check at entry on their own words (t1, which t3 needs, is mastered by
    # then), passes t3's chunks with it, t3c2 among them.
    assert taught_whole == (0 if learner == "expert" else 1)


def test_a_part_said_in_passing_goes_up_whole_with_its_one_token() -> None:
    """The notes of chunks said in passing go up whole, every line at once, each with its
    one token, as the sentence or two that sum them up is heard; no line is owed a sentence
    of its own (the place turns of A/B ab-confirm2 ran 222-360 words, a sentence for every
    line of every brief note)."""
    plan, source = fixture("read-aloud")
    engine = LessonEngine(plan, learner_name="Asha", source=source)
    engine.open_with(plan.opening_question, greeting="Hello Asha.")
    beat = engine.on_learner("I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    whole = {"t1c1b1", "t1c2b1", "t1c3b1"}
    assert beat.whole == whole
    card = beat.card
    for item in whole:
        assert f"board, whole: [[{item}]]" in card and f"[[{item}.1]]" not in card
    assert "one or two sentences of your own for all of it together" in card
    tokens = " ".join(f"[[{item}]]" for item in sorted(whole))
    turn = finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{tokens} Three quick facts "
                                     "about the task are up there now. [[ask]] Which word would "
                                     "trip you?")
    assert {item.id for item in turn.reveals} >= whole
    items = {item.id: item for item in plan.board_items().values()}
    for ident in whole:
        item = items[ident]
        pieces = {f"{ident}.{item.piece_token(n)}" for n in range(1, item.pieces() + 1)}
        assert pieces <= engine.revealed, ident
    # Its lines are up: a line's own token writes nothing more.
    assert engine.reveal(beat, "t1c1b1.1") is None


def test_the_live_board_draws_a_note_said_in_passing_whole() -> None:
    import asyncio
    from types import SimpleNamespace

    from support import _Document
    from tutor_agent.lesson.live import LiveLesson

    plan, source = fixture("read-aloud")

    async def nothing(_card: str, **_: object) -> None:
        return None

    document = _Document()
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=document,
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )
    live = LiveLesson(plan, state=state, learner_name="Asha", session_seconds=None,
                      start_reply=nothing, schedule=lambda coro: coro.close(),
                      session_id="test", source=source)

    async def run() -> None:
        await live.start()
        live.user_turn("I have never tried this task.")
        live.current = accept_assessment(
            live.engine, live.current, json.dumps({"claims": [], "credits": []}),
        )
        await live.board_token("t1c2b1")

    asyncio.run(run())
    (kind, spec), *_ = [d for d in document.diagrams if d[1].get("title")]
    assert kind == "flow" and spec.get("part") is None  # the whole flow, every step at once
    assert {"t1c2b1", "t1c2b1.1", "t1c2b1.2"} <= live.engine.revealed


def test_six_chunks_taught_in_depth_with_no_check_never_share_a_floor() -> None:
    # ab-confirm3, DI tcy-feedback (and knows-early): t8's chunks taught in depth with no
    # check of their own were each a teaching turn that handed nothing over, seven in one
    # 933-word floor. Each now ends on its guided go (the policy's guide): the learner
    # finishes its example or reacts to it, met and never graded, so the next is taught in
    # a floor of its own.
    from support import _target, plan_of
    from tutor_agent.lesson.engine import TRY
    from tutor_agent.lesson.prompts import TRY_IT

    adapt = _target("s1", "Adapt the route", chunks=6, check=False, example=False,
                    document=False, target_check=True)
    plan = plan_of([adapt, _target("s2", "Next part")], stated=False)
    assert all(not chunk.said_in_passing and chunk.check is None
               for chunk in plan.targets[0].chunks)
    engine = LessonEngine(plan, learner_name="Asha")
    engine.open_with("How do you feel about describing charts?", greeting="Hello Asha.")
    beat = engine.on_learner("I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    floors: list[list[Beat]] = [[]]
    tried: list[str] = []
    for _ in range(80):
        floors[-1].append(beat)
        header = "INTENT: answer\nTONE: warm" if beat.kind in ("place", "ack") else "TONE: warm"
        turn = finish_turn(engine, beat, f"{header}\nHere it is. How would you use it?")
        if engine.target is not None and engine.target.id == "s2" or engine.stage == "done":
            break
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        assert engine.floor_open, beat.card.splitlines()[0]
        floors.append([])
        if engine.pending_kind == TRY:
            assert TRY_IT in beat.card
            tried.append(engine.pending_question)
            beat = engine.on_learner("I would follow the time order.")
            assert beat.kind == "ack" and not beat.grades
            continue
        beat = engine.on_learner("Hesitations and restarts break fluency.")
        criteria = list(engine.assessment_context(beat)["criteria"])
        beat = accept_assessment(engine, beat, json.dumps({
            "verdict": "correct", "reason": "demonstrated", "metCriteria": criteria,
            "missingCriteria": [], "misconception": "", "intent": "answer",
            "evidence": "Hesitations and restarts break fluency.", "navigationTarget": "",
            "learnerQuestion": "", "formSlip": "", "credits": [],
        }))
    else:
        raise AssertionError("the lesson never left s1")
    # Six chunks, each taught in a floor of its own that ends on its guided go; the target
    # check follows the sixth in a turn of its own.
    assert len(tried) == 6
    for floor in floors:
        assert sum(teaching(beat) for beat in floor) <= 1, [
            beat.card.splitlines()[0] for beat in floor
        ]
