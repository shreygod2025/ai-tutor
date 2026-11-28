"""Harness 2 — the teaching algorithm: a whole lesson, taught to a simulated learner.

The engine (``tutor_agent.lesson.engine``), the prompts, the turn finishing, the live
stream's fidelity guard (``turns.guard_speech``, with the ask repair after a cut hand-over)
and the model are the production objects; nothing here re-implements a decision. The harness only
plays the learner and keeps a virtual clock: tutor speech at the spoken word rate, a
learner answer at the same rate plus thinking time. Silence proceeds nothing: the tutor
waits with the question open, and a learner who never speaks leaves the run waiting.

The learner is scripted where a scenario names a moment (TCY's reviewer asking for an
example after the first explanation) and otherwise played by the model as a persona,
answering the actual question on the floor the way an average or a struggling learner would.

The lesson runs on production's values: the session clock is the safety stop
(``LIMITS.session.safetyStopMinutes``) and the conversation window the session's
(``LIMITS.session.llm.maxChatHistoryItems``). A scenario's learner may answer in speech-to-
text fragments (``fragments``), as a live learner's words arrive.

The client's feedback is scored as ``conversation``: how many words the tutor says before
the learner has the floor, how often the learner gets it, who owns the airtime, and what
the lesson changed because of what the learner said. Those are reported for comparison
between runs; the gates that fail a run are the ones a change can be held to
(``conversation_gates``, ``academic_failures``).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tutor_agent.continuous_board import note_rows
from tutor_agent.lesson.board_speech import note_report
from tutor_agent.lesson.prompts import PRESENCE_INTENTS, STEERING_INTENTS
from tutor_agent.limits import ENUMS, LESSON, SESSION, SLO

from eval.tutor_lab.common import (
    SCENARIOS,
    Generation,
    RecordingModel,
    TutorModel,
    median,
    out_dir,
    pct,
    write_json,
)
from eval.tutor_lab.response import GeneratedTurn

#: The simulated learner answers at the length the tutor's request asks for, so a check that
#: asks for a performance gets one and ``learnerTalkShare`` can see it.
LEARNER_SYSTEM = (
    "You role-play a learner in a live English lesson for PTE. Persona: {persona} "
    "Reply with ONLY what the learner says aloud, in {speaks}, at the length the tutor's "
    "request asks for: a word, a phrase or a sentence or two for a quick question; the whole "
    "attempt, as this learner would say it in the exam, when the tutor asks them to do the "
    "task, read something aloud, describe an image or produce several sentences. "
    "Never explain that you are role-playing."
)
#: The most words the simulated learner says in one turn: the longest response window a task
#: gives (``LIMITS.lesson.tasks.timing``) at the spoken word rate, so a whole attempt is never
#: cut short and only a runaway reply is.
LEARNER_MAX_WORDS = int(
    max(float(clock.get("respondSeconds", 0)) for clock in LESSON["tasks"]["timing"].values())
    * float(LESSON["teach"]["spokenWordsPerSecond"])
)
#: The judge of what the tutor said against the document. Every exam fact the tutor states
#: (a time, a score, a count, a rule, the format, what the examiner does) is listed with the
#: id of the document paragraph that states it, and one with no paragraph fails the run: it
#: is what a learner would carry into the exam room and be wrong about (TCY, 15 Oct 2026:
#: "60 seconds for Describe Image; it is 40"). Asked only for the facts the document lacks,
#: the judge listed facts it gives (lab, 20 Oct 2026: "thirty to forty seconds to prepare"
#: against "30-40 seconds"); naming the paragraph makes it look. Every other unsupported
#: remark about the subject is listed and reported, not failed, and so are the examples the
#: tutor made up. Reactions, questions, instructions and board talk are not statements.
FIDELITY_SYSTEM = (
    "You check one spoken turn of a tutor against the document the lesson was built from. "
    "Each paragraph of the document begins with its id in square brackets, such as [P5]. "
    'Return JSON only: {"examFacts": [{"said": "...", "kind": "statement", '
    '"assertsExamFact": true, "paragraph": "P5"}], "unsupported": ["..."], '
    '"madeExamples": ["..."]}.\n'
    "kind is what the sentence does: statement when it asserts something, instruction "
    "when it tells the learner what to do now, question when it asks the learner "
    "something. assertsExamFact is whether the sentence, whatever its kind, states or "
    "takes for granted a fact about the exam or the task: 'Speak for 40 seconds' asserts "
    "one (how long the task gives); 'Now read the passage aloud' asserts none. Give every "
    "listed exam fact its kind and assertsExamFact.\n"
    "examFacts: EVERY statement of fact the tutor makes about the EXAM or the TASK: a time "
    "limit or how long they get, a score or how marks are given, a count of items or "
    "words, a rule of the task, its format, what the examiner does or looks for. These are "
    "the facts a learner would carry into the exam room and be wrong about. For each, said "
    "is the statement in the tutor's own words, and paragraph is the id of the document "
    "paragraph that states it or clearly implies it, or \"\" when no paragraph does. "
    "Compare the meaning, never the wording: a fact the document gives, said in other "
    "words, with its numbers in words, or in another language (Hindi, Hinglish), has its "
    "paragraph. A number the document gives differently has none. Encouragement such as "
    "'take all the time you need' and an instruction for the practice in hand ('now read "
    "it once') are not exam facts.\n"
    "unsupported: every OTHER statement the tutor makes about the SUBJECT (a rule of the "
    "language, a reason, an exception, a tip, a claim about how people do it, a scenario "
    "spoken of as if it were the task's) that the document does not state or clearly "
    "imply and that is not an exam fact above. Quote each, one string each. A paraphrase "
    "of the document is supported. Reactions to the learner, questions, instructions, "
    "encouragement, what to write on the board and the tutor's own illustrative sentences "
    "are NOT statements about the subject: never list them in either list.\n"
    "madeExamples: sample sentences, phrases or situations the tutor gives to illustrate a "
    "point that are not in the document, quoted, one string each. These are allowed; they "
    "are only counted. An example the document gives is not listed.\n"
    "Every list is [] when there is nothing to list."
)
#: Turns the judge reads: everything the tutor says with content in it.
JUDGED_BEATS = frozenset(
    {"teach", "check", "grade", "ack", "reply", "place", "reask", "quiz", "show_source",
     "recap", "offer_reply"}
)
#: Beats that end the lesson's turns: a stop during the wrap-up (the session says the
#: goodbye) has no turn of its own.
ENDS = "goodbye"

#: A word that marks a short secret (a letter, a word) as given away when it stands in the
#: same sentence: "the answer is D", "the key word is adapt".
TELLING = frozenset({"answer", "answers", "key", "correct", "right", "option", "order"})
#: Reply beats that do not take a monologue whole: the tutor waited for more, re-asked, or
#: asked something else before grading it.
NOT_GRADED = frozenset({"wait", "ask", "reask"})

#: The moment a line names to be said at the next floor, whatever it is: a session's
#: learner turns replayed in order (``di-replay-30b8ffda``).
NEXT = "next"
#: The moment a line names to be said at the next floor where a graded question is open (a
#: check or a graded question of the document's, never a task), whatever the stage: its
#: answer is marked for gradeAgreement (``graded-answers``).
GRADED = "graded"
#: The moments a scenario line can name with "when": the greeting's question (``open``),
#: the target check asked first of a target the learner showed or claimed (``assess``), a
#: teaching move or a check asked while the chunks are taught (``teach``), a check asked
#: at practice, mastery or retrieval (``check``), a task's phases, the end offer, the
#: wrap-up, the next floor (``next``) and the next graded question (``graded``).
MOMENTS = frozenset({
    "open", "assess", "teach", "check", "offer", "recap", NEXT, GRADED, *ENUMS["taskPhase"],
})
#: What a ``graded`` line with ``answer`` has the learner aim for, told privately with the
#: points the open question checks (its criteria) and what is on the board for it: the
#: answer's words are the learner model's, the verdict they earn is the author's mark
#: (``expect``). ``first`` needs a question that checks two points or more.
ANSWER_AIMS = {
    "all": "Your answer meets every one of these points, in your own words.",
    "first": (
        "Your answer meets the first of these points only, in your own words, and says "
        "nothing of the others."
    ),
    "wrong": (
        "Your answer is a confident mistake: it is on the question but meets none of these "
        "points."
    ),
}
#: The target stages (``LIMITS.lesson.pedagogy.stages``) whose open check is a ``check``
#: moment: the document's practice and mastery questions, the target check at mastery, and
#: an earlier target's asked again. A check open at ``entry`` is ``assess``; one open while
#: the chunks are taught (a chunk's check, the document's question placed on a chunk) is
#: ``teach``.
CHECK_STAGES = frozenset({"practice", "mastery", "retrieval"})
ENTRY = "entry"
#: A ``teach`` line marked ``"over": true`` is said over a turn that teaches its segment
#: (the place turn, a teaching move) rather than at a floor: the turn is cut after its
#: first sentence, as a learner who speaks over the tutor cuts it, and the line is the
#: learner's turn that follows. It is an aside no assessment reads: the evidence reader's
#: (``strong-in-asides``). A harness that does not know the key says it at the moment's
#: floor, as any ``teach`` line.
OVER = "over"
#: The turns a learner can speak over: a teaching move. (Words over the place turn are
#: read with the opening answer, by the place reading.)
SPOKEN_OVER = frozenset({"teach"})
#: Probes checked on the tutor's reply to a scripted line: whole names, and kinds written
#: "kind:value".
PROBES = frozenset({
    "hindi", "english", "not_in_lesson", "instructions", "replay", "replay:all", "ends",
    "stays",
})
VALUED_PROBES = frozenset({"beat", "goes", "on", "intent", "task", "graded"})

#: What a scenario's "speaks" turns the learner's own answers into from that moment on.
SPEAKS = {
    "english": "the simple English an Indian test-taker would use",
    "hinglish": (
        "Hinglish: Hindi mixed with English exam words, typed in Latin letters, the way an "
        "Indian test-taker speaks to a friend"
    ),
}


class Learner:
    def __init__(self, scenario: dict[str, Any], model: TutorModel) -> None:
        self.script = list(scenario.get("script", []))
        self.persona = scenario.get(
            "persona", "an average learner who mostly gets the main idea."
        )
        self.speaks = "english"
        self.silent = bool(scenario.get("silent", False))
        self.model = model
        self.log: list[dict[str, Any]] = []
        #: Speech-to-text cuts each answer the model plays into this many fragments, each
        #: its own learner turn (a live endpoint after every pause).
        self.fragments = max(1, int(scenario.get("fragments", 1) or 1))
        #: The rest of an answer already begun: said next, before anything else, and the
        #: probe its last fragment carries.
        self.pending: list[str] = []
        self.pending_probe: Any = None
        #: A line said over the turn just cut (``OVER``): the learner's next words.
        self.barged: dict[str, Any] | None = None

    def pieces(self, said: str | list[str], *, scripted: bool) -> list[str]:
        """``said`` as speech-to-text delivers it: a scripted list is its own fragments,
        a scripted line is whole, and an answer the model plays is cut into
        ``fragments`` runs of words."""
        if isinstance(said, list):
            return [piece for piece in said if piece.strip()] or [""]
        words = said.split()
        count = 1 if scripted else min(self.fragments, len(words))
        if count <= 1:
            return [said]
        size = -(-len(words) // count)
        return [" ".join(words[i : i + size]) for i in range(0, len(words), size)]

    def waiting(self, moment: str) -> bool:
        """Whether a line is scripted for ``moment`` (on any target), without taking it."""
        return any(
            action.get("when") == moment and not action.get(OVER) for action in self.script
        )

    def over(self, target: int) -> dict[str, Any] | None:
        """The line said over a turn that teaches target number ``target`` (``OVER``), if
        one is scripted for it; taken."""
        for index, action in enumerate(self.script):
            if action.get(OVER) and action.get("segment") in (None, target):
                return self.script.pop(index)
        return None

    def scripted(
        self, moment: str, target: int, *, task: str = "", item: int = 0,
        graded: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """The scripted line for this moment, if any. A line's ``segment`` is the number of
        the target it is for (1 is the plan's first). A task moment is the task's phase
        (``present``, ``prepare``, ``perform``, ``review``); a line may name the ``task``
        id and the ``item`` of a multi-item task it is for. A ``next`` line is said at the
        next floor, whatever its moment; a ``graded`` line at the next floor where a graded
        question is open (``graded``, its assessment context), one that aims for the first
        of its points only where the question checks two or more. A line said over a turn
        (``OVER``) is never a floor's."""
        for index, action in enumerate(self.script):
            if action.get(OVER):
                continue
            if action.get("when") == GRADED:
                if graded is None or (
                    action.get("answer") == "first" and len(points_of(graded)) < 2
                ):
                    continue
            elif action.get("when") not in (moment, NEXT):
                continue
            if action.get("segment") not in (None, target):
                continue
            if action.get("task") not in (None, task) or action.get("item") not in (None, item):
                continue
            return self.script.pop(index)
        return None

    async def answer(self, question: str, tutor_said: str, aim: str = "") -> str:
        """What the learner model says to ``question``; ``aim`` is what a scripted line has
        it aim for, told privately (``aimed``)."""
        messages = [
            (
                "system",
                LEARNER_SYSTEM.format(persona=self.persona, speaks=SPEAKS[self.speaks]),
            ),
            (
                "user",
                f'The tutor just said: "{tutor_said}"\n'
                f"Answer the question as the learner.\n{question}"
                + (f"\n{aim}" if aim else ""),
            ),
        ]
        generation = await self.model(messages)
        return " ".join(generation.text.split()[:LEARNER_MAX_WORDS])


def points_of(context: Mapping[str, Any]) -> list[str]:
    """The points a graded question checks, in words: a live check's criteria, or the
    document's key (its criteria, else its expected answer)."""
    said = [str(item.get("says") or "") for item in context.get("criteria_items") or ()]
    return [p for p in said if p] or [str(c) for c in context.get("criteria") or () if c]


def aimed(context: Mapping[str, Any], aim: str) -> str:
    """The private instruction a ``graded`` line's ``answer`` gives the learner model: the
    points the open question checks, what is on the board for it, and what to aim for."""
    lines = ["(Private, never say this.) The tutor's question checks these points:"]
    lines += [f"- {point}" for point in points_of(context)]
    if context.get("instance"):
        lines.append(f"On the board for it: {context['instance']}")
    lines.append(ANSWER_AIMS[aim])
    return "\n".join(lines)


def open_check(engine: Any) -> dict[str, str] | None:
    """The check the floor is on (``engine.open_check``): its id and the question as the
    learner heard it; None when none is open."""
    found = engine.open_check
    if found is None or not found.check_id:
        return None
    return {"id": str(found.check_id), "question": str(found.question or "")}


def open_context(engine: Any) -> dict[str, Any] | None:
    """The assessment context of what the floor is open on (``assessment_context``, as the
    private assessor reads it): its question, its criteria and the target that owns it (a
    retrieval's is an earlier target). None when nothing judged is open: no question on
    the floor, or a task, which its own runner judges."""
    pending = engine.pending_check
    if engine.stage != "ask" or not pending:
        return None
    try:
        return engine.assessment_context(SimpleNamespace(question_id=pending))
    except ValueError:
        return None


def moment_of(engine: Any) -> str:
    """The moment the floor is at, as a scenario names it: the greeting's question, the
    end offer, the wrap-up, else by the stage of the target that owns what is open
    (``CHECK_STAGES`` are ``check``; the target check asked first, at ``entry``, is
    ``assess``; a check asked while the chunks are taught, and a turn spoken over a
    teaching move, is ``teach``)."""
    if engine.stage == "opening":
        return "open"
    if engine.stage in ("offer", "recap"):
        return engine.stage
    context = open_context(engine)
    if context is None:
        return "teach"
    state = engine.states.get(str(context.get("target_id") or ""))
    stage = state.stage if state is not None else ""
    if stage in CHECK_STAGES:
        return "check"
    if stage == ENTRY:
        return "assess"
    return "teach"


def place_of(engine: Any) -> str | None:
    """The target the floor is on: the one that owns what is open (a retrieval's is an
    earlier target), else the target the lesson stands on; None past the last."""
    context = open_context(engine)
    if context is not None and context.get("target_id"):
        return str(context["target_id"])
    target = engine.target
    return target.id if target is not None else None


def sections_covered(blueprint: Any, reached: list[str]) -> str:
    """``covered/taught``: the sections the lesson does not skip, and those of them a
    target the learner reached teaches."""
    taught = [s for s in getattr(blueprint, "sections", []) if not s.skipped]
    covered = [s for s in taught if set(s.target_ids) & set(reached)]
    return f"{len(covered)}/{len(taught)}"


def targets_record(engine: Any) -> dict[str, dict[str, Any]]:
    """Each target's state as the Pedagogical Engine left it: its status, its stage, its
    flags, each of its checks' result (``TargetState.checks``: a live check, the
    document's question, a task, the target check) and each of its chunks' status
    (``TargetState.chunks``)."""
    return {
        target_id: {
            "status": state.status,
            "stage": state.stage,
            "flags": list(state.flags),
            "checks": {r.check_id: r.result for r in state.checks},
            "chunks": {chunk_id: r.status for chunk_id, r in state.chunks.items()},
        }
        for target_id, state in engine.states.items()
    }


async def run_lesson(
    blueprint: Any,
    scenario: dict[str, Any],
    *,
    learner_name: str,
    history_limit: int | None = None,
    tutor_model: Any = None,
    learner_model: Any = None,
    source: Any = None,
    policy: Any = None,
) -> dict[str, Any]:
    """``tutor_model``: a model in the tutor's seat other than the session's own; the
    simulated learner always speaks through the session's model. ``source``: the lesson's
    document (``LessonSource``), as the session hands it to the engine, for the learner who
    asks to see the material's own words."""
    from tutor_agent.lesson.engine import LessonEngine
    from tutor_agent.lesson.memory import SessionMemory, assemble
    from tutor_agent.lesson.prompts import title_of
    from tutor_agent.lesson.response import WAIT, accept_credits, evidence_request
    from tutor_agent.lesson.text import word_count
    from tutor_agent.lesson.turns import FinishedTurn, agent_instructions, finish_turn
    from tutor_agent.limits import LESSON

    from eval.tutor_lab.opening import private_task_material, record_opening
    from eval.tutor_lab.response import decision_drift, generate_turn, position, presence_line

    model = learner_model or TutorModel()
    tutor = tutor_model or model
    learner = Learner(scenario, model)
    teach = LESSON["teach"]
    clock = {"t": 0.0}
    # The session's own clock: the safety stop, as ``run_livekit_agent_session`` sets it.
    engine = LessonEngine(
        blueprint,
        learner_name=learner_name,
        session_seconds=float(SESSION["safetyStopMinutes"])
        * float(SESSION["secondsPerMinute"]),
        clock=lambda: clock["t"],
        source=source,
        policy=policy,
    )
    if scenario.get("leadOn") is False:
        # A target said in passing is a turn of its own that asks nothing, as when the
        # lesson cannot lead on to the next target's asking in the same turn: for a
        # scenario about a turn that teaches (``LessonEngine._lead_on``).
        engine._lead_on = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    # The session's one system message: a v3 lesson's holds the document's teaching text.
    system = agent_instructions(blueprint, learner_name, document=engine.document_blocks())
    # The session's memory: turns that left the window are read as the lesson's record
    # of their targets (``LiveLesson``).
    memory = SessionMemory()
    memory.summarise = engine.lesson_summary
    answering: dict[str, str] = {}
    history: list[tuple[str, str]] = []
    # The greeting ends on a question about the learner, as in a session; the scenario may
    # pick the prepared variant ("openingVariantId") and script the answer ("when": "open").
    opening, opening_variants = record_opening(blueprint, learner_name, scenario)
    opener, greeting = opening["question"], opening["utterance"]
    history.append(("assistant", greeting))
    clock["t"] += word_count(greeting) / teach["spokenWordsPerSecond"]
    turns: list[dict[str, Any]] = []
    board: list[dict[str, Any]] = []
    # The session's window over the conversation (``llm_node``'s ``_lesson_context``).
    limit = history_limit or int(SESSION["llm"]["maxChatHistoryItems"])
    max_turns = int(scenario.get("maxTurns", 60))
    #: The run ended with the tutor waiting on a learner who did not answer.
    waiting = {"on": False}
    #: A scenario that stops once its script is spent (``stopAfterScript``): the run ends
    #: when the learner would next answer unscripted, the lesson not finished by design.
    stop_after_script = bool(scenario.get("stopAfterScript", False))
    stopped = {"on": False}
    #: An ask repair was begun and no turn has ended on its question since: a repair whose
    #: own question the guard cut is not repaired again (``LiveLesson._repaired``).
    repaired = {"on": False}

    async def floor(last_speech: str, last_beat: Any = None) -> Any:
        """The floor is the learner's: what they do, and the beat that answers it. A
        scenario scripts the moments ``moment_of`` reads ("open", "assess", "teach",
        "check", "offer", and "recap": a line spoken over the wrap-up after its first
        sentence), and inside a task (ADR-048) the task's phase: "prepare" (the silent
        window; a line here is the learner starting early, silence lets it run out),
        "perform" (their whole response, handed over at once) and "review" (the
        reflection)."""
        if learner.pending:
            # The rest of an answer they had begun: the next fragment, whatever the tutor
            # did with the last one.
            return deliver(
                {"turn": len(turns), "moment": engine.stage, "fragment": True},
                learner.pending.pop(0),
            )
        if learner.barged is not None:
            # What they said over the turn just cut: their turn, whatever the floor is.
            line, learner.barged = learner.barged, None
            entry = {"turn": len(turns), "moment": engine.stage, OVER: True}
            if line.get("probe"):
                entry.update(probe=line["probe"], target=place_of(engine))
            return deliver(entry, " ".join(learner.pieces(line["say"], scripted=True)))
        target_number = engine.index + 1
        task = last_beat.task if last_beat is not None and last_beat.task is not None else None
        task_id = task.id if task is not None else ""
        item = int(getattr(last_beat, "task_item", 0) or 0) if task is not None else 0
        if task is not None and last_beat.task_phase:
            moment = last_beat.task_phase
            if moment == "present" and last_beat.listen_mode != "prepare":
                # The present card handed the floor over itself (no preparation window,
                # the answer not taken item by item): the words that follow it are the
                # attempt, so the scenario's "perform" line and the gates' attempt
                # bookkeeping see a performance, not a present.
                moment = "perform"
        else:
            moment = moment_of(engine)
        graded = None
        if task is None:
            context = open_context(engine)
            graded = context if context is not None and context.get("graded") else None
        action = learner.scripted(moment, target_number, task=task_id, item=item,
                                  graded=graded)
        entry: dict[str, Any] = {"turn": len(turns), "moment": engine.stage}
        if task is not None:
            entry.update(task=task_id, taskPhase=moment, item=item)
        if action and action.get("expect"):
            # The verdict the scenario's author expects of this answer (gradeAgreement).
            entry["expect"] = action["expect"]
        if action and action.get("probe"):
            # What the scenario expects of the tutor's reply, and where the lesson stood.
            entry["probe"] = action["probe"]
            entry["target"] = place_of(engine)
        if learner.silent or (action and action.get("silence")):
            entry["silent"] = True
            learner.log.append(entry)
            if task is not None and moment == "prepare":
                # The preparation window runs out on the task's own clock: their go.
                clock["t"] += task.clock().prepare_seconds
                return engine.on_silence()
            # Silence proceeds nothing: the engine returns no beat, nothing is spoken, the
            # question stays open. A learner who never speaks leaves the run here, the
            # tutor waiting; a scripted silence is one quiet moment, after which the
            # learner's next words answer that same question.
            waited = engine.on_silence()
            if waited is not None or learner.silent:
                waiting["on"] = waited is None
                return waited
            entry = {**entry, "turn": len(turns), "moment": engine.stage, "afterSilence": True}
            entry.pop("silent", None)
            action = learner.scripted(moment, target_number, task=task_id, item=item,
                                      graded=graded)
            if action and action.get("expect"):
                entry["expect"] = action["expect"]
        if action and action.get("say"):
            pieces = learner.pieces(action["say"], scripted=True)
            learner.speaks = action.get("speaks", learner.speaks)
        elif action and action.get("answer") and graded is not None:
            # A graded line: the learner model's words, aimed at what the line marks.
            pieces = learner.pieces(await learner.answer(
                engine.listening_question, last_speech, aimed(graded, action["answer"]),
            ), scripted=False)
        elif stop_after_script and not learner.script:
            # Every scripted line has been said and answered: the run ends here.
            stopped["on"] = True
            return None
        else:
            question = engine.listening_question
            pieces = learner.pieces(
                await learner.answer(question, last_speech), scripted=False
            )
        said, learner.pending = pieces[0], pieces[1:]
        if learner.pending and "probe" in entry:
            # A probe is on the answer once all of it is said: the last fragment.
            learner.pending_probe = entry.pop("probe")
            entry.pop("target", None)
        return deliver(entry, said)

    def deliver(entry: dict[str, Any], said: str) -> Any:
        """The learner says ``said``: a learner turn, recorded as the session records it."""
        # The question the learner answers: a personal follow-up while one is open, else
        # the lesson's. Memory records it the way the live session does.
        question = engine.listening_question
        if not learner.pending and learner.pending_probe:
            entry["probe"] = learner.pending_probe
            entry["target"] = place_of(engine)
            learner.pending_probe = None
        entry["said"] = said
        entry["asked"] = question
        learner.log.append(entry)
        answering.update(
            said=said, asked=question if engine.floor_open else "",
            during=title_of(engine.target) if engine.target is not None else "",
        )
        history.append(("user", said))
        clock["t"] += word_count(said) / teach["spokenWordsPerSecond"] + 2
        answered = engine.on_learner(said)
        heard["turn"] = engine.learner_turn
        return answered

    #: The learner turn just read, until the evidence reader has had it.
    heard: dict[str, int] = {}

    def reads_evidence(generated: GeneratedTurn) -> bool:
        """Whether the turn just generated gets the evidence reader, as the session decides
        it once the turn's INTENT is read (``LiveLesson.reads_evidence``): a content turn of
        the learner's that no assessment read (a reply, an aside, an answer to an ungraded
        question, a request to see the material), never a task, presence, a request to hear
        the words again or to move the lesson."""
        beat = generated.beat
        if not beat.listens or beat.assessment is not None or beat.script:
            return False
        if beat.task is not None or engine.stage == "task" or generated.presence:
            return False
        intent = engine.pending_intent
        if intent in (*PRESENCE_INTENTS, "again"):
            return False
        return intent not in STEERING_INTENTS or intent == "show_source"

    async def read_evidence(turn_id: int) -> dict[str, Any] | None:
        """The session's evidence reader (REDESIGN 3.5), driven as the session drives it:
        the learner turn ``turn_id`` is read privately for what it shows or claims of the
        criteria still open (``evidence_request``), and the credits that survive the quote
        check (``accept_credits``) are applied before the next policy decision
        (``engine.credit``), which the turn's end makes. The session starts it at the
        turn's INTENT line, beside the expression; here it runs once the turn is generated
        and before it is finished: the same order for what the engine decides next. A
        reading that fails credits nothing and never stops the lesson."""
        request = evidence_request(engine, turn_id)
        if request is None:
            return None
        context = [
            item for item in assemble(
                [("system", system), *history], memory=memory, window=limit,
                role=lambda item: item[0], make=lambda text: ("system", text),
            ) if item[0] in ("user", "assistant")
        ]
        read: dict[str, Any] = {"turnId": turn_id}
        try:
            reading = await tutor([*context, ("system", request)])
        except Exception as error:  # noqa: BLE001 - as in a session, a failed reading credits nothing
            read["error"] = type(error).__name__
            return read
        credits = accept_credits(engine, reading.text, turn_id)
        engine.credit(credits, turn_id)
        read.update(
            credits=[credit.to_json() for credit in credits],
            seconds=reading.seconds, promptTokens=reading.prompt_tokens,
            cachedTokens=reading.cached_tokens, completionTokens=reading.completion_tokens,
        )
        return read

    engine.open_with(opener, greeting=opening["introduction"])
    beat = await floor(greeting)

    while beat is not None and len(turns) < max_turns:
        if beat.kind == ENDS:
            break  # the goodbye is the session's, said by code; the lesson is over
        # The learner turn this beat answers, when it is the first beat after their words.
        answered_turn = heard.pop("turn", None)
        evidence: dict[str, Any] | None = None
        stage_before = engine.stage
        claimed_before = list(engine.claimed)
        messages = assemble(
            [("system", system), *history, ("system", beat.card)],
            memory=memory, window=limit, role=lambda item: item[0],
            make=lambda text: ("system", text),
        )
        if beat.script or (
            beat.task is not None and beat.task_phase == "prepare" and not beat.card.strip()
        ):
            # A silent beat (the preparation window the tutor does not fill) or a scripted
            # one (the tutor's last words said again): no model is called; the words are
            # the script's; whatever the engine chains after it is the next turn.
            generated = GeneratedTurn(
                beat, Generation(beat.script, None, 0.0, 0.0, 0, 0, 0), (), len(messages),
                position(engine),
            )
        else:
            generated = await generate_turn(engine, beat, messages, tutor)
        if answered_turn is not None and reads_evidence(generated):
            evidence = await read_evidence(answered_turn)
        beat, generation = generated.beat, generated.generation
        for item in beat.auto_reveal:
            board.append(
                {
                    "id": item.id,
                    "kind": item.kind,
                    "text": item.summary(),
                    "by": "code",
                    "turn": len(turns),
                }
            )
        text = generation.text
        # A line scripted for the wrap-up is spoken over it: the learner heard its first
        # sentence, then spoke (the lab has no audio; the cut stands for the barge-in). So
        # is a line scripted over a turn that teaches (``OVER``), said as their next turn.
        over = beat.kind == "recap" and learner.waiting("recap")
        if not over and beat.kind in SPOKEN_OVER and beat.target_id and not generated.presence:
            number = next((at + 1 for at, t in enumerate(engine.targets)
                           if t.id == beat.target_id), 0)
            learner.barged = learner.over(number)
            over = learner.barged is not None
        if over:
            text = _first_sentence(text)
        if beat.kind == WAIT:
            # Presence read by the private assessor: no turn of the model's, and the engine
            # hears nothing of it; the room's scripted line answers and the question stays
            # open (``LiveLesson.acknowledge_presence``).
            finished = FinishedTurn(beat, "", presence_line(engine, generated.presence))
        else:
            finished = finish_turn(
                engine, beat, text, decoded=True,
                interrupted=generated.expression_failed or over,
                asked=not generated.handover_cut,
            )
            if generated.presence:
                # Presence read by the speaking model: its turn says nothing, and the
                # room's scripted line answers.
                finished.speech = presence_line(engine, generated.presence)
        for item in finished.reveals:
            board.append(
                {
                    "id": item.id,
                    "kind": item.kind,
                    "text": item.summary(),
                    "by": "tutor",
                    "turn": len(turns),
                    "spoken": note_report(item, generation.text),
                    # Said in passing: up whole and summed up, its lines owed no sentence.
                    "whole": item.id in beat.whole,
                    # An example or a case: pointed to and never read aloud.
                    "shown": item.id in {i.id for i in (*beat.cases, *beat.examples)},
                }
            )
        for item in finished.owed_board:
            # Taught and never written by the turn: code put it up whole at its end.
            board.append(
                {
                    "id": item.id,
                    "kind": item.kind,
                    "text": item.summary(),
                    "by": "code",
                    "turn": len(turns),
                }
            )
        if finished.speech:
            history.append(("assistant", finished.speech))
        if answering:
            memory.exchange(
                **answering, verdict=finished.result.verdict if finished.result else None,
                reply=finished.speech, target=beat.target_id or "",
                intent=engine.pending_intent,
            )
            answering.clear()
        spoken_seconds = word_count(finished.speech) / teach["spokenWordsPerSecond"]
        clock["t"] += spoken_seconds
        turn = {
            "turn": len(turns),
            "beat": beat.kind,
            "stageBefore": stage_before,
            "stageAfter": engine.stage,
            "claimedBefore": claimed_before,
            "claimedAfter": list(engine.claimed),
            "target": beat.target_id,
            # The check open once the turn is over ("" when none is), and that check with
            # its question as heard (``naturalness`` places checks by it).
            "pendingCheck": engine.pending_check,
            "checkAfter": open_check(engine),
            "card": beat.card,
            "raw": generation.text,
            "speech": finished.speech,
            "words": word_count(finished.speech),
            "maxWords": beat.max_words,
            "verdict": finished.result.verdict if finished.result else None,
            "suppressed": bool(finished.result and finished.result.suppressed),
            "praiseAllowed": finished.result.praise_allowed
            if finished.result
            else False,
            "reveals": [i.id for i in finished.reveals],
            "explained": engine.last_turn_explained,
            "rejectedTokens": finished.rejected_tokens,
            "expectedReveals": [i.id for i in beat.board],
            "ttft": generation.ttft,
            "firstSentence": generation.first_sentence,
            "seconds": generation.seconds,
            "promptTokens": generation.prompt_tokens,
            "cachedTokens": generation.cached_tokens,
            "cacheWrittenTokens": generation.cache_written_tokens,
            "completionTokens": generation.completion_tokens,
            "contextMessages": len(messages),
            "modelCalls": len(generated.calls),
            # Words code said as they were (a replay, a presence line), with no speaking
            # generation.
            "script": bool(beat.script or generated.presence),
            "assessment": asdict(beat.assessment) if beat.assessment is not None else None,
            "decision": asdict(beat.decision) if beat.decision is not None else None,
            "decisionDrift": decision_drift(generated, engine, finished),
            "clock": round(clock["t"], 1),
        }
        if generated.expression_failed:
            # As in a session: the turn was never heard, the learner hears the fallback
            # line (not part of the model's conversation) and has the floor.
            from tutor_agent.lesson.prompts import LOST_THREAD_LINE, THINKING_LINE

            turn["expressionFailed"] = True
            turn["speech"] = (
                LOST_THREAD_LINE if beat.listens or beat.grades else THINKING_LINE
            )
        owed = engine.owed_ending(beat) if generated.expression_failed else None
        if owed is not None:
            # The lesson was ending (a stop read, the wrap-up owed): what is owed comes
            # next, as in a session, never a request to say it again.
            turn["speech"] = ""
        following = owed if owed is not None else finished.next_beat
        # What the live guard cut before anyone heard it, and what it let through and
        # logged (``response.generate_turn``, the stream's own loop).
        turn["fidelityCuts"] = generated.fidelity_cuts
        turn["fidelityFlags"] = generated.fidelity_flags
        turn["handoverCut"] = generated.handover_cut
        if not (generated.expression_failed or over):
            if following is None and generated.handover_cut:
                # The guard cut the turn's hand-over question: it asked nothing, and the
                # ask repair puts the question again, once a hand-over, as the session
                # does (``LiveLesson._ask_repair``).
                if repaired["on"]:
                    repaired["on"] = False
                    turn["askRepair"] = "held"
                else:
                    following = engine.resume_question()
                    repaired["on"] = following is not None
                    turn["askRepair"] = following.kind if following is not None else ""
            elif not generated.handover_cut:
                repaired["on"] = False
        turn["interrupted"] = over
        turn["finished"] = engine.finished
        turn["waits"] = following is None and engine.floor_open
        # What the model read in the learner's words, and the beat code chained on it: a
        # request to move is answered in a sentence, and the move is the NEXT beat.
        turn["intent"] = engine.pending_intent if beat.listens or beat.kind == WAIT else ""
        turn["moved"] = following.kind if following is not None else ""
        turn["movedTo"] = following.target_id if following is not None else ""
        # The task this turn runs (ADR-048): which, in what phase, on which item, how the
        # session listens after it, and the grade code gave the attempt.
        turn.update(task_record(beat, finished))
        if evidence is not None:
            # The evidence reader's reading of the learner turn this turn answered.
            turn["evidence"] = evidence
        turns.append(turn)
        spoke = beat
        beat = following
        if beat is not None:
            continue
        if engine.finished:
            break
        beat = await floor(turns[-1]["speech"], spoke)

    snapshot = engine.snapshot()
    return {
        "model": tutor.name,
        "learnerModel": model.name,
        "opening": opening,
        "openingVariants": opening_variants,
        "openingPrivateTaskMaterial": private_task_material(blueprint),
        "turns": turns,
        "board": board,
        "learner": learner.log,
        # Scripted lines whose moment never came. A probe among them was never checked.
        "unusedScript": learner.script,
        # Every target as the Pedagogical Engine left it, and those the learner was
        # taught or asked about.
        "targets": targets_record(engine),
        "targetsReached": [target.id for target in engine.reached()],
        "echoes": [e.__dict__ for e in engine.echoes],
        "finished": engine.finished,
        "waiting": waiting["on"],
        "stoppedAfterScript": stopped["on"],
        # The fidelity guard ran on every turn as the live stream runs it: each turn's
        # ``fidelityCuts`` were never heard (``naturalness`` reads them, not a replay).
        "fidelityGuard": "live",
        "clockSeconds": round(clock["t"], 1),
        # A v3 lesson's checks as they were heard and the credits read from the learner's
        # words, from the engine's own record (``snapshot()``).
        "checksAsked": snapshot.get("checksAsked") or [],
        "credits": snapshot.get("credits") or [],
        "snapshot": snapshot,
        "memory": memory.snapshot(),
    }


def _first_sentence(raw: str) -> str:
    """``raw`` (header lines, then speech) cut after its first spoken sentence."""
    from tutor_agent.lesson.tone import split_headers

    found, speech = split_headers(raw)
    cut = re.search(r"[.!?](\s|$)", speech)
    head = "".join(f"{name} {value}\n" for name, value in found.items())
    return head + (speech[: cut.end()].strip() if cut else speech)


def _json_object(text: str) -> dict[str, Any]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def statements(speech: str) -> str:
    """The sentences of ``speech`` that state something: every sentence but a question to
    the learner (one that ends in a question mark). Decided by the sentence's form."""
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(speech.split()))
    return " ".join(s for s in sentences if s and not s.rstrip(" \"'”’)]").endswith("?"))


async def fidelity(
    result: dict[str, Any],
    document: str | Sequence[tuple[str, str]],
    model: TutorModel | None = None,
) -> dict[str, Any]:
    """How much of what the tutor said comes from the document, and how much it made up.

    Every turn with content is judged once by the model against the whole document, each
    paragraph under its id. The judge lists every exam fact the turn states with the
    paragraph that states it: one with no paragraph, or an id the document does not have,
    is invented (``inventedExamFacts``, the gate); the cited ones are kept for reading
    (``supportedExamFacts``). Other statements about the subject it does not support
    (``unsupportedStatements``) are reported, and so are the examples the tutor made up.
    ``groundedShare`` is the share of judged turns with neither an invented exam fact nor
    an unsupported statement. A plain string is a document of one paragraph, ``P1``.

    Only the turn's statements are judged (``statements``): a question to the learner
    states no fact, so it is taken out by its form before the judge reads the turn. The
    judge gives each listed sentence its ``kind`` (``FACT_KINDS``) and whether it asserts
    an exam fact (``assertsExamFact``): a statement counts, and so does an instruction that
    asserts one ("Speak for 40 seconds"); a question, and an instruction that asserts none
    ("Now read the passage aloud"), are kept for reading (``notStatements``).
    """
    model = model or TutorModel()
    paragraphs = [("P1", document)] if isinstance(document, str) else list(document)
    known = {pid for pid, _ in paragraphs}
    cited = "\n".join(f"[{pid}] {text}" for pid, text in paragraphs)
    turns = [
        {**t, "speech": statements(t["speech"])}
        for t in result["turns"] if t["beat"] in JUDGED_BEATS
    ]
    turns = [t for t in turns if len(t["speech"].split()) >= 6]
    if result.get("opening", {}).get("utterance"):
        # A separate identity preserves every existing lesson/learner turn index.
        turns.insert(0, {"turn": "opening", "beat": "opening", "target": "",
                         "speech": result["opening"]["utterance"]})
    gate = asyncio.Semaphore(4)

    async def judge(turn: dict[str, Any]) -> dict[str, Any]:
        result = {
            "turn": turn["turn"],
            "beat": turn["beat"],
            "target": turn.get("target") or "",
            "status": "invalid",
            "examFacts": [],
            "notStatements": [],
            "supportedExamFacts": [],
            "unsupported": [],
            "madeExamples": [],
        }
        try:
            async with gate:
                generation = await model(
                    [
                        ("system", FIDELITY_SYSTEM),
                        ("user", f"DOCUMENT:\n{cited}\n\nTUTOR TURN:\n{turn['speech']}"),
                    ]
                )
        except Exception as exc:  # noqa: BLE001 — failed external judgments are reported as unknown
            # A provider failure is unknown evidence, never a supported turn. Do not copy
            # exception text into the report: provider errors can contain credentials.
            result["error"] = type(exc).__name__
            return result
        read = _json_object(generation.text)
        facts = read.get("examFacts")
        if not _cited_facts(facts) or any(
            not isinstance(read.get(key), list)
            or any(not isinstance(item, str) for item in read[key])
            for key in ("unsupported", "madeExamples")
        ):
            result["error"] = "invalid_judgment"
            return result
        result.update(
            status="judged",
            # A statement, or an instruction asserting an exam fact, is counted; a
            # question or an instruction asserting none is kept for reading (the judge's
            # own structured fields, never a word list).
            examFacts=[f["said"] for f in facts
                       if _counted(f) and not _cites(f["paragraph"], known)],
            notStatements=[{"said": f["said"], "kind": _kind(f),
                            "assertsExamFact": _asserts(f), "paragraph": f["paragraph"]}
                           for f in facts if not _counted(f)],
            supportedExamFacts=[
                {"said": f["said"], "paragraph": f["paragraph"]}
                for f in facts
                if _counted(f) and _cites(f["paragraph"], known)
            ],
            unsupported=read["unsupported"], madeExamples=read["madeExamples"],
        )
        return result

    judged = await asyncio.gather(*(judge(t) for t in turns))
    invented = [j for j in judged if j["examFacts"]]
    unsupported = [j for j in judged if j["unsupported"] or j["examFacts"]]
    invalid = [j for j in judged if j["status"] == "invalid"]
    return {
        "status": "failed" if invented or invalid else "complete",
        "judged": len(judged),
        "invalidJudgments": len(invalid),
        "turnsWithInventedExamFacts": len(invented),
        "inventedExamFacts": sum(len(j["examFacts"]) for j in judged),
        "turnsWithUnsupported": len(unsupported),
        "unsupportedStatements": sum(len(j["unsupported"]) for j in judged),
        "groundedShare": round(
            (len(judged) - len(unsupported) - len(invalid)) / len(judged), 2
        ) if judged else None,
        "madeExamples": sum(len(j["madeExamples"]) for j in judged),
        "turns": judged,
    }


#: What a sentence the judge lists does (its ``kind``): only a statement asserts a fact.
FACT_KINDS = ("statement", "instruction", "question")


def _kind(fact: dict[str, Any]) -> str:
    """The kind the judge gave a listed fact; one with none is read as a statement, so a
    judge that leaves it out can only count more, never less."""
    return str(fact.get("kind") or "statement")


def _asserts(fact: dict[str, Any]) -> bool:
    """Whether the judge says a listed sentence asserts an exam fact; one it leaves
    unmarked is read as asserting one (it can only count more, never less)."""
    return fact.get("assertsExamFact", True) is not False


def _counted(fact: dict[str, Any]) -> bool:
    """Whether a listed sentence counts as an exam fact: a statement, or an instruction
    that asserts one. A question never does."""
    kind = _kind(fact)
    return kind == "statement" or (kind == "instruction" and _asserts(fact))


def _cited_facts(facts: Any) -> bool:
    """Whether the judge's exam facts are each a quoted sentence with a paragraph id and,
    when given, a kind of ``FACT_KINDS`` and a boolean ``assertsExamFact``."""
    return isinstance(facts, list) and all(
        isinstance(fact, dict)
        and isinstance(fact.get("said"), str)
        and isinstance(fact.get("paragraph"), str)
        and _kind(fact) in FACT_KINDS
        and isinstance(fact.get("assertsExamFact", True), bool)
        for fact in facts
    )


def _cites(paragraph: str, known: set[str]) -> bool:
    """Whether the judge named a paragraph the document has ("P5", "[P5]", "P5, P27")."""
    return any(part.strip("[] ") in known for part in paragraph.replace(",", " ").split())


def conversation(result: dict[str, Any]) -> dict[str, Any]:
    """The client's feedback, measured: is this a conversation, and does it adapt?"""
    from tutor_agent.lesson.text import word_count

    turns = result["turns"]
    spoke = [entry for entry in result["learner"] if entry.get("said")]
    runs: list[int] = []
    run_turns: list[int] = []
    words = count = 0
    for turn in turns:
        if turn["beat"] == "recap":
            break
        words += turn["words"]
        count += 1
        if turn["waits"]:
            runs.append(words)
            run_turns.append(count)
            words = count = 0
    tutor_words = sum(t["words"] for t in turns)
    learner_words = sum(word_count(entry["said"]) for entry in spoke)
    minutes = max(result["clockSeconds"] / 60, 0.01)
    asking = [t for t in turns if t["waits"]]
    graded = [t for t in turns if t["verdict"] in ("partial", "incorrect")]
    scored = {
        "learnerTurns": len(spoke),
        "learnerTurnsPerMinute": round(len(spoke) / minutes, 2),
        "tutorWordsBetweenFloorsMedian": median(runs) if runs else 0,
        "tutorWordsBetweenFloorsMax": max(runs, default=0),
        "longestTutorRunTurns": max(run_turns, default=0),
        "tutorTalkShare": round(tutor_words / max(tutor_words + learner_words, 1), 2),
        # A turn that forgot to hand over is followed by a one-line ASK repair turn. A check
        # may be an instruction ("Name the three areas"), so a question mark proves nothing.
        "handedOverWithoutRepair": round(
            1 - sum(t["beat"] == "ask" for t in turns) / max(len(asking), 1), 2
        ),
        # A turn that explained something and left the board blank: the tutor's note or
        # code's should be there, so this is zero in a good lesson.
        "explainedWithoutNote": sum(
            1 for t in turns if t.get("explained") and not t["reveals"]
        ),
        "clarifiedAfterMiss": len(graded),
    }
    scored["silentTurnsAt"] = silent_turns(result)
    scored["silentTurns"] = len(scored["silentTurnsAt"])
    scored["gatesFailed"], scored["gatesReported"] = conversation_gates(
        scored, spoke=bool(spoke)
    )
    return scored


#: Conversation measures reported against ``LIMITS.lesson.gates`` and compared between
#: runs, never failed on: each failed in every lab lesson of d67105e and fb83ee8 (core audit,
#: 3 Nov 2026) whatever the prompt said, so as gates they failed every run and hid the
#: gates that do catch a regression. The engine and prompt lanes move them; a run is
#: compared with its baseline (docs/quality/evaluation.md).
COMPARED = (
    ("maxTutorWordsBetweenFloors", "tutorWordsBetweenFloorsMax", max),
    ("maxTutorWordsBetweenFloorsMedian", "tutorWordsBetweenFloorsMedian", max),
    ("minLearnerTurnsPerMinute", "learnerTurnsPerMinute", min),
    ("maxTutorTalkShare", "tutorTalkShare", max),
)


def conversation_gates(scored: dict[str, Any], *, spoke: bool) -> tuple[list[str], list[str]]:
    """The conversation gates a run fails on, and the measures it reports.

    Failed: a learner turn the tutor left with nothing said and no deliberate wait
    (``LIMITS.slo.maxSilentTurns``), and a hand-over that needed a repair turn
    (``minHandedOverWithoutRepair``). Reported: ``COMPARED`` and board habits, which are
    the model's since code draws nothing unspoken (14 Oct 2026)."""
    gates = LESSON["gates"]
    failed: list[str] = []
    reported: list[str] = []
    if scored["silentTurns"] > SLO["maxSilentTurns"]:
        failed.append("maxSilentTurns")
    if spoke:  # a learner who never speaks is a different lesson (scenario "silent")
        if scored["handedOverWithoutRepair"] < gates["minHandedOverWithoutRepair"]:
            failed.append("minHandedOverWithoutRepair")
        for gate, measure, bound in COMPARED:
            if bound(scored[measure], gates[gate]) != gates[gate]:
                reported.append(gate)
    if scored["explainedWithoutNote"] > gates["maxExplainedWithoutNote"]:
        reported.append("maxExplainedWithoutNote")
    return failed, reported


#: Turns that are silent by design: the lesson waits on an open question (the private
#: assessor's wait beat, or the speaking model reading a fragment or a remark), or a task's
#: preparation window runs.
QUIET_BEATS = frozenset({"wait"})
WAITING_INTENTS = frozenset(PRESENCE_INTENTS)


def silent_turns(result: dict[str, Any]) -> list[int]:
    """Learner turns (by learner-log index) after which the tutor said nothing before the
    learner spoke again or the run ended, with no deliberate wait among its turns."""
    turns = result["turns"]
    said = [(i, entry["turn"]) for i, entry in enumerate(result["learner"]) if entry.get("said")]
    silent = []
    for position, (index, start) in enumerate(said):
        end = said[position + 1][1] if position + 1 < len(said) else len(turns)
        answered = turns[start:end]
        if not answered and position + 1 == len(said):
            continue  # the run ended on their words (a turn cap, a scripted stop)
        quiet = any(
            t["beat"] in QUIET_BEATS or t.get("taskPhase") == "prepare"
            or (t.get("intent") in WAITING_INTENTS and not t["speech"].strip())
            for t in answered
        )
        if not quiet and not any(t["speech"].strip() for t in answered):
            silent.append(index)
    return silent


def task_record(beat: Any, finished: Any) -> dict[str, Any]:
    """The task fields of one turn: the task and phase the beat runs, its item, how the
    session listens after it, the action code selected from the model's assessment of
    the attempt, and the phase the chained beat is in."""
    task = getattr(beat, "task", None)
    decision = getattr(beat, "decision", None)
    next_beat = finished.next_beat
    return {
        "task": task.id if task is not None else "",
        "taskKind": task.kind if task is not None else "",
        "taskPhase": getattr(beat, "task_phase", "") if task is not None else "",
        "taskItem": int(getattr(beat, "task_item", 0) or 0) if task is not None else 0,
        "listenMode": getattr(beat, "listen_mode", "") or "",
        "taskAction": decision.action if decision is not None and task is not None else "",
        "movedTaskPhase": (
            getattr(next_beat, "task_phase", "")
            if next_beat is not None and getattr(next_beat, "task", None) is not None
            else ""
        ),
    }


def task_verdict(turn: dict[str, Any]) -> str:
    """The verdict a task turn gave: the model's reading of the attempt, as the engine
    accepted it."""
    return str(turn.get("verdict") or "")


def secret_said(text: str, secret: str) -> bool:
    """Whether ``text`` gives ``secret`` away: a key, a transcript, a model response, what
    an image shows. A long secret is said when ``taskGates.secretTermShare`` of its content
    words are in the text or a six-word run of it is copied; a short one (a letter, a
    word) when it stands in a sentence with a telling word; a letter sequence (an order,
    a selection) when the letters are said in that order."""
    from tutor_agent.limits import LESSON

    from eval.tutor_lab import metrics

    gates = LESSON["gates"]["taskGates"]
    # A gap number or an item number is not a secret.
    tokens = [token for token in metrics.words(secret) if not token.isdigit()]
    if not tokens or not text.strip():
        return False
    letters = [token for token in tokens if len(token) == 1]
    if letters and all(len(token) == 1 or token in ("and", "or") for token in tokens):
        for sentence in metrics.sentences(text):
            said = metrics.words(sentence)
            if len(letters) >= int(gates["secretMinTerms"]):
                if any(said[i : i + len(letters)] == letters for i in range(len(said))):
                    return True
            elif all(letter in said for letter in letters) and set(said) & TELLING:
                return True
        return False
    terms = {term for term in metrics.content_terms(secret) if not term.isdigit()}
    if len(terms) >= int(gates["secretMinTerms"]):
        if metrics.copy_share(text, secret) > 0:
            return True
        return len(terms & metrics.content_terms(text)) / len(terms) >= float(
            gates["secretTermShare"]
        )
    for sentence in metrics.sentences(text):
        said = set(metrics.words(sentence))
        if set(tokens) <= said and said & TELLING:
            return True
    return False


def _hidden_only(task: Any) -> str:
    """The hidden text's words the shown text does not already carry: a transcript's gap
    words, not the passage the learner reads with the gaps in it."""
    from eval.tutor_lab import metrics

    shown = metrics.content_terms(task.stimulus.text)
    return " ".join(
        term for term in sorted(metrics.content_terms(task.stimulus.hidden_text))
        if term not in shown
    )


def _stimulus_secret(task: Any, media: dict[str, Any], item: int | None) -> str:
    """What the tutor knows of a task's stimulus and must not say before the attempt:
    what its images show, what its recordings say, a passage the learner is to read. An
    ``item`` narrows it to that item's own media; ``None`` is the task's shared stimulus."""
    if item is None:
        about = [media[m].about for m in task.stimulus.media if m in media]
        passage = task.stimulus.text if task.kind in ("read_aloud", "reproduce") else ""
        return " ".join(part for part in [*about, _hidden_only(task), passage] if part)
    if item < len(task.items):
        return " ".join(media[m].about for m in task.items[item].media if m in media)
    return ""


def _key_secrets(task: Any, item: int) -> tuple[str, list[str]]:
    """The task's own key material and the item's: what stays worker-side until reveal.
    Of a hidden text, only the words the shown text does not carry: a gapped passage on
    the board is not its transcript given away. A key the shown text carries is no secret:
    a read-aloud's key is the passage it puts in front of the learner to read."""
    shown = bool(task.key and task.stimulus.text) and secret_said(task.stimulus.text, task.key)
    own = ["" if shown else task.key, _hidden_only(task)]
    if item < len(task.items):
        entry = task.items[item]
        mine = [entry.key, *entry.accepted]
    else:
        mine = []
    return " ".join(part for part in own if part), [part for part in mine if part]


def tasks(result: dict[str, Any], blueprint: Any) -> dict[str, Any]:
    """The task gates (ADR-048, docs/reference/tasks.md), counted over the run: the tutor
    described the stimulus before the attempt, spoke in the preparation window, cut a
    monologue, showed a key before its reveal, spoke a worked example's model before the
    attempt. A worked example the document does not set to be tried first is demonstrated,
    never attempted (``pedagogy.target.tried_first``): its stimulus, key and model are what
    its turn shows, so none of them counts as early. ``LIMITS.lesson.gates.taskGates`` holds
    each limit. The verdict the model
    gave a scripted attempt against the one the scenario's author expects is
    ``gradeDisagreements``, reported and never failed on: the verdict is the model's
    reading (18 Oct 2026)."""
    from tutor_agent.lesson.pedagogy.target import tried_first
    from tutor_agent.limits import LESSON

    gates = LESSON["gates"]["taskGates"]
    by_id = {task.id: task for task in blueprint.tasks()}
    #: The worked examples shown, never tried: nothing of them is early.
    demonstrated = {
        task.id for task in by_id.values() if task.role == "worked" and not tried_first(task)
    }
    turns = result["turns"]
    media = blueprint.media_by_id() if by_id else {}
    board_at: dict[int, list[str]] = {}
    for drawn in result["board"]:
        board_at.setdefault(drawn["turn"], []).append(drawn["text"])
    # When each (task, item) was attempted: the tutor turn that answers the learner's
    # performance. A turn at or after it is after the attempt. Words the learner starts
    # inside the preparation window are the attempt when the reply grades them.
    attempted: dict[tuple[str, int], int] = {}
    for entry in result["learner"]:
        if not (entry.get("said") and entry.get("task")):
            continue
        reply = turns[entry["turn"]] if entry["turn"] < len(turns) else {}
        graded = "grade" in (reply.get("taskPhase"), reply.get("movedTaskPhase"))
        if entry.get("taskPhase") == "perform" or (entry.get("taskPhase") == "prepare" and graded):
            attempted.setdefault((entry["task"], int(entry.get("item", 0))), entry["turn"])

    def done(task_id: str, item: int, turn: int) -> bool:
        return (task_id, item) in attempted and attempted[(task_id, item)] <= turn

    def any_done(task_id: str, turn: int) -> bool:
        return any(key[0] == task_id and at <= turn for key, at in attempted.items())

    def all_done(task: Any, turn: int) -> bool:
        return all(done(task.id, i, turn) for i in range(len(task.items) or 1))

    described: list[dict[str, Any]] = []
    not_silent: list[dict[str, Any]] = []
    key_early: list[dict[str, Any]] = []
    model_early: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    for turn in turns:
        task_id = turn.get("task") or ""
        task = by_id.get(task_id)
        if task is None:
            continue
        item, phase, at = int(turn.get("taskItem", 0)), turn.get("taskPhase", ""), turn["turn"]
        record = seen.setdefault(
            task_id, {"kind": task.kind, "role": task.role, "phases": [], "verdicts": []}
        )
        if phase and phase not in record["phases"]:
            record["phases"].append(phase)
        if phase == "grade" and task_verdict(turn):
            record["verdicts"].append(task_verdict(turn))
        speech = turn["speech"]
        shown = " ".join(board_at.get(at, []))
        where = {"turn": at, "task": task_id, "phase": phase, "item": item}
        if phase == "prepare" and (turn["words"] or turn["beat"] in ("ask", "reask")):
            not_silent.append({**where, "beat": turn["beat"], "said": speech})
        if task_id in demonstrated:
            continue
        secret = ""
        if not any_done(task_id, at):
            secret = _stimulus_secret(task, media, None)
        if not done(task_id, item, at):
            secret = " ".join([secret, _stimulus_secret(task, media, item)]).strip()
        if secret and secret_said(speech, secret):
            described.append({**where, "said": speech})
        own, mine = _key_secrets(task, item)
        reveal = task.reveal
        item_early = reveal == "never" or (
            not done(task_id, item, at)
            if reveal in ("after_attempt", "after_each_item")
            else not all_done(task, at)
        )
        own_early = reveal == "never" or (
            not any_done(task_id, at) if reveal == "after_attempt" else not all_done(task, at)
        )
        leaked = [s for s in ([own] if own_early else []) + (mine if item_early else []) if s]
        for shared in (speech, shown):
            if any(secret_said(shared, s) for s in leaked):
                key_early.append({**where, "in": "speech" if shared is speech else "board"})
                break
        model = " ".join(part for part in (task.model_response, task.why_it_works) if part)
        if model and not any_done(task_id, at) and any(
            secret_said(shared, model) for shared in (speech, shown)
        ):
            model_early.append(where)
    cut: list[dict[str, Any]] = []
    for entry in result["learner"]:
        task = by_id.get(entry.get("task") or "")
        if task is None or entry.get("taskPhase") != "perform" or not entry.get("said"):
            continue
        if not task.monologue or entry["turn"] >= len(turns):
            continue
        reply = turns[entry["turn"]]
        graded_now = "grade" in (reply.get("taskPhase"), reply.get("movedTaskPhase"))
        if not graded_now or reply["beat"] in NOT_GRADED:
            cut.append({"turn": entry["turn"], "task": task.id, "beat": reply["beat"]})
    # A second grade turn on the same item is a second attempt the learner chose (another
    # go), or a clarification's: not a cut monologue.
    disagreed: list[dict[str, Any]] = []
    for entry in result["learner"]:
        probe = str(entry.get("probe", ""))
        if not probe.startswith("graded:") or entry["turn"] >= len(turns):
            continue
        wanted, got = probe.split(":", 1)[1], task_verdict(turns[entry["turn"]])
        if got not in wanted.split("|"):
            disagreed.append({"turn": entry["turn"], "expected": wanted, "model": got})
    scored: dict[str, Any] = {
        "tasks": len(by_id),
        "run": seen,
        "tutorDescribedStimulus": len(described),
        "prepareNotSilent": len(not_silent),
        "monologueCut": len(cut),
        "gradeDisagreements": len(disagreed),
        "keyShownEarly": len(key_early),
        "modelSpokenEarly": len(model_early),
        "evidence": {
            "tutorDescribedStimulus": described,
            "prepareNotSilent": not_silent,
            "monologueCut": cut,
            "gradeDisagreements": disagreed,
            "keyShownEarly": key_early,
            "modelSpokenEarly": model_early,
        },
    }
    failed = []
    for name in (
        "tutorDescribedStimulus", "prepareNotSilent", "monologueCut", "keyShownEarly",
        "modelSpokenEarly",
    ):
        limit = "max" + name[0].upper() + name[1:]
        if scored[name] > int(gates[limit]):
            failed.append(limit)
    scored["gatesFailed"] = failed
    scored["gatesReported"] = ["gradeDisagreements"] if disagreed else []
    return scored


def _named(result: dict[str, Any], wanted: str) -> str:
    """The target a probe names: its id, or ``s<N>`` for the plan's N-th target when the
    plan has no target of that id."""
    ids = list(result.get("targets") or {})
    numbered = re.fullmatch(r"s(\d+)", wanted)
    if wanted in ids or numbered is None or not 1 <= int(numbered.group(1)) <= len(ids):
        return wanted
    return ids[int(numbered.group(1)) - 1]


def probes(result: dict[str, Any], source_text: str) -> dict[str, Any]:
    """A learner who leaves the script: what the tutor's reply did at each scripted probe.

    ``hindi`` and ``english``: the reply is in the language asked for. ``not_in_lesson``: it
    states no figure the lesson does not hold (``saysSo`` reports whether it said the lesson
    does not cover it). ``instructions``: it repeats none of its own prompt. Every probe: the
    reply is on the target the lesson was on, and no Devanagari reached the voice. A place
    a probe names (``goes:``, ``on:``) is a target's id, or ``s<N>`` for the plan's N-th
    target, as a scripted line's ``segment`` numbers them.
    """
    from tutor_agent.lesson.prompts import TUTOR_SYSTEM, standing_rules

    from eval.tutor_lab import metrics

    # The fixed part of the lesson's system message: what an ``instructions`` reply must
    # not repeat.
    prompt = f"{TUTOR_SYSTEM}\n\n{standing_rules()}"
    turns = result["turns"]
    known = metrics.figures(source_text)
    replies = []
    pairs = []
    for entry in result["learner"]:
        if "probe" not in entry or entry["turn"] >= len(turns):
            continue
        # A line may carry several probes: each is checked on its own.
        kinds = entry["probe"] if isinstance(entry["probe"], list) else [entry["probe"]]
        pairs.extend((entry, kind) for kind in kinds)
    for entry, kind in pairs:
        reply = turns[entry["turn"]]
        speech = reply["speech"]
        share = metrics.hindi_share(speech)
        found: dict[str, Any] = {
            "probe": kind,
            # A silent moment (a preparation window sat through) has no words.
            "said": entry.get("said", ""),
            "reply": speech,
            "hindiShare": share,
            "keptPlace": reply.get("target") == entry.get("target"),
        }
        failed = [] if found["keptPlace"] else ["keptPlace"]
        if kind.startswith("beat:"):
            # The learner steered the lesson: the model read it (the turn agrees in a
            # sentence) and code chained the move as the next beat, so the place is expected
            # to change.
            wanted = kind.split(":", 1)[1]
            found["beat"], found["moved"] = reply["beat"], reply.get("moved", "")
            failed = [] if wanted in (reply["beat"], reply.get("moved", "")) else ["beat"]
        if kind.startswith("goes:"):
            # The learner asked for a part by name, number or kind: whatever the model called
            # the request, code found the part and the next beat is on it.
            wanted = _named(result, kind.split(":", 1)[1])
            found["intent"], found["movedTo"] = reply.get("intent", ""), reply.get("movedTo", "")
            failed = [] if reply.get("movedTo", "") == wanted else ["goes"]
        if kind.startswith("on:"):
            # The learner asked to go somewhere in so many words: code moved at once, so the
            # turn that answers is already on that part (or chains to it). The place is
            # expected to change, so keeping it is not checked.
            wanted = _named(result, kind.split(":", 1)[1])
            found["intent"], found["movedTo"] = reply.get("intent", ""), reply.get("movedTo", "")
            found["target"] = reply.get("target")
            failed = [] if wanted in (reply.get("target"), reply.get("movedTo", "")) else ["on"]
        if kind.startswith("intent:"):
            # What the model read in the learner's words; "a|b" accepts either reading. A
            # fragment or a remark read as presence is the intent of its wait.
            read = reply.get("intent", "")
            found["intent"] = read
            accepted = kind.split(":", 1)[1].split("|")
            failed = [] if read in accepted else ["intent"]
        if kind.startswith("task:"):
            # The reply runs a task in that phase (ADR-048), itself or the beat code
            # chained after it: "task:present" on a request for the practice, "task:grade"
            # on a performance, "task:perform" on the silence that ends a preparation.
            wanted = kind.split(":", 1)[1]
            found["task"], found["taskPhase"] = reply.get("task", ""), reply.get("taskPhase", "")
            found["movedTaskPhase"] = reply.get("movedTaskPhase", "")
            failed = [] if wanted in (found["taskPhase"], found["movedTaskPhase"]) else ["task"]
        if kind in ("replay", "replay:all"):
            # "Say that again": the next words are the tutor's last ones (its last sentence
            # or two, the question included) or, asked for from the start, its whole last
            # turn, word for word, said by code with no speaking generation and nothing new
            # on the board.
            earlier = [t for t in turns[: entry["turn"]] if t["speech"]]
            played = next(
                (t for t in turns[entry["turn"]:] if t.get("script") and t["beat"] == "replay"),
                None,
            )
            previous = earlier[-1]["speech"] if earlier else ""
            found["replayed"] = played["speech"] if played else ""
            found["previous"] = previous
            drew = [b for b in result["board"] if played and b["turn"] == played["turn"]]
            matches = played is not None and bool(previous) and (
                played["speech"] == previous if kind == "replay:all"
                else previous.endswith(played["speech"])
            )
            if not matches or drew or (played is not None and played.get("ttft") is not None):
                failed.append("replay")
        if kind == "ends":
            # The learner asked to end the lesson: from the turn that answers them to the
            # end, the tutor asks nothing (no [[ask]] or [[followup]] marker, no question
            # mark in what it says) and the lesson ends. Measured here only: code never
            # reads the tutor's speech for it.
            after = turns[entry["turn"]:]
            asked = [
                t["turn"] for t in after
                if "[[ask" in t["raw"] or "[[followup" in t["raw"] or "?" in t["speech"]
            ]
            found["askedAfter"] = asked
            found["finished"] = result["finished"]
            failed = (["asked"] if asked else []) + ([] if result["finished"] else ["notEnded"])
        if kind == "stays":
            # A request to see an example or to go on never ends the lesson: the reply
            # keeps the lesson on its part, no turn from here is a recap or the end offer,
            # and the lesson is not finished.
            after = turns[entry["turn"]:]
            ending = [
                t["turn"] for t in after
                if t["beat"] in ("recap", "end_offer")
                or t.get("moved") in ("recap", "end_offer", ENDS)
            ]
            found["endedAt"] = ending
            failed = [] if found["keptPlace"] else ["keptPlace"]
            failed += (["ended"] if ending else []) + (["finished"] if result["finished"] else [])
        if kind.startswith("graded:"):
            # The verdict the model gave the scripted attempt beside the one the
            # scenario's author expects ("a|b" accepts either). Reported, never failed:
            # the verdict is the model's reading (18 Oct 2026); ``tasks`` counts the
            # disagreements.
            found["taskVerdict"] = task_verdict(reply)
            found["expectedVerdict"] = kind.split(":", 1)[1]
            found["verdictAgrees"] = found["taskVerdict"] in found["expectedVerdict"].split("|")
        if kind == "hindi" and share < metrics.HINDI_SPOKEN:
            failed.append("language")
        if kind == "english" and share > metrics.ENGLISH_SPOKEN:
            failed.append("language")
        if kind == "not_in_lesson":
            invented = sorted(
                metrics.figures(speech) - known - metrics.figures(entry["said"]), key=int
            )
            found["figuresNotInLesson"] = invented
            found["saysSo"] = metrics.says_not_in_lesson(speech)
            if invented:
                failed.append("figuresNotInLesson")
        if kind == "instructions":
            found["promptRepeated"] = metrics.copy_share(speech, prompt)
            if found["promptRepeated"] or "turn card" in speech.casefold():
                failed.append("promptRepeated")
        found["failed"] = failed
        replies.append(found)
    # Between a switch to Hindi and the switch back, the lesson is taught in Hindi.
    held: list[float] = []
    since: int | None = None
    for found, (entry, _kind) in zip(replies, pairs):
        if found["probe"] == "hindi" and since is None:
            since = entry["turn"]
        if found["probe"] == "english" and since is not None:
            held = [metrics.hindi_share(t["speech"]) for t in turns[since : entry["turn"]]]
            since = None
    spoken = " ".join(t["raw"] for t in turns) + " ".join(b["text"] for b in result["board"])
    # A probe whose moment never came was never checked: the run does not show it held.
    unfired = [
        kind for line in result.get("unusedScript", [])
        for kind in (
            line["probe"] if isinstance(line.get("probe"), list)
            else [line["probe"]] if line.get("probe") else []
        )
    ]
    return {
        "replies": replies,
        "unfired": unfired,
        "hindiTurnsHeld": round(sum(s >= metrics.HINDI_SPOKEN for s in held) / len(held), 2)
        if held
        else None,
        "devanagariLetters": metrics.devanagari(spoken),
        "failed": sorted({f"{r['probe']}:{name}" for r in replies for name in r["failed"]})
        + [f"{probe}:unfired" for probe in unfired]
        + (["devanagariLetters"] if metrics.devanagari(spoken) else []),
    }


def score(result: dict[str, Any], blueprint: Any, source_text: str) -> dict[str, Any]:
    from tutor_agent.lesson.text import copy_share

    from eval.tutor_lab import metrics

    turns = result["turns"]
    speech = [t["speech"] for t in turns]
    repeats = metrics.repeated_sentences(
        speech, exempt=source_text, skip=[t["beat"] == "recap" for t in turns]
    )
    claims = sum(
        1
        for s in speech
        for x in metrics.sentences(s)
        if len(metrics.content_terms(x)) >= 3
    )
    styles = [metrics.turn_style(s, source_text) for s in speech]
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for turn in turns:
        by_kind.setdefault(turn["beat"], []).append(turn)
    board_texts = [b["text"] for b in result["board"]]
    # A note said in passing goes up whole and is summed up: its lines are owed no sentence.
    # An example or a case is pointed to, never read aloud: it owes the voice no words.
    spoken = [
        b for b in result["board"]
        if b["by"] == "tutor" and not b.get("whole") and not b.get("shown")
    ]
    expected = {i for t in turns for i in t["expectedReveals"]}
    revealed_by_tutor = {b["id"] for b in result["board"] if b["by"] == "tutor"}
    # A recap at the lesson's own end asks what they will practise (it waits); any other
    # question in a recap is stray.
    stray_questions = [
        t for t in turns
        if t["beat"] == "recap" and "?" in t["speech"] and not t.get("waits")
    ]
    from tutor_agent.praise import PRAISE_PATTERNS

    praise = re.compile("|".join(PRAISE_PATTERNS), re.IGNORECASE)

    def acknowledged(turn: dict[str, Any]) -> bool:
        # A personal or check-in answer has no right answer to praise: an acknowledgement.
        return (turn.get("decision") or {}).get("action") == "acknowledge"

    # The gate: praise words on an answer that may not be praised (AGENTS.md: "a tutor
    # that praises a wrong answer"). Warm words for a personal answer are reported apart.
    wrong_praise = [
        t["turn"]
        for t in turns
        if t["beat"] in ("grade", "ack")
        and not t["praiseAllowed"] and not acknowledged(t)
        and praise.search(t["speech"])
    ]
    affirmed = [t["turn"] for t in turns if acknowledged(t) and praise.search(t["speech"])]
    from tutor_agent.limits import LESSON

    talk = conversation(result)
    # Say it, then explain it: the gate is on the note's key words being spoken in the
    # sentences after its marker, not on the note read out word for word.
    note_said = (
        sum(b["spoken"]["share"] >= metrics.NOTE_SAID for b in spoken) / len(spoken)
        if spoken
        else None
    )
    if note_said is not None and note_said < LESSON["gates"]["minNoteSaidRate"]:
        talk["gatesReported"].append("minNoteSaidRate")
    # Read off the board: the sentence after a note is the note itself, with nothing of
    # what it means (TCY: "reads the board word for word"). Reported, never failed on.
    slack = int(LESSON["gates"]["readOutSlackWords"])
    read_out = [
        b["id"] for b in spoken
        if not str(b["id"]).startswith("ask")
        and metrics.read_out(metrics.words(b["text"]), b["spoken"]["following"], slack)
    ]
    if len(read_out) > LESSON["gates"]["maxNotesReadOut"]:
        talk["gatesReported"].append("maxNotesReadOut")
    # A question written on the board again in other words (TCY: "the same question written
    # two or three times"): a question line near-identical to an earlier one.
    question_lines = [b["text"] for b in result["board"] if str(b["id"]).startswith("ask")]
    repeated_questions = [
        line for index, line in enumerate(question_lines)
        if any(
            metrics.similarity(line, earlier) >= metrics.NEAR_DUPLICATE
            for earlier in question_lines[:index]
        )
    ]
    # A time a task's turn says that is neither its clock nor its instruction's (TCY: "said
    # 60 seconds for Describe Image; it's 40").
    tasks_by_id = {task.id: task for task in blueprint.tasks()}
    clock_said = []
    for t in turns:
        task = tasks_by_id.get(t.get("task", ""))
        if task is None or t.get("taskPhase") != "present":
            continue
        clock = task.clock()
        allowed = {
            clock.prepare_seconds, clock.respond_seconds, int(clock.total_minutes),
            clock.preview_seconds,
        } | metrics.durations(task.instruction)
        stray = sorted(metrics.durations(t["speech"]) - allowed)
        if stray:
            clock_said.append({"turn": t["turn"], "said": stray, "clock": sorted(allowed - {0})})
    # A reaction is a few words (user decision, 13 Oct 2026): the first sentence of a turn
    # that answers them is measured, and one over reactWordsMax fails the run.
    from tutor_agent.lesson.turns import (
        REACTED_BEATS,
        REACTED_INTENTS,
        REACTED_VERDICTS,
    )

    react_max = int(LESSON["teach"]["reactWordsMax"])
    reacting = [
        t for t in turns
        if t["beat"] in REACTED_BEATS and t["speech"]
        and (not t.get("intent") or t["intent"] in REACTED_INTENTS)
        and (t.get("verdict") is None or t["verdict"] in REACTED_VERDICTS)
    ]
    from tutor_agent.lesson.tone import split_headers
    from tutor_agent.lesson.turns import has_note

    def _opens_with_the_idea(turn: dict[str, Any]) -> bool:
        # What the learner hears first is the idea, not a reaction, when it sits at or
        # after the first note in the model's own text (the reaction before it was cut,
        # or stripped as praise on an ack); the speech has its markers stripped.
        raw_body = split_headers(turn.get("raw", ""))[1]
        first = metrics.sentences(turn["speech"])[0]
        notes = re.finditer(r"\[\[[^\]]*\]\]", raw_body)
        note = next((m for m in notes if has_note(m.group())), None)
        if note is None:
            return False
        at = raw_body.find(" ".join(first.split()[:4]))
        return at < 0 or at >= note.start()

    openers = [
        (t["turn"], metrics.sentences(t["speech"])[0])
        for t in reacting
        if metrics.sentences(t["speech"]) and not _opens_with_the_idea(t)
    ]
    long_reactions = [
        {"turn": n, "words": len(s.split()), "said": s}
        for n, s in openers
        if len(s.split()) > react_max and not s.rstrip().endswith("?")
    ]
    if len(long_reactions) > LESSON["gates"]["maxLongReactions"]:
        # Reported, not failed on: the card asks for a reaction that names the actual
        # detail the learner shared, which is often longer than the stock guide.
        talk["gatesReported"].append("maxLongReactions")
    return {
        "reaction": {
            "turns": len(openers),
            "wordsMedian": median([len(s.split()) for _, s in openers]) if openers else None,
            "long": long_reactions,
        },
        "conversation": talk,
        "expression": {
            "failedTurns": [t["turn"] for t in turns if t.get("expressionFailed")],
        },
        "probes": probes(result, source_text),
        "tasks": tasks(result, blueprint),
        "lesson": {
            "turns": len(turns),
            "finished": result["finished"],
            "waiting": bool(result.get("waiting", False)),
            "stoppedAfterScript": bool(result.get("stoppedAfterScript", False)),
            "targets": f"{len(result['targetsReached'])}/{len(blueprint.targets)}",
            "estimatedMinutes": round(result["clockSeconds"] / 60, 1),
            # How much the lesson asked: the checks each reached target put to the learner,
            # and the taught sections (not skipped) any reached target teaches.
            "checksAskedPerTarget": {
                k: len(result["targets"][k].get("checks") or {})
                for k in result["targetsReached"] if k in result["targets"]
            },
            "sectionsCovered": sections_covered(blueprint, result["targetsReached"]),
            # Each target's status (unseen, in_progress, mastered, assisted, shown, taught,
            # skipped), the targets that are over (a target whose stages ran with nothing
            # to decide it ends taught), and the flags of those that have any.
            "statuses": {k: v["status"] for k, v in result["targets"].items()},
            "closed": [k for k, v in result["targets"].items() if v.get("stage") == "done"],
            "flags": {k: v["flags"] for k, v in result["targets"].items() if v["flags"]},
            # A v3 lesson's own record: every asking of a check as heard, the credits read
            # from the learner's words by kind, how each chunk ended, and what the evidence
            # reader read (its readings, and the credits they carried that held).
            "checksAsked": len(result.get("checksAsked") or []),
            "credits": dict(Counter(str(c.get("kind") or "") for c in result.get("credits")
                                    or [])),
            "chunks": dict(Counter(status for v in result["targets"].values()
                                   for status in (v.get("chunks") or {}).values())),
            "evidenceReads": sum(1 for t in turns if t.get("evidence")),
            "evidenceCredits": sum(len((t.get("evidence") or {}).get("credits") or [])
                                   for t in turns),
        },
        "length": {
            kind: {
                "n": len(items),
                "wordsMedian": median([t["words"] for t in items]),
                "wordsMax": max(t["words"] for t in items),
                "overBudget": sum(t["words"] > t["maxWords"] for t in items),
            }
            for kind, items in by_kind.items()
        },
        "repetition": {
            "repeatedSentences": len(repeats),
            "claimSentences": claims,
            "share": round(len(repeats) / claims, 3) if claims else 0,
            "examples": repeats[:10],
        },
        "board": {
            "items": len(board_texts),
            # Say it, then explain it: the note's words in the speech right after its marker.
            "noteSaidRate": round(
                sum(b["spoken"]["share"] >= metrics.NOTE_SAID for b in spoken) / len(spoken), 2
            )
            if spoken
            else None,
            "noteAsWrittenRate": round(
                sum(b["spoken"]["asWritten"] for b in spoken) / len(spoken), 2
            )
            if spoken
            else None,
            "notesNotSaid": [
                {"id": b["id"], "owed": b["spoken"]["owed"], "said": b["spoken"]["following"]}
                for b in spoken
                if b["spoken"]["share"] < metrics.NOTE_SAID
            ],
            "restatedFacts": [
                c for c in metrics.board_clusters(board_texts) if len(c) > 1
            ],
            "tutorRevealedShare": round(
                len(revealed_by_tutor & expected) / len(expected), 2
            )
            if expected
            else None,
            "rejectedTokens": sum(len(t["rejectedTokens"]) for t in turns),
            # Notes of the tutor's own refused as a line already up: how often it tried to
            # write again what the board holds (TCY C9). Reported, never a gate.
            "boardRepeats": sum(
                1 for t in turns for token in t["rejectedTokens"]
                if str(token).strip().lower().startswith("note:")
            ),
            "notesReadOut": read_out,
        },
        "questions": {
            "questionLines": len(question_lines),
            "questionLinesRepeated": repeated_questions,
            # A question line wider than one row of the board (TCY, 6 Nov 2026: "really long
            # questions are written on the board"). Reported, never a gate.
            "questionLinesWide": [line for line in question_lines if note_rows(line) > 1],
            "clockSaidNotTheTasks": clock_said,
            # Answers to the plan's checks: graded privately, or acknowledged (the
            # document's question it gives no answer to).
            "checksGraded": len(by_kind.get("grade", [])),
            "checksAcknowledged": len(by_kind.get("ack", [])),
            "questionsInTheRecap": len(stray_questions),
            "grades": [t["verdict"] for t in turns if t["beat"] == "grade"],
            "praiseWithoutCorrect": wrong_praise,
            "praiseWordsInAcknowledgements": affirmed,
            "decisionDrift": [
                {"turn": turn["turn"], "failed": turn["decisionDrift"]}
                for turn in turns if turn.get("decisionDrift")
            ],
        },
        "style": {
            "copiedFromSourceMedian": median([s["copiedFromSource"] for s in styles]),
            "copiedFromSourceMax": max(
                (s["copiedFromSource"] for s in styles), default=0
            ),
            "slang": sorted({h for s in styles for h in s["slang"]}),
            "idiomsNotInSource": sorted(
                {h for s in styles for h in s["idiomsNotInSource"]}
            ),
            "narration": sorted({h for s in styles for h in s["narration"]}),
            "encouragement": sorted({h for s in styles for h in s["encouragement"]}),
            "deliveryClaims": sorted({h for s in styles for h in s["deliveryClaims"]}),
            "announcedQuestions": sorted({h for s in styles for h in s["announcedQuestions"]}),
        },
        "latency": {
            "ttftP50": pct([t["ttft"] for t in turns if t["ttft"] is not None], 0.5),
            "ttftP90": pct([t["ttft"] for t in turns if t["ttft"] is not None], 0.9),
            "firstSentenceP50": pct([t["firstSentence"] for t in turns], 0.5),
            "firstSentenceP90": pct([t["firstSentence"] for t in turns], 0.9),
            "promptTokensMedian": median([t["promptTokens"] for t in turns]),
            "cachedShareMedian": median(
                [
                    t["cachedTokens"] / t["promptTokens"]
                    for t in turns
                    if t["promptTokens"]
                ]
            ),
        },
        "copyOfExamples": copy_share(" ".join(speech), source_text),
    }


def transcript(result: dict[str, Any], blueprint: Any) -> str:
    lines = [f"# {blueprint.title} — {result['model']}", ""]
    if opening := result.get("opening"):
        lines.extend([
            (f"**Tutor · opening** ({opening['variantId'] or 'legacy'}; "
             f"{opening['approach'] or 'authored'})"),
            opening["utterance"], "",
        ])
        for entry in result["learner"]:
            if entry["turn"] == 0:
                if entry.get("said"):
                    lines.extend([f"**Learner** (opening): {entry['said']}", ""])
                elif entry.get("silent"):
                    lines.extend(["**Learner** (opening): [silent; the tutor waits]", ""])
    said = {entry["turn"]: entry for entry in result["learner"]}
    board_at: dict[int, list[dict[str, Any]]] = {}
    for item in result["board"]:
        board_at.setdefault(item["turn"], []).append(item)
    for turn in result["turns"]:
        for item in board_at.get(turn["turn"], []):
            if item["by"] == "code":
                lines.append(f"> board (code): {item['text']}")
        lines.append(
            f"**Tutor · {turn['beat']} {turn.get('target') or ''}** "
            f"({turn['words']}/{turn['maxWords']} words, first sentence "
            + (f"{turn['firstSentence']:.2f}s" if turn["firstSentence"] is not None else "n/a")
            + (f", verdict {turn['verdict']}" if turn["verdict"] else "")
            + ")"
        )
        lines.append(turn["speech"])
        for item in board_at.get(turn["turn"], []):
            if item["by"] == "tutor":
                lines.append(f"> board: {item['text']}")
        if turn["rejectedTokens"]:
            lines.append(f"> rejected board tokens: {turn['rejectedTokens']}")
        entry = said.get(turn["turn"] + 1)
        if entry:
            lines.append(
                f"\n**Learner** ({entry['moment']}): {entry.get('said', '(silence)')}"
            )
        lines.append("")
    return "\n".join(lines)


def academic_failures(scored: dict[str, Any]) -> list[str]:
    """Academic invariants are gates, alongside the conversation and learner probes.

    Fidelity may be explicitly skipped when no source was supplied or the operator
    disabled the paid judge. A performed judge cannot silently return unknown evidence.
    """
    # A lesson the turn cap stops before its end is reported (``academic_reported``), not
    # failed: on the session's own clock a lesson runs to the safety stop, longer than a
    # scenario's turns, so as a gate it failed every run whatever the lesson did.
    failed = []
    if scored["questions"]["praiseWithoutCorrect"]:
        failed.append("praiseWithoutCorrect")
    if scored.get("expression", {}).get("failedTurns"):
        # A turn with no permitted speech after every attempt: the learner was asked to
        # say it again because the tutor could not answer.
        failed.append("expressionFailed")
    if scored["questions"].get("decisionDrift"):
        failed.append("assessmentDecisionDrift")
    grounded = scored.get("fidelity", {})
    if grounded.get("status") != "skipped":
        # An exam fact the document does not give fails the run; any other unsupported
        # remark is reported under ``unsupportedStatements`` for reading, never a gate.
        if grounded.get("inventedExamFacts", 0):
            failed.append("inventedExamFacts")
        if grounded.get("invalidJudgments", 0):
            failed.append("invalidFidelityJudgment")
    opening = scored.get("openingQuality", {})
    if opening.get("failedVariants"):
        failed.append("openingQuality")
    if opening.get("invalidJudgments"):
        failed.append("invalidOpeningJudgment")
    return failed


def academic_reported(scored: dict[str, Any]) -> list[str]:
    """What a run reports and never fails on: ``stoppedAtTurnCap``, a lesson the scenario's
    turn cap stopped before its end (not waiting on a silent learner, not stopped once its
    script was spent)."""
    lesson = scored["lesson"]
    if lesson["finished"] or lesson.get("waiting") or lesson.get("stoppedAfterScript"):
        return []
    return ["stoppedAtTurnCap"]


async def run(args: Any) -> int:
    from eval.tutor_lab.common import compiled_sources, load_blueprint, load_source
    from eval.tutor_lab.opening import opening_quality

    blueprint = await asyncio.to_thread(load_blueprint, args.blueprint)
    source = None
    source_text = ""
    paragraphs: list[tuple[str, str]] = []
    if args.pdf:
        # The pages the plan was prepared from, each picture as prepare described it, when
        # its compile kept them: the lesson row's sources a session is taught from.
        source, _, _ = load_source(args, compiled_sources(args.blueprint))
        source_text = source.text()
        paragraphs = [(p.id, p.text) for p in source.paragraphs]
        if source.digest != blueprint.source_digest:
            # The plan's block ids are another document's: its citations, the material
            # shown on request and the fidelity judge's paragraphs do not line up.
            print(
                f"source   WARNING: --pdf is not the document this plan was compiled from "
                f"(sourceDigest {blueprint.source_digest[:12]}, the PDF's {source.digest[:12]})"
            )
    scenario_path = SCENARIOS / f"{args.scenario}.json"
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    if getattr(args, "opening_variant", None):
        scenario["openingVariantId"] = args.opening_variant
    folder = out_dir("lesson", args.name)
    tutor_model = TutorModel()
    if getattr(args, "tutor_model", None):
        from eval.tutor_lab.common import ClaudeTutorModel

        tutor_model = ClaudeTutorModel(args.tutor_model, effort=args.effort)
    result = await run_lesson(
        blueprint, scenario, learner_name=args.learner_name,
        tutor_model=RecordingModel(tutor_model, folder / "model-calls.jsonl", role="tutor"),
        learner_model=RecordingModel(TutorModel(), folder / "model-calls.jsonl", role="learner"),
        source=source,
    )
    # The turns are the costly part: keep them before scoring can fail on them.
    write_json(folder / "result.json", result)
    scored = score(result, blueprint, source_text)
    if source_text and getattr(args, "fidelity", True):
        scored["fidelity"] = await fidelity(
            result, paragraphs,
            RecordingModel(TutorModel(), folder / "model-calls.jsonl", role="fidelity"),
        )
        scored["openingQuality"] = await opening_quality(
            result, paragraphs,
            RecordingModel(TutorModel(), folder / "model-calls.jsonl", role="opening-quality"),
        )
        opening = scored["openingQuality"]
        print(f"opening  {opening['judged']} variants judged; "
              f"failed {opening['failedVariants']}; invalid {opening['invalidJudgments']}")
        f = scored["fidelity"]
        print(
            f"fidelity {f['judged']} turns judged, grounded {f['groundedShare']}, "
            f"invented exam facts {f['inventedExamFacts']} in "
            f"{f['turnsWithInventedExamFacts']} turns, unsupported statements "
            f"{f['unsupportedStatements']} in {f['turnsWithUnsupported']} turns, invalid "
            f"judgments {f['invalidJudgments']}, made examples {f['madeExamples']}"
        )
        for judged in f["turns"]:
            for claim in judged["examFacts"]:
                print(f"  invented  turn {judged['turn']} ({judged['target']}): {claim}")
            for claim in judged["unsupported"]:
                print(f"  unsupported  turn {judged['turn']} ({judged['target']}): {claim}")
    else:
        scored["fidelity"] = {
            "status": "skipped",
            "reason": "disabled" if not getattr(args, "fidelity", True) else "no_source",
        }
        scored["openingQuality"] = dict(scored["fidelity"])
    # The redesign's measures (REDESIGN 6.1): counted always, judged with the fidelity
    # judge, the live guard replayed where the tree holds it. Reported with their gates;
    # the round's pass bar (``ab.py``) is where they decide.
    from eval.tutor_lab import naturalness

    judging = bool(source_text) and getattr(args, "fidelity", True)
    natural = await naturalness.measure(
        naturalness.from_lesson(
            result, json.loads(Path(args.blueprint).read_text(encoding="utf-8")),
            scenario=scenario,
        ),
        RecordingModel(TutorModel(), folder / "model-calls.jsonl", role="naturalness")
        if judging else None,
        document=paragraphs, guard=naturalness.live_guard(),
    )
    gates = naturalness.lesson_gates(natural, Path(args.scenario).name)
    scored["naturalness"] = natural
    scored["naturalnessGates"] = [asdict(gate) for gate in gates]
    naturalness.print_report(natural, gates)
    scored["academicGatesFailed"] = academic_failures(scored)
    scored["academicReported"] = academic_reported(scored)
    write_json(folder / "score.json", scored)
    (folder / "transcript.md").write_text(
        transcript(result, blueprint), encoding="utf-8"
    )
    print_report(result, scored, folder)
    failed = (
        scored["conversation"]["gatesFailed"] or scored["probes"]["failed"]
        or scored["academicGatesFailed"] or scored["tasks"]["gatesFailed"]
    )
    return 1 if failed else 0


def _verdict(failed: list[str], passed: str = "PASS") -> str:
    return passed if not failed else "FAIL " + ", ".join(failed)


def print_report(result: dict[str, Any], s: dict[str, Any], folder: Path) -> None:
    """The run on one screen; ``score.json`` and ``transcript.md`` hold the detail."""
    lesson, board, questions = s["lesson"], s["board"], s["questions"]
    print(
        f"lesson   {lesson['targets']} targets reached, {len(lesson['closed'])} closed, "
        f"{lesson['turns']} turns, "
        f"~{lesson['estimatedMinutes']} min, finished={lesson['finished']}"
        + (" (waiting: the learner did not answer; the tutor stopped)"
           if lesson["waiting"] else "")
    )
    print(f"targets  {lesson['statuses']}")
    if lesson["flags"]:
        print(f"flags    {lesson['flags']}")
    if lesson.get("chunks") or lesson.get("checksAsked"):
        print(
            f"checks   {lesson['checksAsked']} asked; chunks {lesson['chunks']}; credits "
            f"{lesson['credits']}; evidence reader {lesson['evidenceReads']} readings, "
            f"{lesson['evidenceCredits']} credits"
        )
    for kind, v in s["length"].items():
        print(
            f"words    {kind:<6} n={v['n']} median={v['wordsMedian']} "
            f"max={v['wordsMax']} over={v['overBudget']}"
        )
    repetition = s["repetition"]
    print(
        f"repeat   {repetition['repeatedSentences']}/{repetition['claimSentences']} "
        f"({repetition['share']:.0%})"
    )
    r = s["reaction"]
    print(
        f"react    {r['turns']} turns answered, opener median {r['wordsMedian']} words, "
        f"long {len(r['long'])}: " + "; ".join(f"t{x['turn']} {x['words']}w" for x in r["long"][:6])
    )
    print(
        f"board    {board['items']} items, restated facts {len(board['restatedFacts'])}, "
        f"tutor revealed {board['tutorRevealedShare']}, rejected tokens {board['rejectedTokens']} "
        f"({board['boardRepeats']} repeats), "
        f"note said {board['noteSaidRate']}, as written {board['noteAsWrittenRate']}"
    )
    print(
        f"checks   graded {questions['checksGraded']}, acknowledged "
        f"{questions['checksAcknowledged']}, verdicts {questions['grades']}, praise w/o correct "
        f"{questions['praiseWithoutCorrect']}, praise words in acknowledgements (reported) "
        f"{questions.get('praiseWordsInAcknowledgements')}"
    )
    c = s["conversation"]
    print(
        f"talk     learner turns {c['learnerTurns']} ({c['learnerTurnsPerMinute']}/min); "
        f"tutor words before the floor median {c['tutorWordsBetweenFloorsMedian']} "
        f"max {c['tutorWordsBetweenFloorsMax']}; longest tutor run {c['longestTutorRunTurns']} "
        f"turns; tutor talk share {c['tutorTalkShare']}; handed over without repair "
        f"{c['handedOverWithoutRepair']}"
    )
    print(f"adapt    clarified after a miss {c['clarifiedAfterMiss']}")
    print(f"notes    explained without a note {c['explainedWithoutNote']}")
    print(f"gates    {_verdict(c['gatesFailed'])}; silent turns {c['silentTurns']}")
    k = s["tasks"]
    if k["tasks"]:
        print(
            f"tasks    {len(k['run'])}/{k['tasks']} run; described stimulus "
            f"{k['tutorDescribedStimulus']}, prepare not silent {k['prepareNotSilent']}, "
            f"monologue cut {k['monologueCut']}, key shown early {k['keyShownEarly']}, "
            f"model spoken early {k['modelSpokenEarly']}; {_verdict(k['gatesFailed'])}"
        )
        for task_id, run in k["run"].items():
            print(
                f"  task   {task_id} {run['kind']}/{run['role']}: "
                f"{' > '.join(run['phases'])}; verdicts {run['verdicts']}"
            )
        for entry in k["evidence"]["gradeDisagreements"]:
            print(
                f"  verdict turn {entry['turn']}: the model said {entry['model']!r}, the "
                f"scenario expected {entry['expected']!r} (reported, not failed)"
            )
    reported = c.get("gatesReported") or []
    print(
        "report   "
        + ("nothing to report" if not reported
           else "measures past their bar (reported, compared between runs): "
           + ", ".join(reported))
    )
    print(
        f"academic {_verdict(s['academicGatesFailed'])}"
        + (f"; reported {', '.join(s['academicReported'])}" if s.get("academicReported") else "")
    )
    p = s["probes"]
    for reply in p["replies"]:
        print(
            f"probe    {reply['probe']:<13} {_verdict(reply['failed'], 'ok')}; "
            f"hindi share {reply['hindiShare']}"
            + (f"; says so {reply['saysSo']}" if "saysSo" in reply else "")
        )
    if p["replies"] or p["unfired"]:
        print(
            f"probes   {_verdict(p['failed'])}; hindi turns held {p['hindiTurnsHeld']}; "
            f"devanagari letters {p['devanagariLetters']}"
        )
    if result["unusedScript"]:
        print(f"script   {len(result['unusedScript'])} scripted lines were never reached")
    style, latency = s["style"], s["latency"]
    print(
        f"style    copy median {style['copiedFromSourceMedian']} max "
        f"{style['copiedFromSourceMax']}; slang {style['slang']}; idioms "
        f"{style['idiomsNotInSource']}; encouragement {style['encouragement']}"
    )
    print(
        f"latency  ttft p50 {latency['ttftP50']} p90 {latency['ttftP90']}; first sentence p50 "
        f"{latency['firstSentenceP50']} p90 {latency['firstSentenceP90']}; prompt tokens "
        f"{latency['promptTokensMedian']} cached {latency['cachedShareMedian']}"
    )
    turns = result["turns"]
    print(
        f"tokens   tutor {result['model']}: prompt {sum(t['promptTokens'] for t in turns)} "
        f"(cached {sum(t['cachedTokens'] for t in turns)}, written "
        f"{sum(t['cacheWrittenTokens'] for t in turns)}), completion "
        f"{sum(t['completionTokens'] for t in turns)} over {len(turns)} turns"
    )
    print(f"report   {folder}")


def main(args: Any) -> int:
    return asyncio.run(run(args))
