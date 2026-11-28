"""Ending the lesson in the lab, offline: the assessor and the renderer are scripted, no
provider is called. TCY's early-example lines (``scenarios/c10-early-example.json``) never
end the lesson; a stop inside a task and a stop spoken over the wrap-up (the lines the
``steering`` scenario adds) end it with nothing asked after (``ends``)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from tutor_agent.lesson.blueprint import BlueprintV3

from eval.tutor_lab.lesson import SCENARIOS, academic_failures, probes, run_lesson, score
from eval.tutor_lab.tests.support import (
    QUESTION,
    READING,
    ScriptedModel,
    assessment,
    blueprint,
    chunk,
    keyed,
    past_target,
    plan_of,
)

#: The question the tutor writes live for the chunk's check: where to pause.
ENGAGE = "Where would you pause in this sentence?"


def _chunking() -> BlueprintV3:
    """A Repeat Sentence lesson in two targets; the first teaches chunks in one chunk, whose
    check (where to pause) the tutor writes live, before the document's question at
    mastery."""
    targets: list[dict[str, Any]] = []
    for number, title in ((1, "Chunking"), (2, "Your turn")):
        block = f"P{number}"
        targets.append({
            "id": f"s{number}", "kind": "perform", "capability": "Repeat a sentence in chunks",
            "evidence": "Repeats a sentence chunk by chunk", "displayTitle": title,
            "sources": [{"blockId": block, "role": "teach"}],
            "chunks": [chunk(
                f"s{number}c1", "A chunk is a group of words said together.", block=block,
                check={
                    "id": f"s{number}c1k", "intent": "They say where a sentence breaks into "
                    "chunks.", "kind": "predict",
                    "criteria": [{"id": f"s{number}c1k.1",
                                  "says": "puts the pause after the subject", "cites": [block]}],
                },
            )],
            "documentQuestions": [keyed(
                f"s{number}q1", "Why do chunks help you repeat a sentence?",
                "They make the sentence easier to remember.", accept=["remember"], block=block,
            )],
        })
    return plan_of(targets, title="Repeat Sentence", goal="Repeat a sentence")


def _reading(intent: str) -> str:
    """The private assessor's reading of a request: no answer, ``intent``."""
    return json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": intent, "evidence": "",
        "good": "", "fix": "",
    })


def test_tcy_early_example_lines_never_end_the_lesson() -> None:
    scenario = json.loads((SCENARIOS / "c10-early-example.json").read_text(encoding="utf-8"))
    tutor = ScriptedModel(
        READING,
        "INTENT: question\n<speech>Chunking is grouping "
        f"words you say together.</speech><speech>[[ask]] {ENGAGE}</speech>",
        _reading("example"),
        "<speech>Here it is: The students, went to the library, after class.</speech>"
        f"<speech>[[ask]] {ENGAGE}</speech>",
        _reading("example"),
        "<speech>Another: My brother, plays football, every Sunday.</speech>"
        f"<speech>[[ask]] {ENGAGE}</speech>",
    )
    result = asyncio.run(run_lesson(
        _chunking(), scenario, learner_name="", tutor_model=tutor,
        learner_model=ScriptedModel(),
    ))
    assert result["stoppedAfterScript"] and not result["finished"]
    assert not [t for t in result["turns"] if t["beat"] in ("recap", "end_offer")]
    found = probes(result, "")
    assert found["failed"] == [], found
    assert {reply["probe"] for reply in found["replies"]} >= {"stays", "intent:example|question"}
    scored = score(result, _chunking(), "")
    scored["fidelity"] = {"status": "skipped"}
    assert "lessonUnfinished" not in academic_failures(scored)


def test_a_stop_spoken_over_the_wrap_up_is_the_goodbye_with_nothing_asked() -> None:
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You showed the past form today.</speech>"
        "<speech>Practise three sentences about yesterday tonight.</speech>",
        "INTENT: stop\nTONE: warm\n<speech>Of course, take care.</speech>",
    )
    scenario = {"maxTurns": 10, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "He went yesterday."},
        {"when": "recap", "say": "No, that's enough for today, let's stop.", "probe": "ends"},
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor,
        learner_model=ScriptedModel(),
    ))
    recap = next(t for t in result["turns"] if t["beat"] == "recap")
    assert recap["interrupted"] and recap["speech"] == "You showed the past form today."
    assert [t["beat"] for t in result["turns"]].count("recap") == 1
    assert result["turns"][-1]["moved"] == "goodbye" and result["finished"]
    assert probes(result, "")["failed"] == []


def _with_task() -> BlueprintV3:
    """The one-target lesson, then a practice target that teaches one chunk, which asks
    nothing, and runs its task at its practice."""
    practice = past_target(
        "s2", "Practice", documentQuestions=[],
        chunks=[chunk("s2c1", "One sentence describes yesterday.", block="P2")],
    )
    practice["tasks"] = [{
        "id": "t1", "kind": "select_one", "heading": "Practice",
        "instruction": "Choose the sentence that describes yesterday.",
        "responseMode": "selection",
        "stimulus": {"kind": "options", "options": ["A. He goes", "B. He went"]},
        "key": "B",
    }]
    return plan_of([past_target(), practice])


def test_a_stop_inside_a_task_then_over_the_wrap_up_ends_with_nothing_asked() -> None:
    lesson = _with_task()
    instruction = lesson.tasks()[0].instruction
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        f"<speech>Now the practice. [[ask]] {instruction}</speech>",
        _reading("stop"),
        "<speech>Of course, we can stop here.</speech>",
        "<speech>You showed the past form today.</speech>"
        "<speech>Practise three sentences about yesterday tonight.</speech>",
        "INTENT: stop\nTONE: warm\n<speech>Take care.</speech>",
    )
    scenario = json.loads((SCENARIOS / "steering.json").read_text(encoding="utf-8"))
    stops = [line for line in scenario["script"] if line["when"] in ("perform", "recap")]
    assert [line["probe"] for line in stops] == ["ends", "ends"]
    scenario = {"maxTurns": 12, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "He went yesterday."},
        *stops,
    ]}
    result = asyncio.run(run_lesson(
        lesson, scenario, learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    beats = [t["beat"] for t in result["turns"]]
    assert beats.count("recap") == 1 and result["finished"]
    agreed = next(t for t in result["turns"] if t["beat"] == "task_grade")
    assert agreed["moved"] == "recap" and not result["snapshot"]["taskAttempted"]
    assert result["turns"][-1]["moved"] == "goodbye"
    found = probes(result, "")
    assert found["failed"] == [] and [r["probe"] for r in found["replies"]] == ["ends", "ends"]
