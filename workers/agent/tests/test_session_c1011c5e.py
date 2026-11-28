"""Live session c1011c5e (5 Nov 2026, Describe Image, the redesign build c585359), replayed
offline on its own plan: ``fixtures/plans/describe-image-c1011c5e-t1t7.v3.json`` is the plan
the session taught, cut to t1-t7, and the engine reads the document the plan was compiled
from (``fixtures/documents/PTE_Describe_Image_Lesson_2026.json``, its blocks), as the session
did. The learner's words and the assessor's verdicts are the session's, and the tutor's turns
are spoken as the session spoke them (the transcript ledger's turn numbers are named below).
Each test holds the structure a defect that session found broke; none reads the tutor's words
for taste.
Nothing in a plan is made for the lesson now: the fixture holds the document's own words
where the session's plan held a case or an example made for it, on the same ids, and a
turn below that read a made case aloud reads the document's in its place. The made examples
that retold the document's chart wrongly are ``test_compile_c1011c5e``'s.

- "Today's material gives no rule" for what it rules on (ledger 13.1). Asked "if I am silent
  for 5 seconds at the start, is that okay?", the tutor said the material gives no rule for
  five seconds at the start, and wrote "short silence at start: no rule given". P33 says
  that more than three seconds of silence stops the recording. The live session's system
  message never held THE DOCUMENT SAYS, which the lab's always did: the tutor answered the
  exam question with only what the card held, and P33 is t6's. The system message now
  holds the document's teaching text, every target's, practice keys still withheld.
- The question line cut short, or not written (ledgers 8.1, 10.1). 8.1 pointed to t2c4kc
  and asked in two sentences, "Read it, and tell me whether it sounds like what a
  top-scoring response sounds like, and why. Point to the words that decide it for you.";
  code marked the hand-over at its last sentence, and the line, the check and the notes'
  Quick check held "Point to the words that decide it for you." alone. 10.1 pointed to
  t2kc, read the case's own question aloud and asked "Answer both of those for your
  friend."; the live stream had already spoken the case's question, the held last
  sentence asked no question, and nothing was marked: no line went up, and the check
  opened on the case's question. A turn that points to the case it hands over on now
  holds what follows that sentence, and its hand-over begins there, past the case read
  aloud.
- A picture up 80 seconds before it was pointed to (ledger 19.0). M1, t3c2's example (a
  chunk taught whole), waits off the board for the token of the sentence that points to
  it. The ack turn before it (18.1) ended with the lesson on t3c2, and its end showed the
  step's media while the ack beat was still the current one, whose turn offered no
  picture: M1 went up then, and by its token two lists had pushed it off the screen. What
  waits for a token is now read from the beat the lesson has gone on to as well.
- Praise with praise off (ledgers 16.0, 2.1, 4.1, 8.1). 15.0 was a misconception on t3k,
  asked first; 15.1 met it in a sentence, and t3c1 was taught in a turn code started
  (16.0), on a TEACH card that carried the answer as what the learner last told about
  themselves and said nothing of praise, while the beat allowed it. It opened "Reading
  every label before you speak comes from a good place, Asha. You don't want to miss
  anything, and that care is worth having." A turn code starts right after an answer the
  praise gate held praise back from now holds praise back too, and its card says so; the
  labelling rule and the card rules name commending what they noticed, or the care or
  motive behind what they did, and call "You put your finger on it" (4.1), "a fair first
  guess" (8.1) and "a very useful thing to have noticed" (2.1) praise.
- A meaning the material never gives (ledger 2.1): "The chart is academic, which means it
  shows data or information clearly and factually". The document says only "an academic
  visual such as a graph, chart, table, map, diagram or photograph" (P11). The board rule
  asked for the sentence after each note to say "what it means", and the rule that keeps
  to the material's meaning named no definition among what is never added. The board rule
  now asks for what the material says of the note. Since the owner's document rule (11 Nov
  2026, CLAUDE.md and AGENTS.md invariant 5) the tutor explains the material naturally from
  its own knowledge, so a meaning of its own is teaching, said as its own; what is never
  added is a claim about the exam on top of the material.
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
from tutor_agent.expression import expression_praise_allowed, expression_text
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.pedagogy.session import SessionPolicy
from tutor_agent.lesson.prompts import (
    _NO_PRAISE,
    DOCUMENT_MARK,
    EXPRESSION_RULE,
    FIRST_TRY_UNMET,
    KEEP_TO_THE_MEANING,
    PLACE_NO_PRAISE,
    TEACH_NO_PRAISE,
    TUTOR_SYSTEM,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-c1011c5e-t1t7.v3.json"
)
DOCUMENT = "PTE_Describe_Image_Lesson_2026"
#: The learner's words, by the ledger's turn.
SAID = {
    "2.0": (
        "A little, at work I sometimes explain sales charts, but I always just read the "
        "numbers out one by one and people lose interest."
    ),
    "4.0": (
        "Because the task is to explain the chart, not to read it out. I guess the learner "
        "should just describe what the picture is about."
    ),
    "6.0": (
        "I'd tell them: you get an academic image, like a graph, chart, table, map, diagram "
        "or photo, and it stays on screen while you speak. You don't read the labels one by "
        "one; you pick the main features, show how they relate and organise that into a short"
        " spoken description. There are usually five or six of them, you get 25 seconds to "
        "study the image and 40 seconds to speak, it counts for speaking only, and there's "
        "partial credit."
    ),
    "8.0": (
        "Sorry, I don't know. It sounds fine to me, it talks about the categories."
    ),
    "10.0": (
        "No, it doesn't sound like a top response. The words that decide it are 'um', 'the "
        "highest, the highest', 'is, is' and 'sorry, let me start again': it hesitates, "
        "repeats itself and makes a false start, so it isn't grouped into smooth phrases with"
        " the key information stressed."
    ),
    "12.0": (
        "It's marked on Content out of six, Pronunciation out of five and Oral fluency out of"
        " five. A really good answer describes the image fully and accurately, expands on the"
        " important relationships so the listener gets a complete mental picture, uses varied"
        " precise language, and sounds natural, in meaningful phrases without hesitating or "
        "restarting."
    ),
    "13.0": (
        "Sorry to cut in. So if I am silent for 5 seconds at the start, is that okay?"
    ),
    "15.0": (
        "I'd spend the preparation time reading every single label on it, Evaporation, "
        "Condensation, Precipitation and all the arrows, because if I skip any label I'll "
        "miss something. It's a science diagram, so I'd describe it in the past tense."
    ),
    "18.0": (
        "The topic is the water cycle, and the image type is a diagram of a process."
    ),
}
#: The tutor's turns, as the session's model wrote them.
SPOKEN = {
    "1.0": (
        "Hi Asha, welcome to this lesson on Describe Image! Today we'll look at a picture "
        "together — a graph, chart, map or photo — and you'll describe what it shows in your "
        "own words, out loud. Have you ever had to explain a chart or picture to someone in "
        "English before, or would this be your first time?"
    ),
    "2.1": (
        "Reading the numbers out one by one, and watching people lose interest, is a very "
        "useful thing to have noticed, Asha.  That's exactly what this exam pushes you away "
        "from, and what you'll be able to do instead is explain what the chart means, not "
        "list what it contains.  The task is Describe Image, a PTE Academic speaking task. "
        "You get a graph, chart, table, map, diagram or photograph, and you explain it in "
        "forty seconds.  [[t1c1]] The chart is academic, which means it shows data or "
        "information clearly and factually, and your job is to say what it shows, not read it"
        " out.  [[t1c2]] At a glance, you have forty seconds, and you speak about an image in"
        " front of you rather than writing anything.  Everything else today builds on this, "
        "starting with a small case for you to work on.  [[t1c1kc]] This is a made-up "
        "learner, not taken from the exam, in a situation you'll recognise.  So, on that "
        "case: why does reading every label and number from left to right miss what the task "
        "actually asks you to do, and what should the learner do with an academic visual "
        "instead? [[supported]]"
    ),
    "4.1": (
        "You put your finger on it: explaining the chart and not reading it out is exactly "
        "the point. [[t1c1b1]] Describe Image asks you to explain an academic visual, and "
        "that can be a graph, a chart, a table, a map, a diagram or a photograph.  [[t1c1b2]]"
        " The image stays on screen while you speak, so you can keep looking at it as you "
        "talk.  Where your first try went a little wide was the \"just describe what the "
        "picture is about\" part.  [[t1c1b3]] Your job has three parts.  [[t1c1b3.1]] You "
        "select the main features.  [[t1c1b3.2]] You show how they relate.  [[t1c1b3.3]] You "
        "organise all of that into a short spoken description.  [[t1c1b3.4]] What you leave "
        "out is reading the labels one by one.  [[t1c2b1]] [[t1c2b2]] [[t1c2b3]] [[t1c2b4]] "
        "Over a full sitting it usually comes as five or six questions, you get twenty-five "
        "seconds to study the image and forty seconds to speak, and it gives you a Speaking "
        "score only, with partial credit. The aim is a clear, original description of thirty "
        "to forty seconds.  [[t1kc]] I've put up a little case I made for practice.  An "
        "imaginary friend has never seen this task and asks you: what is Describe Image, and "
        "what happens in it?  How would you answer that friend, covering what the task asks "
        "you to do with an academic visual like a graph or a chart, and what the format of it"
        " is?"
    ),
    "6.1": (
        "That covers the whole task, Asha. You said the image stays on screen while you "
        "speak, you named the job as picking the main features and showing how they relate "
        "rather than reading labels one by one, and you gave the format with its five or six "
        "questions, twenty-five seconds and forty seconds.  Now that the shape of the task is"
        " clear, let's see how it is scored and what the strongest responses do, because that"
        " is what you're aiming at.  [[t2c1b1]] Content carries up to six marks and reflects "
        "how accurately and fully you cover the image, including the relationships between "
        "features.  [[t2c2b1]] [[t2c2b2]] A response that is irrelevant, too limited or "
        "memorised can score zero on Content, and then Pronunciation and Oral Fluency are not"
        " scored at all.  [[t2c3kc]] Here is one more case I've made for practice, with a "
        "learner's answer in it.  Would that answer score well on Content, and what would you"
        " say is wrong with it?"
    ),
    "8.1": (
        "That's alright. It's a new idea, and \"sounds fine to me\" is a fair first guess when "
        "nothing has been said about scoring yet.  What a top response does is more than talk"
        " about the categories.  [[t2c3b1]] A top-scoring response describes the image so the"
        " listener can build a picture of it in their head.  [[t2c3b1.1]] It describes the "
        "image fully and accurately, so every main part of the chart is covered.  "
        "[[t2c3b1.2]] It expands on the important relationships, so the listener hears how "
        "the parts connect to each other.  [[t2c3b1.3]] Because of that, the listener forms a"
        " complete mental picture of what the image shows.  [[t2c3b1.4]] And it uses varied, "
        "precise language rather than one repeated pattern, so it never sounds like a list.  "
        "[[example: A learner describing a chart says: \"Hotels were the most popular choice "
        "in three of the four regions, while caravans led in Northern Ireland.\"]]  [[t2c3x1]]"
        " The sample on the board shows that idea at work.  [[highlight: most popular choice "
        "in three of the four regions]] That phrase covers the image accurately and gives the"
        " listener the pattern across the regions.  [[highlight: while caravans led in "
        "Northern Ireland]] And that one states a relationship, the exception against the "
        "pattern, so the picture in the listener's head is complete.  You mentioned sales "
        "charts at work, and this is the same move you can make there: instead of reading the"
        " numbers off, say what the pattern is and how one result sits against the others.  "
        "[[t2c4kc]] There's one more case up there, made for practice.  Read it, and tell me "
        "whether it sounds like what a top-scoring response sounds like, and why. Point to "
        "the words that decide it for you."
    ),
    "10.1": (
        "You picked out the exact words that gave it away, the repeated \"highest\", the \"is, "
        "is\", the \"sorry, let me start again\", and you read them for what they are.  [[t2kc]]"
        " I've put up the lesson's own self-check, and it asks you two things.  Did I describe "
        "the main features and relationships?  Did every sentence fit this image?  Answer "
        "both of those for a description of your own."
    ),
    "13.1": (
        "You named all three criteria with their marks, and you gave the four things a top "
        "response does, including that it sounds natural, in meaningful phrases without "
        "hesitating or restarting  .\nOn the silence, today's material doesn't say what a "
        "short pause at the start means. What it does say is that long pauses are a problem. "
        "It puts them under fluency: a response with long pauses is not a fluent one. So the "
        "honest position is this, today's material gives no rule for five seconds at the "
        "start, and you should not rely on it being fine. [[note: long pauses hurt fluency · "
        "short silence at start: no rule given]]  The first step of the method is to identify"
        " what the image is about and what tense to use.  [[t3kc]] Here is a case made for "
        "practice, a diagram with no dates on it.  Tell me the topic of that diagram, what it"
        " measures and in what unit, whether there is a time period, and which tense you "
        "would use because of that."
    ),
    "15.1": (
        "That's a good one to walk through together, Asha."
    ),
    "16.0": (
        "Reading every label before you speak comes from a good place, Asha. You don't want "
        "to miss anything, and that care is worth having. It's just that in this task the "
        "five seconds of preparation are for something else. So the first step of the method "
        "is to identify the topic and the image type, and it takes about five seconds. That's"
        " the whole job of those seconds . You look at the image long enough to say what it "
        "is about and what kind of visual it is, a graph, a chart, a table, a map, a diagram "
        "or a photograph, and then you move on to finding the features. You named the science"
        " diagram itself correctly, and the tense follows the period the diagram covers. On "
        "the diagram up there, what topic and what image type would you write down in those "
        "five seconds?"
    ),
    "18.1": (
        "You named it as [[highlight: the water cycle]], and [[highlight: a diagram of a "
        "process]] is the image type. That gives you both halves of the first step, and in "
        "about five seconds you know what you are looking at."
    ),
    "19.0": (
        "Now that you've named the topic and the type, the next part of this step is where "
        "those answers come from. You read the title, the axis labels, the units, the legend "
        "and the time period. [[t3c2b1]]  These are the places on an academic visual where "
        "the meaning sits, so you check them first. [[t3c2b1.1]]  The title tells you what "
        "the whole visual is about, and it is usually the quickest answer you will get. "
        "[[t3c2b1.2]]  The axis labels tell you what each side of the chart is measuring. "
        "[[t3c2b1.3]]  The units tell you what those numbers are counted in, so you say "
        "percent or thousands and not just a figure. [[t3c2b1.4]]  The legend tells you what "
        "each colour or symbol stands for. [[t3c2b1.5]]  The time period tells you whether "
        "the visual covers dates, and that decides your tense. [[t3c2b2]]  From those five "
        "places you answer three questions. [[t3c2b2.1]]  The first question is what this is "
        "about, and the title usually answers it. [[t3c2b2.2]]  The second is what is "
        "measured and in what unit, and the axis labels and units answer that together. "
        "[[t3c2b2.3]]  The third is whether there is a time period, and that one answer also "
        "fixes your tense. You mentioned at the start that people lose interest when you read"
        " numbers out one by one, and these three answers are what let you say something "
        "about the chart instead of reading it. [[t3c2x1]]  There's an example of all of this"
        " on the board now, and you can read how the title, the axis label and the legend "
        "each answer one of the three questions. In the title, [[highlight: The holiday "
        "accommodation chosen by the British in 2010]]  you get what the chart is about and "
        "the year, so the time period is there too. The axis label, [[highlight: Percentage]]"
        " , together with the marks up the side, tells you the unit. And the legend, "
        "[[highlight: Self-catering, Caravan, Camping, Hotel]] , tells you what each bar "
        "stands for. So on that example, which of the three questions does the title answer, "
        "and which one does the axis label answer?"
    ),
}
#: What 12.1 said before the learner cut in (13.0).
HEARD_12_1 = "That's all three criteria with their"
#: What the learner asked in 13.0, as the session's assessor read it with 12.0's answer.
ASKED_13_0 = "is it okay to be silent for 5 seconds at the start?"
#: Each graded answer: the assessor's verdict, the criteria it met and the misconception it
#: named, as the session read it (its brain trace's assess lines).
VERDICTS: dict[str, dict[str, Any]] = {
    "4.0": {"verdict": "partial", "met": ["t1c1k.1", "t1c1k.3"]},
    "6.0": {"verdict": "correct"},
    "8.0": {"verdict": "incorrect", "intent": "dont_know", "reason": "non_answer"},
    "10.0": {"verdict": "correct"},
    "12.0": {"verdict": "correct"},
    "15.0": {"verdict": "partial", "met": [], "reason": "misconception",
             "misconception": "t3m1"},
}
#: P33, the document's rule on silence at the start, in t6's section.
P33 = "if the microphone detects more than three seconds of silence, the recording stops"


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


def engine() -> LessonEngine:
    return _as_the_session(LessonEngine(plan(), source=documents.source(DOCUMENT, "blocks")))


def _spoken(text: str) -> str:
    return f"INTENT: answer\nTONE: warm\n{text}"


def _assessed(engine: LessonEngine, beat: Beat, verdict: str, *, met: list[str] | None = None,
              asked: str = "", **read: str) -> Beat:
    """``beat`` assessed as the session's assessor read it: ``met``, when given, the
    criteria it credited and the rest missing; ``asked``, a question the learner asked
    with their answer."""
    judged = json.loads(judgment(engine, beat, verdict, **read))
    if met is not None:
        criteria = judged["metCriteria"] + judged["missingCriteria"]
        judged["metCriteria"] = met
        judged["missingCriteria"] = [c for c in criteria if c not in met]
    if asked:
        judged["learnerQuestion"] = asked
    return accept_assessment(engine, beat, json.dumps(judged))


def _graded(engine: LessonEngine, said: str) -> Beat:
    return _assessed(engine, engine.on_learner(SAID[said]), **VERDICTS[said])


def _to_2_1(engine: LessonEngine) -> Beat:
    """The session replayed up to the place turn (ledger 2.1), not yet spoken."""
    engine.open_with(engine.blueprint.opening_question, greeting=SPOKEN["1.0"])
    beat = engine.on_learner(SAID["2.0"])
    return accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))


#: The graded answers and the tutor's turn that met each, in the session's order.
_GRADED = (("4.0", "4.1"), ("6.0", "6.1"), ("8.0", "8.1"), ("10.0", "10.1"),
           ("12.0", "13.1"), ("15.0", "15.1"))


def _to(engine: LessonEngine, turn: str) -> Beat:
    """The session replayed in the engine up to the tutor's ``turn`` (2.1 to 19.0), not yet
    spoken: every turn before it heard as the session spoke it, every answer assessed as
    it was."""
    beat = _to_2_1(engine)
    if turn == "2.1":
        return beat
    finish_turn(engine, beat, _spoken(SPOKEN["2.1"]))
    finished = None
    for said, tutor in _GRADED:
        beat = _graded(engine, said)
        if said == "12.0":
            # 12.1 was cut short by the learner's question (13.0), read with their answer.
            finish_turn(engine, beat, _spoken(HEARD_12_1), interrupted=True)
            beat = _assessed(engine, engine.on_learner(SAID["13.0"]), "correct",
                             asked=ASKED_13_0)
        if tutor == turn:
            return beat
        finished = finish_turn(engine, beat, _spoken(SPOKEN[tutor]))
    # 15.1 met a misconception, and the lesson went on in a teaching turn of its own (16.0)
    # whose try the learner answered (18.0), met in an ack (18.1); then t3c2 (19.0).
    beat = finished.next_beat
    if turn == "16.0":
        return beat
    finish_turn(engine, beat, _spoken(SPOKEN["16.0"]))
    beat = engine.on_learner(SAID["18.0"])
    if turn == "18.1":
        return beat
    beat = finish_turn(engine, beat, _spoken(SPOKEN["18.1"])).next_beat
    if turn == "19.0":
        return beat
    raise AssertionError(f"no turn {turn}")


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


# -- 13.1: "the material gives no rule" for what P33 rules on ----------------------------------


def test_13_1s_system_message_holds_the_documents_rule_on_silence() -> None:
    """The live session's one system message holds THE DOCUMENT SAYS, as the lab's does:
    every target's teaching text, t6's P33 with it, so the exam question 13.0 asks is
    answered from the whole document, wherever the lesson is."""
    live, _publisher = _live()
    system = live.instructions()
    assert system.count(DOCUMENT_MARK) == 1
    said = system[system.index(DOCUMENT_MARK):system.index("THE LESSON'S PARTS (what they will")]
    assert f"[P33] Start immediately: {P33}" in said
    assert dict(live.engine.document_blocks())["P33"].startswith(f"Start immediately: {P33}")


def test_the_document_says_withholds_every_practice_block_and_keeps_reference() -> None:
    """THE DOCUMENT SAYS is the whole plan's teaching text: what a target teaches, shows as
    an example or keeps as reference, never a practice block, which may hold a task's key
    (the worked example's model response, P72), nor a heading or page furniture."""
    lesson = engine()
    blocks = dict(lesson.document_blocks())
    roles = {ref.block_id: ref.role for target in lesson.targets for ref in target.sources}
    known = lesson.source.by_id()
    assert set(blocks) == {b for b, role in roles.items() if role != "practice"
                           and known[b].kind != "heading"}
    whole = json.loads(PLAN.read_text(encoding="utf-8"))
    whole["targets"][-1]["sources"].append({"blockId": "P72", "role": "practice"})
    held = LessonEngine(BlueprintV3.model_validate(whole),
                        source=documents.source(DOCUMENT, "blocks"))
    assert "P72" not in dict(held.document_blocks())


def test_13_1s_card_answers_the_question_from_the_document_the_system_message_holds() -> None:
    lesson = engine()
    beat = _to(lesson, "13.1")
    assert beat.decision is not None and beat.decision.action == "advance"
    assert f'THEY ALSO ASKED: "{ASKED_13_0}"' in beat.card
    assert "else from THE DOCUMENT SAYS when it answers it" in beat.card


# -- 8.1, 10.1: the question line holds the whole asking, and is written ----------------------

#: The askings of 8.1 and 10.1, as the learner heard them, the case left out.
ASKED_8_1 = (
    "Read it, and tell me whether it sounds like what a top-scoring response sounds like, "
    "and why. Point to the words that decide it for you."
)
ASKED_10_1 = "Answer both of those for a description of your own."


async def _chunks(text: str) -> AsyncIterator[str]:
    yield text


async def _speak(live: LiveLesson, beat: Beat, text: str) -> None:
    """``beat`` spoken in ``text``'s words through the live stream: every token the voice
    carries drawn as it is heard, and the turn heard to its end."""
    live.current = beat
    await live.prepare_turn(beat)
    said = "".join([part async for part in live.stream(_chunks(text), labelled=False)])
    for token in re.findall(r"\[\[(.+?)\]\]", said):
        await live.board_token(token)
    await live.tutor_final(said, interrupted=False, owner=beat)


def _texts(publisher: InkPublisher) -> list[str]:
    return [" ".join(c["text"].split()) for _at, batch in publisher.boards for c in batch
            if c.get("op") == "text"]


def _line(publisher: InkPublisher) -> str:
    """The question line, its wrapped lines read on: one per turn, the board's last."""
    board = " ".join(_texts(publisher))
    assert board.count("Question:") == 1
    return board[board.index("Question:"):]


def test_8_1s_question_line_and_check_hold_both_sentences_of_its_asking() -> None:
    live, publisher = _live()
    beat = _to(live.engine, "8.1")
    assert beat.then is not None and beat.then.check_id == "t2c4k"
    asyncio.run(_speak(live, beat, SPOKEN["8.1"]))
    assert _line(publisher) == f"Question: {ASKED_8_1}"
    assert live.engine.pending_check == "t2c4k"
    assert live.engine.pending_question == ASKED_8_1
    assert live.engine.checks_asked()[-1]["question"] == ASKED_8_1


def test_10_1s_question_line_is_written_and_never_the_cases_own_question() -> None:
    live, publisher = _live()
    beat = _to(live.engine, "10.1")
    assert beat.then is not None and beat.then.check_id == "t2k"
    asyncio.run(_speak(live, beat, SPOKEN["10.1"]))
    assert _line(publisher) == f"Question: {ASKED_10_1}"
    board = " ".join(_texts(publisher))
    # The case went up once, as itself, above its question.
    assert board.count("Did I describe the main features") == 1
    assert board.index("Did I describe the main features") < board.index("Question:")
    assert live.engine.pending_check == "t2k"
    assert live.engine.pending_question == ASKED_10_1


def test_the_lab_turn_writes_and_hears_8_1s_and_10_1s_askings_as_the_session() -> None:
    for turn, asked in (("8.1", ASKED_8_1), ("10.1", ASKED_10_1)):
        lesson = engine()
        beat = _to(lesson, turn)
        finished = finish_turn(lesson, beat, _spoken(SPOKEN[turn]))
        (line,) = [item.text for item in finished.reveals if item.id.startswith("ask")]
        assert line == f"Question: {asked}", turn
        assert lesson.pending_question == asked, turn


# -- 19.0: a picture waits for its token through the turn before it ---------------------------

#: M1's stored file, as the session's plan names it.
M1 = "87138b20-c6e0-44ee-9c32-f4807adc5226"


def _ops(publisher: InkPublisher) -> list[dict[str, Any]]:
    return [command for _at, batch in publisher.boards for command in batch]


def _drawn(publisher: InkPublisher) -> bool:
    return any(M1 in json.dumps(op) for op in _ops(publisher))


def test_19_0s_picture_waits_through_the_ack_turn_for_the_sentence_that_points_to_it() -> None:
    live, publisher = _live()
    beat = _to(live.engine, "18.1")
    assert beat.kind == "ack"
    asyncio.run(_speak(live, beat, SPOKEN["18.1"]))
    # The ack turn ended with the lesson on t3c2, whose example M1 is: not drawn yet.
    after = live.engine.last_beat
    assert after is not None and after.kind == "teach"
    assert [(key, [item.id for item in media]) for key, media in after.pictures] == [
        ("t3c2x1", ["M1"]),
    ]
    assert not _drawn(publisher)
    # The teaching turn draws it as its sentence is heard, after the lists it wrote first.
    asyncio.run(_speak(live, after, SPOKEN["19.0"]))
    ops = _ops(publisher)
    image = next(n for n, op in enumerate(ops) if M1 in json.dumps(op))
    lists = [n for n, op in enumerate(ops) if op.get("op") == "text"
             and "Is there a time period?" in str(op.get("text"))]
    assert lists and lists[0] < image
    assert "t3c2x1" in live.engine.revealed and M1 not in live._media_wanted


# -- 16.0, 2.1, 4.1, 8.1: praise with praise off ----------------------------------------------


def test_16_0s_teaching_turn_after_a_misconception_praises_nothing() -> None:
    lesson = engine()
    beat = _to(lesson, "16.0")
    assert beat.kind == "teach" and beat.then is not None and beat.then.chunk_id == "t3c1"
    # The response it follows held praise back from the misconception it met.
    met = _to(engine(), "15.1")
    assert met.decision is not None and met.decision.action == "acknowledge"
    assert not met.decision.praise_allowed
    # The gate holds praise back from this turn too, and its card says so, with the
    # misconception on it as their last words.
    assert not beat.allows_praise and not expression_praise_allowed(beat, None)
    assert TEACH_NO_PRAISE in beat.card
    assert "every single label on it" in beat.card
    labelled = (
        "<praise>Reading every label before you speak comes from a good place, Asha.</praise>"
        "<praise>You don't want to miss anything, and that care is worth having.</praise>"
        "<speech>[[t3c1b1]] The first step of the method is to identify the topic and the "
        "image type, and it takes about five seconds.</speech>"
    )
    spoken = expression_text(labelled, praise_allowed=False)
    assert "good place" not in spoken and "care is worth having" not in spoken
    # A teaching turn after an answer that was praised, or after none, may still praise.
    taught = _to(engine(), "19.0")
    assert taught.kind == "teach" and taught.allows_praise and TEACH_NO_PRAISE not in taught.card


def test_the_labelling_rule_calls_what_16_0_2_1_4_1_and_8_1_said_praise() -> None:
    for said in ("'That comes from a good place.'", "'You put your finger on it.'",
                 "'A fair first guess.'", "'A very useful thing to have noticed.'"):
        assert said in EXPRESSION_RULE
    assert "what they noticed, the care or the motive behind what they did" in EXPRESSION_RULE
    assert "'you put your finger on it'" in _NO_PRAISE and "'a fair first guess'" in _NO_PRAISE
    assert "calling nothing in it right, good or fair" in FIRST_TRY_UNMET


def test_2_1s_place_card_says_praise_is_not_allowed() -> None:
    lesson = engine()
    beat = _to(lesson, "2.1")
    assert beat.kind == "place" and PLACE_NO_PRAISE in beat.card
    assert not expression_praise_allowed(beat, None)


# -- 2.1: a meaning of the tutor's own for a word the document never defines ----------------


def test_2_1s_rules_keep_to_what_the_material_says_and_let_the_tutor_explain_it() -> None:
    p11 = dict(engine().document_blocks())["P11"]
    assert "an academic visual such as a graph, chart, table, map, diagram or photograph" in p11
    assert "which means" not in p11 and "factual" not in p11
    rules = " ".join(TUTOR_SYSTEM.split())
    assert "inside what the material says of it or why it matters to them" in rules
    assert "uses its words to say what the material says of it" in rules
    assert "what it means or why it matters" not in rules
    # The owner's document rule (11 Nov 2026): explaining a word is the tutor's teaching,
    # said as its own; a claim about the exam on top of the material is never added.
    assert ("you explain it naturally from what you know, the way an expert teacher does: "
            "the intuition behind an idea and why it holds") in rules
    assert "what a word means, how one idea leads to the next" in rules
    assert "Why the exam is set, timed or scored as it is stays the material's to say" in rules
    kept = " ".join(KEEP_TO_THE_MEANING.split())
    assert "Explaining them from what you know is teaching, and yours" in kept
    assert "never as the material's words" in kept
    assert "no consequence, cause, number, cost or scoring claim of your own" in kept
    # Both are in the session's one system message.
    live, _publisher = _live()
    system = " ".join(live.instructions().split())
    assert kept in system and "inside what the material says of it" in system
