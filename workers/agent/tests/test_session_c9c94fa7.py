"""Live session c9c94fa7 (5 Nov 2026, Describe Image, the redesign build rd/integration
c8fb626), replayed offline on its own plan: ``fixtures/plans/describe-image-c9c94fa7-t1t6.v3
.json`` is the plan the session taught, cut to t1-t6, and the engine reads the document the
plan was compiled from (``fixtures/documents/PTE_Describe_Image_Lesson_2026.json``, its
blocks), as the session did. The learner's words, the tutor's turns as the model wrote them
and what the voice delivered of them are the session's transcript ledger's
(``fixtures/sessions/c9c94fa7.ledger.json``, by the ledger's turn numbers), and the
assessor's verdicts are its brain trace's. Each test holds the structure a defect that
session found broke; none reads the tutor's words for taste.

- The deciding check asked again and again (ledger 11.1-14.1). t2k, the deciding check,
  was met with a hint after a misconception (11.0), asked again, answered right after help
  and asked afresh at once on the one case it has. A miss is met once now: 11.0's
  misconception is set right and taught at 12.1, t2 ends shown, flagged retrieve, and the
  lesson goes on to t3's case; t2k is never asked again in a row, so the session's 14.0
  and 14.1 are never reached.
- Praise, and a credit for words never said, with praise off (ledger 12.1). The response
  to a misconception (t2m2), their question over 11.1 answered first, opened "No need to
  apologise, and the question is a sensible one to ask before you record" and said "You
  were looking in the right place when you went after the dates on the image"; their
  answer named no date and met nothing. The card holds praise back itself, their question
  included, credits only what MET lists, and every card holds the tutor to what the learner
  said.
- A check that recorded half of its question (ledger 18.1). The board's question line held
  both sentences of "Plan the whole speaking route ... Then give me your first sentence
  ...", read from the turn's own text, which carries its marks; the check, and the notes'
  Quick check after it, held the last sentence, read from the transcript LiveKit reported,
  which has none: no [[ask]], no case token, so the turn's last sentence. The check now
  reads the hand-over from the text the voice said with its marks.
- A question line that repeated its case, retold (ledger 2.1). The place turn pointed to
  t1c1kc, then wrote "[[ask]] This learner has a chart with four regions ... then stop.
  Going by how the task works, is that a good plan, ...?": the case in the tutor's own
  words after the mark, which code cannot tell from an asking without reading a
  paraphrase, so the line wrote the case again under the case. The system message's own
  examples put a setting after [[ask]]. The card and the examples now put whatever is said
  of the case before the mark, at the question's own first sentence, and an asking begins
  after a sentence past the mark that points to its case.
- The tutor's own glosses of a line (ledgers 8.1, 20.1, 22.0, 4.1): "The axis labels tell
  you what the two sides of the image are measuring", "the main feature, the biggest thing
  in the image", "Two things score your answer here". The board rule asked the sentence
  after a note, and after each line of a list, to say what the material says of it and
  what the note does not; where the material says nothing more of a line than its own
  words, only a meaning of the tutor's own was left to say. Such a line is now said in
  its own words, in context; since the owner's document rule (11 Nov 2026) the tutor
  explains it naturally from what it knows, as a teacher would, and claims nothing about
  the exam that the material does not give ("Two things score your answer here" is such a
  claim).
- A place turn that gave the answer of the check it then asked (ledger 2.1): "You pick the
  main features, show how they relate, and organise them into a short spoken description",
  then t1c1k on its case. The card said "explain nothing of the idea first" and named no
  idea; HELD BACK named only what later chunks teach; and the gist, which the card asked
  to be said first, holds "focusing on the main features and relationships". A check asked
  before its teaching now holds back what a good answer shows, by the criteria on its card,
  the gist included.
- The pen's marks right of their words, and past the end of their line (ledger 20.1,
  screenshots 06 and 11). A mark on words already written was placed by a character-width
  estimate of the handwriting: "intro –", the end of its line, went past the line's end,
  and "From that case," and each slot of the route notes right of their words and wider.
  The stroke now carries its line and the phrase's place in it, and the browser lays it on
  the measured ink (``apps/web/tests/board-pen-anchor.test.tsx``).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import documents
from support import InkPublisher, judgment
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.expression import expression_text
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.board_speech import asked_text
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.pedagogy.session import SessionPolicy
from tutor_agent.lesson.prompts import (
    _NO_PRAISE,
    ASK_AFTER_CASE,
    EXPRESSION_RULE,
    HELD_UNTIL_TRIED,
    RESPOND_NO_PRAISE,
    THEIR_WORDS,
    TUTOR_SYSTEM,
    WRONG_FIRST,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PLAN = FIXTURES / "plans" / "describe-image-c9c94fa7-t1t6.v3.json"
LEDGER = json.loads((FIXTURES / "sessions" / "c9c94fa7.ledger.json").read_text("utf-8"))
DOCUMENT = "PTE_Describe_Image_Lesson_2026"
#: Each turn of the ledger, by its number: who spoke, what was written and what was heard.
TURNS: dict[str, dict[str, str]] = LEDGER["turns"]
#: Each graded answer as the session's assessor read it (its brain trace's assess lines):
#: the verdict, the criteria it credited when it was partial, and the misconception named.
VERDICTS: dict[str, dict[str, Any]] = {
    "4.0": {"verdict": "partial", "met": ["t1c1k.2"]},
    "6.0": {"verdict": "correct"},
    "8.0": {"verdict": "incorrect", "intent": "dont_know", "reason": "non_answer"},
    "10.0": {"verdict": "correct"},
    "11.0": {"verdict": "incorrect", "reason": "misconception", "misconception": "t2m2"},
    "16.0": {"verdict": "correct"},
    "17.0": {"verdict": "correct"},
    "18.0": {"verdict": "correct"},
    "20.0": {"verdict": "partial", "met": ["t4c1k.1", "t4c1k.3"], "reason": "misconception",
             "misconception": "t4m1"},
    "21.0": {"verdict": "correct"},
}
#: The session's turns in order, from the place turn on. 11.1 was cut short by the
#: learner's question (12.0), which the assessor read as a question with 11.0's answer.
#: t2 ends at 12.1, which sets 11.0's misconception right and goes on to t3's case as 16.1
#: did (``SPOKEN_12_1``), and 17.0 answers that.
ORDER = (
    "2.1", "4.0", "4.1", "6.0", "6.1", "8.0", "8.1", "10.0", "10.1", "11.0", "11.1", "12.0",
    "12.1", "17.0", "17.1", "18.0", "18.1", "20.0", "20.1", "21.0", "21.1", "22.0",
)
#: 12.1 as this build has it: their question answered as the session answered it, 11.0's
#: misconception set right, then on to t3's case in 16.1's words.
SPOKEN_12_1 = (
    TURNS["12.1"]["text"].split("  [[highlight:")[0]
    + "  The tense comes from the time period, never from whether numbers appear. "
    "[[answered]]  " + TURNS["16.1"]["text"].split("  ", 1)[1]
)


#: The tutor's turns this build speaks otherwise than the session did.
SPOKEN = {"12.1": SPOKEN_12_1}


def plan() -> BlueprintV3:
    """The session's plan, its case checks marked as the document's try-first questions
    (``try_first``), so the replay opens each on its case as the session did."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    taught = BlueprintV3.model_validate(json.loads(PLAN.read_text(encoding="utf-8")))
    for target in taught.targets:
        for chunk in target.chunks:
            if chunk.check is not None and chunk.check.case is not None:
                object.__setattr__(chunk.check, TRY_FIRST, True)
    return taught


def _as_the_session(engine: LessonEngine) -> LessonEngine:
    """No target asked again between targets, as the session's lesson asked none."""
    engine.session = SessionPolicy(replace(engine.policy.config, retrieval_per_target=0))
    return engine


def engine(*, retrieval: bool = False) -> LessonEngine:
    lesson = LessonEngine(plan(), source=documents.source(DOCUMENT, "blocks"),
                          learner_name="Asha")
    return lesson if retrieval else _as_the_session(lesson)


def _spoken(text: str) -> str:
    return f"INTENT: answer\nTONE: warm\n{text}"


def _assessed(lesson: LessonEngine, beat: Beat, verdict: str, *, met: list[str] | None = None,
              asked: str = "", **read: str) -> Beat:
    """``beat`` assessed as the session's assessor read it: ``met``, when given, the
    criteria it credited and the rest missing; ``asked``, a question the learner asked."""
    judged = json.loads(judgment(lesson, beat, verdict, **read))
    if met is not None:
        criteria = judged["metCriteria"] + judged["missingCriteria"]
        judged["metCriteria"] = met
        judged["missingCriteria"] = [c for c in criteria if c not in met]
    if asked:
        judged["learnerQuestion"] = asked
    return accept_assessment(lesson, beat, json.dumps(judged))


def _heard(lesson: LessonEngine, said: str) -> Beat:
    """The learner's words of the ledger's turn ``said``, assessed as the session's were."""
    words = TURNS[said]["text"]
    if said == "12.0":
        # Their question over 11.1, read with 11.0's answer: the hint stands, and their
        # question is answered first in the same turn (12.1).
        return _assessed(lesson, lesson.on_learner(words), "question", intent="question",
                         reason="question", asked=words)
    return _assessed(lesson, lesson.on_learner(words), **VERDICTS[said])


def _to(lesson: LessonEngine, turn: str) -> Beat:
    """The session replayed in the engine up to the tutor's ``turn``, not yet spoken: every
    tutor turn before it heard as the session spoke it, every answer assessed as it was."""
    lesson.open_with(lesson.blueprint.opening_question, greeting=TURNS["1.0"]["text"])
    beat = lesson.on_learner(TURNS["2.0"]["text"])
    beat = accept_assessment(lesson, beat, json.dumps({"claims": [], "credits": []}))
    finished = None
    for at in ORDER:
        if TURNS[at]["who"] == "learner":
            beat = _heard(lesson, at)
            continue
        if at == "22.0":
            assert finished is not None and finished.next_beat is not None
            beat = finished.next_beat
        if at == turn:
            return beat
        if at == "11.1":
            finished = finish_turn(lesson, beat, _spoken(TURNS[at]["heard"]), interrupted=True)
        else:
            finished = finish_turn(lesson, beat, _spoken(SPOKEN.get(at, TURNS[at]["text"])))
    raise AssertionError(f"no turn {turn}")


# -- 14.1: a right answer after help, asked again at once ------------------------------------


def test_12_1_a_miss_on_the_deciding_check_is_set_right_once_and_never_asked_again() -> None:
    lesson = engine()
    beat = _to(lesson, "12.1")
    decision = beat.decision
    # 11.0's misconception on t2k, the deciding check, with their question over 11.1
    # answered first: set right and taught, the answer shown.
    assert decision is not None and decision.action == "correct"
    assert decision.result == "shown" and beat.question_id == "t2k"
    # The lesson goes on to t3's first case: t2k is not asked again on the book chart, and
    # nothing on the card asks for it.
    then = beat.then
    assert then is not None and then.check_id == "t3c1k" and then.target.id == "t3"
    assert "CHECK t2k" not in beat.card and "You asked this check before" not in beat.card
    assert "never put the question again" in beat.card
    finish_turn(lesson, beat, _spoken(SPOKEN_12_1))
    state = lesson.states["t2"]
    assert state.check("t2k").asked == 1
    # t2 ends shown, flagged for retrieval: its unaided chance comes later.
    assert state.done and state.status == "shown" and state.flagged("retrieve")
    assert lesson.pending_check == "t3c1k"


def test_12_1s_shown_target_comes_back_as_a_retrieval_once_two_targets_end_after_it(
) -> None:
    """With retrieval on, as production runs it: t2 ended shown at 12.1, and once t3 and
    t4 end after it, its target check is due to be asked again, a retrieval, before the
    mastered t1."""
    lesson = engine(retrieval=True)
    beat = _to(lesson, "12.1")
    finish_turn(lesson, beat, _spoken(SPOKEN_12_1))
    t2 = lesson.states["t2"]
    assert t2.status == "shown" and lesson.pending_check == "t3c1k"
    ended = {
        t: replace(lesson.states[t], status="mastered", stage="done",
                   started_at=t2.closed_at, closed_at=t2.closed_at)
        for t in ("t3", "t4")
    }
    assert lesson.session.due_retrieval(lesson.targets, {**lesson.states, **ended}) == "t2"


# -- 12.1: praise, and a credit for words they never said, with praise off ------------------


def test_12_1s_correction_card_holds_praise_back_and_credits_nothing_met_never_listed(
) -> None:
    lesson = engine()
    beat = _to(lesson, "12.1")
    decision = beat.decision
    # t2m2 set right, with their question over 11.1 answered first: praise not allowed.
    assert decision is not None and decision.action == "correct"
    assert not decision.praise_allowed and not beat.allows_praise
    assert 'THEY ALSO ASKED: "Sorry to cut in.' in beat.card
    # The card holds praise back itself, in what it answers of their question too ...
    assert RESPOND_NO_PRAISE in beat.card
    assert "nor a question they asked or how they asked it" in RESPOND_NO_PRAISE
    # ... and their answer met nothing (no MET): nothing in it is called on the right track.
    assert "\nMET:" not in beat.card and WRONG_FIRST in beat.card
    assert "with no MET, call nothing in it right or on the right track" in WRONG_FIRST
    assert "anything in it that was on the right track" not in beat.card
    # What they said or went after is what their words hold: they named no date.
    assert THEIR_WORDS in beat.card
    assert "date" not in TURNS["11.0"]["text"] + TURNS["12.0"]["text"]
    # A right answer's response, whose praise the gate allows, carries no such line.
    allowed = _to(engine(), "17.1")
    assert allowed.allows_praise and RESPOND_NO_PRAISE not in allowed.card


def test_the_labelling_rule_calls_what_12_1_said_of_their_question_and_their_answer_praise(
) -> None:
    rule = " ".join(EXPRESSION_RULE.split())
    assert "a way of answering, a question they asked)" in rule
    assert "'That's a sensible question to ask.'" in rule
    assert "'You were looking in the right place.'" in rule
    no_praise = " ".join(_NO_PRAISE.split())
    assert "a way of answering or a question they asked" in no_praise
    assert "'a sensible question to ask'" in no_praise
    labelled = (
        "<praise>No need to apologise, and the question is a sensible one to ask before you "
        "record.</praise><speech>There is a rule about silence at the start of your "
        "recording.</speech><praise>You were looking in the right place when you went after "
        "the dates on the image.</praise><speech>What decides the tense in that "
        "case?</speech>"
    )
    spoken = expression_text(labelled, praise_allowed=False)
    assert "sensible" not in spoken and "right place" not in spoken


def test_every_card_of_the_session_holds_the_tutor_to_the_learners_own_words() -> None:
    for turn in ("2.1", "4.1", "6.1", "8.1", "10.1", "12.1", "17.1", "18.1", "20.1",
                 "21.1", "22.0"):
        card = _to(engine(), turn).card
        assert card.count(THEIR_WORDS) == 1, turn
        assert card.index(THEIR_WORDS) < card.index("\nLANGUAGE:"), turn


# -- 18.1: a check that records half of its question -------------------------------------


def _live() -> tuple[LiveLesson, InkPublisher]:
    publisher = InkPublisher()
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    live = LiveLesson(
        plan(), state=state, learner_name="Asha", session_seconds=None, start_reply=nothing,
        schedule=lambda coro: coro.close(), session_id="test", on_complete=nothing, known=[],
        source=documents.source(DOCUMENT, "blocks"),
    )
    _as_the_session(live.engine)
    return live, publisher


async def _chunks(text: str) -> AsyncIterator[str]:
    yield text


async def _speak_live(live: LiveLesson, beat: Beat, turn: str) -> None:
    """The ledger's ``turn`` through the live stream as the session spoke it: every token
    the voice carries drawn as it is heard, and the turn's end reported with what the
    session's transcript held, the text the learner heard with its marks stripped."""
    live.current = beat
    await live.prepare_turn(beat)
    said = "".join([part async for part in live.stream(_chunks(TURNS[turn]["text"]),
                                                        labelled=False)])
    for token in re.findall(r"\[\[(.+?)\]\]", said):
        await live.board_token(token)
    await live.tutor_final(TURNS[turn]["heard"], interrupted=False, owner=beat)


def _line(publisher: InkPublisher) -> str:
    """The question line, its wrapped lines read on: the last one the board holds."""
    rows = [" ".join(c["text"].split()) for _at, batch in publisher.boards for c in batch
            if c.get("op") == "text"]
    board = " ".join(rows)
    return board[board.rindex("Question:"):]


#: 18.1's asking, both of its sentences: the question line the session drew.
ASKED_18_1 = (
    "Plan the whole speaking route on it in ideas and key words, in this order: your "
    "introduction, the main feature, the comparison or exception, and your conclusion. Then "
    "give me your first sentence, written out in full and ready to say."
)


def test_18_1s_check_opens_on_the_whole_asking_its_question_line_holds() -> None:
    live, publisher = _live()
    beat = _to(live.engine, "18.1")
    assert beat.then is not None and beat.then.check_id == "t4c1k"
    # The session's transcript of 18.1 holds no mark: neither [[ask]] nor t4c1kc's token.
    assert "[[" not in TURNS["18.1"]["heard"]
    asyncio.run(_speak_live(live, beat, "18.1"))
    assert _line(publisher) == f"Question: {ASKED_18_1}"
    # The check, and what the notes print as its Quick check, hold the same asking.
    assert live.engine.pending_check == "t4c1k"
    assert live.engine.pending_question == ASKED_18_1
    assert live.engine.checks_asked()[-1]["question"] == ASKED_18_1


def test_a_turn_settled_with_its_marked_text_or_its_transcript_hears_one_asking() -> None:
    """The engine reads the hand-over from the marked text when it has it, and from the
    transcript otherwise: the lab's turn, which is its marked text, hears the same."""
    lesson = engine()
    beat = _to(lesson, "18.1")
    finish_turn(lesson, beat, _spoken(TURNS["18.1"]["text"]))
    assert lesson.pending_question == ASKED_18_1


# -- 2.1: the question line repeats the case, retold ------------------------------------------

#: 2.1's question, the asking alone.
ASKED_2_1 = (
    "Going by how the task works, is that a good plan, and what would you change about it?"
)


def _retold_before_the_mark(text: str) -> str:
    """2.1 as the card now asks for it: its retelling of t1c1kc said before [[ask]]."""
    return text.replace("[[ask]] This learner has", "This learner has").replace(
        "then stop. Going by", "then stop. [[ask]] Going by",
    )


def test_2_1s_card_and_examples_put_the_ask_mark_after_anything_said_of_the_case() -> None:
    beat = _to(engine(), "2.1")
    assert beat.kind == "place" and beat.then is not None and beat.then.check_id == "t1c1k"
    # The session's turn retold the case in its own words after the mark.
    assert "[[ask]] This learner has a chart" in TURNS["2.1"]["text"]
    # The card asks for the mark at the question's own first sentence, after the case.
    assert f"in a sentence of its own after that one, {ASK_AFTER_CASE}." in beat.card
    assert f"Ask it in a sentence of its own, {ASK_AFTER_CASE}." in beat.card
    assert "not even in your own words" in ASK_AFTER_CASE
    # The system message's own examples point to the case before the mark, never after it,
    # and the case is the lesson's own.
    examples = TUTOR_SYSTEM.split("THREE TURNS FROM ANOTHER LESSON", 1)[1]
    assert "Your friend's party" not in examples
    assert ("<speech>[[x1kc]] It's up on the board for you now.</speech> <speech>[[ask: "
            "Which") in examples
    assert ("<speech>[[x2kc]] The lesson's next case is up there now.</speech> <speech>[[ask: "
            "Which") in examples


def test_2_1_spoken_as_the_card_asks_writes_and_hears_the_question_alone() -> None:
    lesson = engine()
    beat = _to(lesson, "2.1")
    finished = finish_turn(lesson, beat, _spoken(_retold_before_the_mark(TURNS["2.1"]["text"])))
    (line,) = [item.text for item in finished.reveals if item.id.startswith("ask")]
    assert line == f"Question: {ASKED_2_1}"
    assert lesson.pending_question == ASKED_2_1


def test_an_asking_begins_after_a_sentence_that_points_to_its_case_past_the_mark() -> None:
    """A mark put before the sentence that points to the case: the asking begins after
    that sentence, as it does with no mark at all."""
    said = (
        "[[ask]] [[t1c1kc]] Here's a made-up learner to practise on. "
        f"{ASKED_2_1}"
    )
    assert asked_text(said, (), ("t1c1kc",)) == ASKED_2_1
    # A question that is itself the sentence with the token stays whole.
    assert asked_text(f"[[ask]] [[t1c1kc]] {ASKED_2_1}", (), ("t1c1kc",)) == ASKED_2_1
    # Without the case's tokens nothing is cut: the mark begins the asking.
    assert asked_text(said, ()) == f"Here's a made-up learner to practise on. {ASKED_2_1}"


# -- 8.1, 20.1, 22.0, 4.1: the tutor's own glosses of a line --------------------------------


def test_8_1s_lines_the_material_says_nothing_more_of_are_explained_in_context() -> None:
    """8.1 wrote t2c1's list "What to read" line by line, and said "The axis labels tell you
    what the two sides of the image are measuring", a purpose the document never gives: it
    says only "Read the title, axis labels, units, legend and time period" (P23). The board
    rule asked each line to say what the material says of it, and a sentence to say what
    the note does not; for a line the material says nothing more of, only a meaning of the
    tutor's own was left to say."""
    beat = _to(engine(), "8.1")
    assert '[[t2c1b2.2]] "Axis labels"' in beat.card
    p23 = dict(engine().document_blocks())["P23"]
    assert "axis labels" in p23 and "measur" not in p23.split("Answer three questions")[0]
    rules = " ".join(TUTOR_SYSTEM.split())
    assert "your sentence says what the material says beyond the note" in rules
    assert "your sentence says what the note does not" not in rules
    # The owner's document rule (11 Nov 2026, CLAUDE.md, AGENTS.md invariant 5): where the
    # material says nothing more of a note, the tutor explains it naturally from what it
    # knows, as a teacher would, and claims nothing about the exam it does not give.
    assert ("Where the material says nothing more of it than the note itself, your sentence "
            "puts the note's own words in context and explains them naturally from what you "
            "know (what it is, what it is for), claiming nothing about the exam that the "
            "material does not give.") in rules
    assert ("or, where the material says nothing more of a line, its own words in context, "
            "explained as a teacher would; never a bare line read off the board.") in rules
    # The session's one system message holds it.
    live, _publisher = _live()
    assert "where the material says nothing more of a line" in " ".join(
        live.instructions().split())


# -- 2.1: the place turn gave t1c1k's answer before asking it ----------------------------------


def test_2_1s_place_card_holds_t1c1ks_answer_back_from_the_gist_and_the_whole_turn() -> None:
    """2.1 said "You pick the main features, show how they relate, and organise them into a
    short spoken description" (P11, which the system message holds, and the gist's
    "focusing on the main features and relationships") before t1c1k, whose answer that is,
    was asked on its case. HELD BACK named only what later chunks teach."""
    beat = _to(engine(), "2.1")
    then = beat.then
    assert then is not None and then.purpose == "check_first" and not then.points
    assert "main features and relationships" in engine().blueprint.gist
    # What a good answer shows is on the card, and held back by name, the gist included.
    assert "selecting main features, showing relationships" in beat.card
    assert HELD_UNTIL_TRIED in beat.card
    assert "not in a gist, a bridge or a link to their words" in HELD_UNTIL_TRIED
    gist = next(line for line in beat.card.splitlines() if line.startswith("THE GIST"))
    assert gist.endswith(
        "Leave out of it whatever the first move holds back until they have tried it.")
    # A check asked after its teaching holds nothing back that way (4.1 asks t1k).
    taught = _to(engine(), "4.1")
    assert taught.then is not None and taught.then.check_id == "t1k"
    assert HELD_UNTIL_TRIED not in taught.card


# -- 20.1: the pen's marks right of their words, and past the end of a line ---------------


#: The route notes 20.1 talked through, as the session's board wrote them: the board's own
#: work, whatever wrote the words (the session's t4c1x1 was made for the lesson, and the
#: fixture now holds the document's words there).
ROUTE_NOTES_20_1 = (
    "Route notes for a chart on holiday accommodation: intro – accommodation by UK nation, "
    "2010; main – hotels highest everywhere; exception – caravans unusually high in Northern "
    "Ireland; conclusion – hotels dominate."
)


def test_20_1s_pen_marks_carry_their_line_and_place_for_the_browser_to_measure() -> None:
    """20.1 talked t4c1x1 through with a mark on each slot of the route notes. Each stroke
    was placed by a character-width estimate: "intro –", the end of its line, past the
    line's end, and the others right of their words. Each now carries its line and the
    phrase's place in it, which the browser lays the stroke on (``anchoredStroke``)."""
    sent: list[dict[str, Any]] = []

    async def publish_board(commands: list[dict[str, Any]], replace: bool = False) -> None:
        del replace
        sent.extend(commands)

    board = ContinuousBoard(SimpleNamespace(publish_board=publish_board))
    marked = [token.split(":", 1)[1].strip()
              for token in re.findall(r"\[\[(highlight: [^\]]+)\]\]", TURNS["20.1"]["text"])]
    assert marked[0] == "intro –" and "hotels dominate" in marked

    async def run() -> list[bool]:
        await board.write(ROUTE_NOTES_20_1)
        return [await board.mark("highlight", phrase) for phrase in marked]

    placed = asyncio.run(run())
    lines = {c["text"]: c for c in sent if c.get("op") == "text"}
    strokes = [c for c in sent if c.get("op") == "highlight"]
    assert len(strokes) == sum(placed) and strokes
    for stroke in strokes:
        on = stroke["on"]
        line = lines[on["text"]]
        assert (on["x"], on["y"], on["fontSize"]) == (line["x"], line["y"], line["fontSize"])
        phrase = on["text"][on["at"]:on["at"] + on["length"]]
        assert phrase in marked
    intro = next(s for s in strokes if s["on"]["text"].endswith("intro –"))
    assert intro["on"]["at"] + intro["on"]["length"] == len(intro["on"]["text"])
