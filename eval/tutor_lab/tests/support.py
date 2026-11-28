"""Shared offline pieces for the lab tests: a one-target lesson and a scripted model."""

from __future__ import annotations

import json
from typing import Any

from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.limits import LESSON

from eval.tutor_lab.common import Generation

CRITERION = "Uses went to express past time"
QUESTION = "Change 'He goes today' to describe yesterday."


def plan_of(targets: list[dict[str, Any]], **top: Any) -> BlueprintV3:
    """A Blueprint v3 plan over ``targets``, one section each taught in depth, and one
    stated briefly for each target's chunks that nothing checks: those are said in passing,
    which a chunk's sections decide (``Chunk.said_in_passing``)."""
    for n, target in enumerate(targets, start=1):
        for chunk in target["chunks"]:
            if chunk.get("check") is None and not chunk.get("checkedBy"):
                for point in chunk["points"]:
                    point["cites"] = [f"P{100 + n}"]
    return BlueprintV3.model_validate({
        "schemaVersion": LESSON["blueprintSchemaVersion"],
        "compilerVersion": LESSON["compilerVersion"],
        "pedagogyVersion": LESSON["pedagogy"]["policyVersion"],
        "sourceDigest": "offline-form-lesson", "title": "Past time", "goal": "Express past time",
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


def chunk(cid: str, text: str, *, block: str = "P1", **fields: Any) -> dict[str, Any]:
    """A chunk of one point (``<cid>p1``) on ``block``, its material that block's words;
    ``board`` puts notes on its point, any other field (examples, a check) is the chunk's."""
    point: dict[str, Any] = {"id": f"{cid}p1", "text": text, "cites": [block]}
    if "board" in fields:
        point["board"] = fields.pop("board")
    return {"id": cid, "points": [point], "material": {"blockIds": [block], "text": text},
            **fields}


def keyed(qid: str, prompt: str, expected: str, *, criteria: list[str] | None = None,
          accept: list[str] | None = None, stage: str = "mastery", block: str = "P1",
          **fields: Any) -> dict[str, Any]:
    """The document's own question with the document's own key, asked word for word."""
    return {
        "id": qid, "blockId": block, "prompt": prompt, "stage": stage,
        "key": {"expected": expected, "accept": list(accept or []),
                "criteria": list(criteria or []), "cites": [block]},
        **fields,
    }


def past_target(tid: str = "s1", title: str = "Past time", **fields: Any) -> dict[str, Any]:
    """A target on a form: one chunk, which asks nothing, then the document's own question
    at mastery (``<tid>q1``), keyed, judged on the form."""
    return {
        "id": tid, "kind": "perform", "capability": "Use went to describe yesterday",
        "evidence": "Says the sentence with went", "focus": "form",
        "displayTitle": title, "sourceHeading": title,
        "sources": [{"blockId": "P1", "role": "teach"}],
        "chunks": [chunk(f"{tid}c1", "Go changes to went in the past.",
                         altAngle="Today I go; yesterday I went.")],
        "documentQuestions": [keyed(f"{tid}q1", QUESTION, "He went yesterday.",
                                    accept=["went"], criteria=[CRITERION])],
        **fields,
    }


def blueprint(**top: Any) -> BlueprintV3:
    """One target with one chunk and the document's keyed question at mastery, on a target
    form: the first turn teaches the chunk and asks the question."""
    return plan_of([past_target()], **top)


def attempts(engine: Any) -> int:
    """Graded attempts the ledger counts: an attempt counts once its feedback is heard."""
    return sum(record.attempts for record in engine.learning_evidence.questions.values())


class ScriptedModel:
    """Returns its texts in order and keeps every context it was sent. Each call reports
    the same small timing and usage, so a test can check what a turn adds up."""

    name = "offline-scripted"

    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.messages: list[list[tuple[str, str]]] = []

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        self.messages.append(messages)
        return Generation(
            text=self.texts.pop(0), ttft=0.1, first_sentence=0.2,
            seconds=0.3, prompt_tokens=10, cached_tokens=4, completion_tokens=3,
            cache_written_tokens=2,
        )


def assessment(verdict: str, reason: str = "") -> str:
    """The private assessor's reading of an answer to the past-tense question. ``reason``
    overrides the reason (``off_topic``: an answer that missed the point, put once again
    in fresh words, the one response that keeps a check open)."""
    return json.dumps({
        "verdict": verdict,
        "reason": reason or ("demonstrated" if verdict == "correct" else "missing"),
        "metCriteria": [CRITERION] if verdict == "correct" else [],
        "missingCriteria": [] if verdict == "correct" else [CRITERION],
        "misconception": "", "intent": "answer",
        "evidence": "He went yesterday." if verdict == "correct" else "He go yesterday.",
    })


#: The private reading of the opening answer (``place_reading_card``) that finds nothing
#: claimed or shown: the first call of a lesson's place turn, before it is spoken.
READING = json.dumps({"claims": [], "credits": []})
