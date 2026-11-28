"""Where in the lesson a request to move goes: the map the position did not have.

The lesson is a list of learning targets and the engine stands on one of them. A learner
does not: they ask for "the practice questions", "the part about scoring", "the worked
example", or a question about something four pages ahead. What they meant is the model's
reading (INTENT), and so is where: the model names the destination by its id from the
card's list of parts, ``tN`` for a target and ``tN:<task id>`` for one of the document's
tasks (``task_ref``). ``locate`` checks that id against the plan, and nothing else: no
learner word is read here, no number, title or kind is matched in what they said. An id
the plan does not have is no destination. A question about a target still ahead is answered
by the model from the card's list of parts and marked ``[[taught: id]]``, never matched here.

The practice is ranked from the plan, not the learner's words: a target that holds the
document's practice tasks (ADR-048) is the practice; without tasks, one whose title says it
is the practice outranks one that asks the document's own questions. The card marks the
practice by this rank, and ``practice_candidates`` hands the engine that order for a request
to be asked something when the target on the floor has nothing to ask.

Nothing here calls a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tutor_agent.lesson.blueprint import BlueprintV3, TargetV3, Task
from tutor_agent.limits import LESSON

TEACH = LESSON["teach"]

#: A title that names the practice. "Test", "task", "questions" and "mock" count only as a
#: label ("Test 2", "Tasks", "Mock test"). It reads the document's heading, never the
#: learner's words.
_PRACTICE_TITLE = re.compile(
    r"\b(practi[cs]e|practise|exercises?|sample questions?|quiz(?:zes)?|"
    r"drills?|try it|your turn|abhyas)\b|"
    r"\bmock\s+(?:tests?|exams?)\b|"
    r"^\s*(?:tests?|tasks?|questions?|mock)\s*(?:\d+\b|[:—–-]|$)",
    re.IGNORECASE,
)

#: The practice tiers, best first. ``practice_rank`` returns one of these or 0.
RANK_TITLED = 3
RANK_TASK = 2
RANK_ASKS = 1


@dataclass(frozen=True, slots=True)
class Destination:
    #: The target's position in the plan.
    index: int
    #: The task's position in the target, when the id names one of the document's tasks.
    task: int | None = None


def task_ref(target: TargetV3, task: Task) -> str:
    """The id a card lists one of the document's tasks by, and the model names it with:
    the target's id and the task's (``t9:T1``)."""
    return f"{target.id}:{task.id}"


def _heading(target: TargetV3) -> str:
    return target.display_title or target.source_heading


def practice_rank(target: TargetV3) -> int:
    """How surely ``target`` is the lesson's practice: a target that holds the document's
    practice tasks, or whose heading names the practice and that asks something, is
    ``RANK_TITLED``; one with tasks (a worked example only) ``RANK_TASK``; one that asks
    the document's own questions ``RANK_ASKS``; else 0."""
    practice_tasks = [task for task in target.tasks if task.role == "practice"]
    asks = _asks(target)
    asks_source = asks > 0
    if practice_tasks:
        return RANK_TITLED
    if _PRACTICE_TITLE.search(_heading(target)) is not None and (asks_source or target.tasks):
        return RANK_TITLED
    if target.tasks:
        return RANK_TASK
    if asks >= int(TEACH["practiceMinAsks"]):
        return RANK_ASKS
    return 0


def _asks(target: TargetV3) -> int:
    """How many of the document's own questions and tasks a target asks."""
    return len(target.document_questions) + len(target.tasks)


def is_practice(target: TargetV3) -> bool:
    """Whether the target is a practice destination of any tier (see ``practice_rank``)."""
    return practice_rank(target) > 0


def practice_candidates(blueprint: BlueprintV3, current: int) -> list[int]:
    """Every practice target, best first. Real practice (titled, or with the document's
    tasks) comes before a target that merely asks the document's questions; among real
    practice the first one ahead of ``current`` wins, then those behind, then the rest."""
    ranked = [(index, practice_rank(target)) for index, target in enumerate(blueprint.targets)]
    return [
        index
        for index, rank in sorted(
            (pair for pair in ranked if pair[1] > 0),
            key=lambda pair: (pair[1] < RANK_TASK, pair[0] < current, pair[0]),
        )
    ]


def locate(blueprint: BlueprintV3, named: str) -> Destination | None:
    """The destination the model named from the card's list of parts: a target's id
    (``t4``), or a task's (``t9:T1``, ``task_ref``). ``None`` when the plan has no such
    id: nothing is guessed from anything else."""
    key = named.strip().casefold()
    if not key:
        return None
    part, colon, task_id = key.partition(":")
    for index, target in enumerate(blueprint.targets):
        if target.id.casefold() != part.strip():
            continue
        if not colon:
            return Destination(index)
        for number, task in enumerate(target.tasks):
            if task.id.casefold() == task_id.strip():
                return Destination(index, number)
        return None
    return None


__all__ = [
    "RANK_ASKS", "RANK_TASK", "RANK_TITLED", "Destination", "is_practice", "locate",
    "practice_candidates", "practice_rank", "task_ref",
]
