"""Prepared opening pairs selected once, with controls and private content protected.

The compiler owns tone, relevance and accessibility. Code selects a prepared pair; a
plan with none opens with its authored question or the public-action fallback.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from tutor_agent.lesson.blueprint import BlueprintV3, OpeningVariant, Task
from tutor_agent.lesson.text import content_terms

_GENERIC = content_terms(
    "lesson topic task practice learn learning know already before tried experience "
    "familiar comfortable English PTE IELTS today name"
)


def safe_opening_text(blueprint: BlueprintV3, question: str) -> bool:
    """Only control syntax and private-content safety; pedagogy belongs to the author."""
    if not question.strip():
        return False
    plain = question.replace("{name}", "")
    if any(mark in plain for mark in ("[[", "]]", "<", ">", "{", "}")):
        return False
    public_terms = content_terms(blueprint.public_text())
    question_terms = content_terms(question) - _GENERIC
    # An authored opener is still learner-facing text. A topical title does not
    # authorize it to name a task's hidden scene, expected answer or model detail.
    protected = [
        text
        for task in blueprint.tasks()
        for text in [
            task.key, task.model_response, task.stimulus.hidden_text,
            *(item.key for item in task.items),
            *(answer for item in task.items for answer in item.accepted),
        ]
        # A public option label (or an article such as "a") is not a private phrase.
        # Whether speech identifies that label as correct is a semantic evaluation.
        if text.strip() and re.fullmatch(r"[A-Za-z]", text.strip()) is None
    ]
    private_terms = content_terms(" ".join(protected)) - public_terms - _GENERIC
    if question_terms & private_terms:
        return False
    return not any(
        re.search(r"(?<!\w)" + re.escape(text.strip()) + r"(?!\w)", question, re.I)
        for text in protected
    )


@dataclass(frozen=True)
class SelectedOpening:
    """The exact pair saved before its first playback, including the learner's name."""

    variant_id: str
    approach: str
    introduction: str
    question: str
    paragraph_ids: tuple[str, ...] = ()

    @property
    def utterance(self) -> str:
        return f"{self.introduction} {self.question}".strip()

    def snapshot(self) -> dict[str, Any]:
        return {
            "variantId": self.variant_id, "approach": self.approach,
            "introduction": self.introduction, "question": self.question,
            "paragraphIds": list(self.paragraph_ids),
        }

    @classmethod
    def restore(cls, saved: dict[str, Any]) -> SelectedOpening:
        return cls(
            variant_id=str(saved["variantId"]), approach=str(saved["approach"]),
            introduction=str(saved["introduction"]), question=str(saved["question"]),
            paragraph_ids=tuple(str(pid) for pid in saved.get("paragraphIds", [])),
        )


def _variant_problems(
    blueprint: BlueprintV3, variant: OpeningVariant, *,
    private_ids: set[str], source_ids: set[str] | None,
) -> list[str]:
    problems: list[str] = []
    if not all(safe_opening_text(blueprint, text) for text in (
        variant.introduction, variant.question,
    )):
        problems.append(
            f"opening {variant.id}: contains control syntax or private task content"
        )
    if any(
        pid in private_ids or (source_ids is not None and pid not in source_ids)
        for pid in variant.paragraph_ids
    ):
        problems.append(f"opening {variant.id}: references unavailable public paragraphs")
    if variant.approach == "misconception" and not variant.paragraph_ids:
        problems.append(f"opening {variant.id}: misconception needs its document paragraphs")
    return problems


def _task_paragraph_ids(blueprint: BlueprintV3) -> set[str]:
    return {pid for task in blueprint.tasks() for pid in task.paragraph_ids}


def opening_variant_problems(
    blueprint: BlueprintV3, *, source_ids: set[str] | None = None,
) -> list[str]:
    """Structural and content boundaries for every alternative, including unused ones."""
    problems: list[str] = []
    seen: set[str] = set()
    private_ids = _task_paragraph_ids(blueprint)
    for variant in blueprint.opening_variants:
        if variant.id in seen:
            problems.append(f"opening {variant.id}: duplicate variant id")
        seen.add(variant.id)
        problems += _variant_problems(
            blueprint, variant, private_ids=private_ids, source_ids=source_ids,
        )
    return problems


def without_unsafe_openings(
    blueprint: BlueprintV3, *, source_ids: set[str] | None = None,
) -> tuple[BlueprintV3, list[str]]:
    """The bank without the alternatives that cross a boundary, and why each one went.

    The boundaries are only known once the tasks are compiled, after the opening review.
    One greeting that crosses them never costs the learner the lesson (26 Oct 2026: a Read
    Aloud upload failed to prepare over one variant): the others stay, the legacy defaults
    follow the first of them, and with none left the session opens with the plain welcome
    and the task's own question (``turns.select_opening``)."""
    private_ids = _task_paragraph_ids(blueprint)
    kept: list[OpeningVariant] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for variant in blueprint.opening_variants:
        problems = _variant_problems(
            blueprint, variant, private_ids=private_ids, source_ids=source_ids,
        )
        if variant.id in seen:
            problems.insert(0, f"opening {variant.id}: duplicate variant id")
        seen.add(variant.id)
        if problems:
            dropped += problems
        else:
            kept.append(variant)
    if not dropped:
        return blueprint, []
    first = kept[0] if kept else None
    return blueprint.model_copy(update={
        "opening_variants": kept,
        "opening": first.introduction if first else "",
        "opening_question": first.question if first else "",
    }), dropped


def choose_opening_variant(
    blueprint: BlueprintV3, *, session_id: str = "", previous_id: str = "", variant_id: str = "",
) -> OpeningVariant | None:
    """Pick once without a provider call; recovery uses the saved pair, never a new pick."""
    if opening_variant_problems(blueprint):
        raise ValueError("prepared opening variants failed content safety")
    bank = blueprint.opening_variants
    if variant_id:
        selected = next((item for item in bank if item.id == variant_id), None)
        if selected is None:
            raise ValueError("requested opening variant is unavailable")
        return selected
    if not bank:
        return None
    alternatives = [item for item in bank if item.id != previous_id] or bank
    seed = int.from_bytes(hashlib.sha256(session_id.encode("utf-8")).digest(), "big")
    return alternatives[seed % len(alternatives)] if session_id else alternatives[0]


def _first_task(blueprint: BlueprintV3) -> Task | None:
    tasks = blueprint.tasks()
    return next((task for task in tasks if task.role == "practice"), next(iter(tasks), None))


def _task_question(task: Task) -> str:
    if task.kind == "read_aloud":
        return (
            "When you read aloud, what feels trickier: keeping a smooth flow "
            "or saying an unfamiliar word?"
        )
    if task.kind == "reproduce":
        return (
            "When you repeat something you have just heard, what is trickiest: "
            "remembering the words or keeping their order?"
        )
    if task.kind == "speak_about":
        if task.stimulus.kind == "image":
            return (
                "When you describe an image, what usually slows you down: "
                "spotting details or finding the words?"
            )
        if task.stimulus.kind == "situation":
            return (
                "When you respond to a situation, what feels harder: "
                "choosing the right tone or finding the words?"
            )
        if task.stimulus.kind == "recording":
            return (
                "When you explain something you have heard, what feels harder: "
                "remembering the main ideas or connecting them in your own words?"
            )
        return (
            "When you speak about a topic, what feels harder: choosing your ideas "
            "or keeping them connected?"
        )
    if task.kind == "short_answer":
        return (
            "When you answer a short question, what feels harder: understanding "
            "the question or finding the words quickly?"
        )
    if task.kind == "write_text":
        if "summar" in task.instruction.casefold():
            return (
                "When you make a short summary, what feels trickier: choosing "
                "the main idea or putting it in your own words?"
            )
        if "essay" in task.instruction.casefold():
            return (
                "When you write an essay, what feels trickier: building "
                "a clear argument or connecting your ideas?"
            )
        return (
            "When you write, what tends to hold you up first: "
            "choosing ideas or putting them into sentences?"
        )
    if task.kind == "find_in_text":
        return (
            "When you look for details in a text, what feels trickier: spotting "
            "the important words or following the meaning?"
        )
    if task.kind == "fill_blanks":
        return (
            "When you fill a gap in a sentence, what do you usually look at first: "
            "the meaning or the words around the gap?"
        )
    if task.kind in ("select_one", "select_many"):
        return (
            "When you choose between answers, what tends to catch you out: "
            "similar options or deciding what the question needs?"
        )
    if task.kind == "reorder":
        return (
            "When you put sentences in order, what feels trickier: finding "
            "the start or seeing how the ideas connect?"
        )
    raise ValueError(f"task {task.kind!r} has no opening question")


def question_for(blueprint: BlueprintV3) -> str:
    """One ungraded, topical icebreaker for a fresh session, including legacy plans."""
    question = " ".join(blueprint.opening_question.split())
    if safe_opening_text(blueprint, question):
        return question
    title = " ".join(blueprint.title.split()).rstrip(".!?")
    task = _first_task(blueprint)
    if task is not None:
        return _task_question(task)
    return (
        f"With {title}, what would you most like to feel "
        "more comfortable with today?"
    )
