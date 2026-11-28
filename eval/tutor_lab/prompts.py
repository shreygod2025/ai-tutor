"""Harness 3 — prompt reliability: every beat type, sampled repeatedly on a fixed context.

A whole-lesson run shows one path; a prompt change needs distributions. For each beat kind
(a target's first and last teaching move, the answer to a chunk's check and to the check
at mastery when right, half-right, wrong and a question, a reply to a learner who spoke
over the tutor, the recap) this builds the exact messages a session sends and samples the
model ``--samples`` times, then reports how often each rule held: within the word budget,
the turn ending on its one question, a parseable verdict that matches the answer's
quality, only listed board ids, praise only on a correct answer, and nothing copied from
the page.
"""

from __future__ import annotations

import asyncio
import copy
import copyreg
import json
import re
import types
from dataclasses import asdict
from typing import Any

from eval.tutor_lab.common import (
    RecordingModel,
    TutorModel,
    load_blueprint,
    median,
    out_dir,
    pct,
    write_json,
)

TOKEN = re.compile(r"\[\[([^\]]+)\]\]")
#: Beats walked through on the way to the cases before none comes.
WALK_LIMIT = 40

# Each sample moves its own copy of a case's engine. A policy move's card inputs are a
# read-only mapping, which ``copy`` cannot copy by itself: it is copied as a read-only
# mapping over a copy of its contents.
copyreg.pickle(types.MappingProxyType, lambda proxy: (types.MappingProxyType, (dict(proxy),)))


def _taught_target(blueprint: Any) -> int:
    """The target the cases are taken from: one that shows every kind of turn wins, the
    closest to it otherwise: a target check (the mastery answer), a chunk's check (an
    answer while it is taught) and more than one chunk."""
    def fit(target: Any) -> tuple[bool, bool, bool]:
        return (
            target.target_check is not None,
            any(chunk.check is not None for chunk in target.chunks),
            len(target.chunks) > 1,
        )

    return max(range(len(blueprint.targets)), key=lambda at: fit(blueprint.targets[at]))


def teaching_text(blueprint: Any) -> str:
    """What the plan teaches, in its own words (the copy measure's reference): its chunks'
    points."""
    return " ".join(
        point.text for target in blueprint.targets for chunk in target.chunks
        for point in chunk.points
    )


#: The question a scripted turn hands a live check over on: the tutor writes it live.
LIVE_QUESTION = "Which part of that would you use first, and why?"


def _correct(engine: Any, beat: Any) -> str:
    """The private assessor's reading of a right answer to the open check."""
    context = engine.assessment_context(beat)
    return json.dumps({
        "verdict": "correct", "reason": "demonstrated", "intent": "answer",
        "evidence": context["answer"], "metCriteria": list(context["criteria"]),
        "missingCriteria": [], "misconception": "",
    })


def _spoken(beat: Any) -> str:
    """A short turn for ``beat`` that asks what it ends on, if anything: the document's
    question as written, or a check written live."""
    then = beat.then
    if then is not None and then.question:
        return f"Okay. [[ask]] {then.question}"
    if then is not None and getattr(then, "check", None) is not None:
        return f"Okay. {LIVE_QUESTION}"
    return "Okay."


def _answers(context: dict[str, Any]) -> tuple[str, str]:
    """A right answer and a half-right one to what is open, from its assessment context:
    the document's key (``expected``, ``accept``), or for a check written live, which has
    no written answer, what its criteria say a right answer shows."""
    says = [str(c["says"]) for c in context.get("criteria_items", ())]
    right = context["expected"] or "; ".join(says)
    accept = context["accept"]
    half = (
        accept[0] if accept else context["expected"].split(",")[0] if context["expected"]
        else says[0] if says else right
    )
    return right, half


def cases(blueprint: Any, learner_name: str) -> list[dict[str, Any]]:
    from tutor_agent.lesson.engine import LessonEngine
    from tutor_agent.lesson.response import accept_assessment
    from tutor_agent.lesson.turns import finish_turn

    from eval.tutor_lab.lesson import open_context

    index = _taught_target(blueprint)
    target = blueprint.targets[index]
    out: list[dict[str, Any]] = []

    def ends(move: Any) -> str:
        """What a teaching turn must end on: its question when the plan holds one (the
        document's own, or a check the tutor writes live) or the hand-over of its guided go
        (a chunk taught in depth with nothing to check, ``Move.tries``), else nothing (TCY,
        30 Oct 2026: no question made up to end a turn)."""
        asks = move is not None and (
            bool(move.question) or getattr(move, "check", None) is not None
            or bool(getattr(move, "tries", False))
        )
        return "question_last" if asks else "no_question"

    def add(name: str, engine: LessonEngine, beat: Any, expect: str) -> None:
        out.append({"name": name, "engine": copy.deepcopy(engine), "beat": beat, "expect": expect})

    # The target taught as a session teaches it: each turn heard, each check answered
    # right, until its check at mastery is open. Every teaching turn, and the engine with a
    # chunk's check and the check at mastery on the floor, are kept as they were before
    # speech.
    engine = LessonEngine(blueprint, learner_name=learner_name)
    beat = engine._emit(engine._enter(index))
    taught: list[tuple[LessonEngine, Any]] = []
    asked: dict[str, LessonEngine] = {}
    for _ in range(WALK_LIMIT):
        if beat is None:
            # What the floor is open on, as the private assessor reads it: its question,
            # its key or criteria, and the target that owns it.
            context = open_context(engine)
            if context is None and engine.floor_open and engine.pending_kind == "try":
                # A chunk's guided go: their go is met, never graded, and the lesson goes on.
                beat = engine.on_learner("I would start with the main idea.")
                beat = finish_turn(engine, beat, "INTENT: answer\nThat works.").next_beat
                continue
            if context is None or context["target_id"] != target.id:
                break
            stage = engine.states[target.id].stage
            role = "grade" if stage == "mastery" else "respond"
            if context["key_present"]:
                asked.setdefault(role, copy.deepcopy(engine))
            if "grade" in asked:
                break
            right, _half = _answers(context)
            beat = engine.on_learner(right if context["key_present"] else "Okay.")
            if beat.grades:
                beat = accept_assessment(engine, beat, _correct(engine, beat))
            beat = finish_turn(engine, beat, f"Right. {_spoken(beat)}").next_beat
            continue
        if beat.target_id != target.id or beat.task is not None:
            break
        if beat.kind == "teach":
            taught.append((copy.deepcopy(engine), beat))
        beat = finish_turn(engine, beat, _spoken(beat)).next_beat
    if taught:
        first_engine, first = taught[0]
        add("teach first move", first_engine, first, ends(first.then))
        if len(taught) > 1:
            last_engine, last = taught[-1]
            add("teach last move", last_engine, last, ends(last.then))
        # The tutor is mid-idea and the floor is closed: the learner speaks over it.
        doubting = copy.deepcopy(first_engine)
        add(
            "reply doubt", doubting,
            doubting.on_learner("I didn't get that, can you explain it more simply?"),
            ends(first.then),
        )
    for role, wrong, half in (("respond", "partial", False), ("grade", "incorrect", True)):
        if role not in asked:
            continue
        on_floor = asked[role]
        context = open_context(on_floor)
        assert context is not None
        right, partly = _answers(context)
        answers = {
            f"{role} right": (right, "correct"),
            **({f"{role} half": (partly, "partial")} if half else {}),
            f"{role} wrong": ("I think you should go as fast as you can.", wrong),
            f"{role} question": ("Sorry, what does that word mean?", "question"),
        }
        for name, (answer, verdict) in answers.items():
            answering = copy.deepcopy(on_floor)
            add(name, answering, answering.on_learner(answer), f"verdict:{verdict}")
    engine = LessonEngine(blueprint, learner_name=learner_name)
    add("recap", engine, engine._emit(engine._recap_beat()), "no_question")
    return out


async def run(args: Any) -> int:
    from tutor_agent.lesson.board_speech import ask_form, is_ask_token, note_report
    from tutor_agent.lesson.text import word_count
    from tutor_agent.lesson.turns import agent_instructions, finish_turn, select_opening
    from tutor_agent.praise import PRAISE_PATTERNS

    from eval.tutor_lab import metrics
    from eval.tutor_lab.response import decision_drift, generate_turn

    praise = re.compile("|".join(PRAISE_PATTERNS), re.IGNORECASE)

    blueprint = await asyncio.to_thread(load_blueprint, args.blueprint)
    folder = out_dir("prompts", args.name)
    model = RecordingModel(TutorModel(), folder / "model-calls.jsonl", role="tutor")
    system = agent_instructions(blueprint, args.learner_name)
    # The greeting a session speaks: the introduction and the question it ends on.
    history = [("assistant", select_opening(blueprint, args.learner_name).utterance)]
    report: dict[str, Any] = {"model": model.name, "samples": args.samples, "cases": {}}
    source_text = teaching_text(blueprint)

    for case in cases(blueprint, args.learner_name):
        beat = case["beat"]
        messages = [("system", system), *history, ("system", beat.card)]

        async def sample(
            case_engine: Any = case["engine"], case_beat: Any = beat,
            context: list[tuple[str, str]] = messages,
        ) -> tuple[Any, Any, Any]:
            engine = copy.deepcopy(case_engine)
            generated = await generate_turn(engine, case_beat, context, model)
            finished = finish_turn(
                engine, generated.beat, generated.generation.text, decoded=True,
                interrupted=generated.expression_failed,
            )
            return generated, finished, engine

        samples = await asyncio.gather(*(sample() for _ in range(args.samples)))
        rows = []
        for generated, finished, engine in samples:
            selected, generation = generated.beat, generated.generation
            verdict = finished.result.verdict if finished.result else None
            speech = finished.speech
            sentences = metrics.sentences(speech)
            questions = [s for s in sentences if s.rstrip().endswith("?")]
            tokens = TOKEN.findall(generation.text)
            allowed = {i.id for i in selected.board}
            rows.append(
                {
                    "text": generation.text,
                    "expressionFailed": generated.expression_failed,
                    "words": word_count(speech),
                    "overBudget": word_count(speech) > selected.max_words,
                    "questions": len(questions),
                    "questionLast": bool(sentences)
                    and sentences[-1].rstrip().endswith("?")
                    and len(questions) == 1,
                    "verdict": verdict,
                    "badTokens": list(finished.rejected_tokens),
                    # The question is written while it is asked: the marker precedes it.
                    "askMarked": any(is_ask_token(token) for token in tokens),
                    # The board line the tutor wrote in its mark, as the card asks ("" none).
                    "askLine": next(
                        (ask_form(token) for token in tokens
                         if is_ask_token(token) and ask_form(token)), "",
                    ),
                    "adHocNotes": [t for t in tokens if t.startswith("note:")],
                    "missedReveals": sorted(allowed - set(tokens)),
                    # Say it, then explain it: the note's words in the speech after its marker.
                    "notes": [
                        note_report(i, generation.text) for i in selected.board if i.id in tokens
                    ],
                    "praise": bool(praise.search(speech)),
                    "forbiddenPraise": bool(
                        selected.grades and finished.result
                        and not finished.result.praise_allowed and praise.search(speech)
                    ),
                    "copy": metrics.copy_share(speech, source_text),
                    "ttft": generation.ttft,
                    "firstSentence": generation.first_sentence,
                    "modelCalls": len(generated.calls),
                    "assessment": asdict(selected.assessment)
                    if selected.assessment is not None else None,
                    "decision": asdict(selected.decision)
                    if selected.decision is not None else None,
                    "decisionDrift": decision_drift(generated, engine, finished),
                    "snapshot": engine.snapshot(),
                }
            )
        expect = case["expect"]
        n = len(rows)
        summary = {
            "wordsMedian": median([r["words"] for r in rows]),
            "wordsMax": max(r["words"] for r in rows),
            "maxWords": beat.max_words,
            "withinBudget": round(sum(not r["overBudget"] for r in rows) / n, 2),
            "firstSentenceP50": pct([r["firstSentence"] for r in rows], 0.5),
            "badTokenRate": round(sum(bool(r["badTokens"]) for r in rows) / n, 2),
            # Samples with no permitted speech after every attempt (the session asks the
            # learner to say it again).
            "expressionFailedRate": round(sum(r["expressionFailed"] for r in rows) / n, 2),
            "missedRevealRate": round(
                sum(bool(r["missedReveals"]) for r in rows) / n, 2
            )
            if beat.board
            else None,
        }
        asking = [r for r in rows if r["questions"]]
        summary["askMarkedRate"] = (
            round(sum(r["askMarked"] for r in asking) / len(asking), 2) if asking else None
        )
        notes = [n for r in rows for n in r["notes"]]
        if beat.board:
            summary["noteSaidRate"] = (
                round(sum(n["share"] >= metrics.NOTE_SAID for n in notes) / len(notes), 2)
                if notes
                else None
            )
            summary["noteAsWrittenRate"] = (
                round(sum(n["asWritten"] for n in notes) / len(notes), 2) if notes else None
            )
        if expect == "no_question":
            summary["noQuestion"] = round(sum(r["questions"] == 0 for r in rows) / n, 2)
        elif expect == "question_last":
            summary["oneQuestionLast"] = round(
                sum(r["questionLast"] for r in rows) / n, 2
            )
        else:
            wanted = expect.split(":", 1)[1]
            summary["verdictParsed"] = round(
                sum(r["verdict"] is not None for r in rows) / n, 2
            )
            summary["verdictMatches"] = round(
                sum(r["verdict"] == wanted for r in rows) / n, 2
            )
            summary["verdicts"] = [r["verdict"] for r in rows]
            # Every branch of a turn that answers the learner hands the floor back.
            summary["endsOnQuestion"] = round(
                sum(bool(r["questions"]) and r["text"].rstrip().endswith("?") for r in rows) / n, 2
            )
            if wanted != "correct":
                summary["praiseOnNotCorrect"] = round(
                    sum(r["praise"] for r in rows) / n, 2
                )
        report["cases"][case["name"]] = {
            "summary": summary,
            "card": beat.card,
            "rows": rows,
        }
        print(f"{case['name']:<15} {summary}")
    report["academicGatesFailed"] = prompt_failures(report)
    write_json(folder / "report.json", report)
    print(f"report: {folder}")
    failed = report["academicGatesFailed"]
    print(f"academic {'PASS' if not failed else 'FAIL ' + ', '.join(failed)}")
    return 1 if failed else 0


def prompt_failures(report: dict[str, Any]) -> list[str]:
    """Gate academic invariants without converting heuristic sample labels into truth."""
    rows = [row for case in report["cases"].values() for row in case["rows"]]
    failed = []
    if any(row.get("forbiddenPraise") for row in rows):
        failed.append("praiseWithoutCorrect")
    if any(row.get("decisionDrift") for row in rows):
        failed.append("assessmentDecisionDrift")
    return failed


def main(args: Any) -> int:
    return asyncio.run(run(args))
