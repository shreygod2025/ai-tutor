"""Checks policy (Viji's practice policy): what is asked of a target, and when.

Nothing here writes a question. A chunk's check is its check intent, which the tutor
turns into one question in the turn that asks it; the document's own questions are asked
word for word; its tasks are run by the task engine (ADR-048). What is asked, in order:

- In the chunks: a chunk's check right after its teaching and examples (or the document's
  question that checks it, ``checked_by``), then the document's questions placed on the
  chunk. A chunk taught in depth that nothing asks on has its guided go instead
  (``guides``), never graded. A brief chunk asks nothing: the lesson flows on to the next
  chunk.
- Practice: the document's practice questions, then its tasks, in plan order.
- Mastery: the document's mastery questions, then the target check, the check of the
  whole capability.

The deciding check (REDESIGN 2.2) is the target check, else the last of the document's
mastery questions that has a key, else the last task; a target with none of these is
decided by nothing and ends taught.
"""

from __future__ import annotations

from tutor_agent.lesson.pedagogy.config import DEFAULT, PolicyConfig
from tutor_agent.lesson.pedagogy.state import ChunkRecord, TargetState
from tutor_agent.lesson.pedagogy.target import (
    ON_CHUNK,
    ChunkView,
    DocumentQuestionView,
    TargetView,
    brief,
    chunk_by_id,
    question_graded,
)

#: The document question stages that come after the chunks.
PRACTICE, MASTERY = "practice", "mastery"


def all_met(chunk: ChunkView, record: ChunkRecord | None) -> bool:
    """Every criterion of the chunk's check is met: the learner showed it, so it is not
    taught. A chunk with no check has nothing to meet and is always taught."""
    if chunk.check is None or not chunk.check.criteria or record is None:
        return False
    return all(criterion.id in record.met for criterion in chunk.check.criteria)


class ChecksPolicy:
    def __init__(self, config: PolicyConfig = DEFAULT) -> None:
        self.config = config

    @staticmethod
    def deciding(target: TargetView) -> str:
        """The id of what decides the target: its target check, else its last keyed
        document question at mastery, else its last task; "" when nothing does."""
        if target.target_check is not None:
            return target.target_check.id
        keyed = [
            q for q in target.document_questions if q.stage == MASTERY and question_graded(q)
        ]
        if keyed:
            return keyed[-1].id
        return target.tasks[-1].id if target.tasks else ""

    @staticmethod
    def placed(target: TargetView, chunk_id: str) -> list[DocumentQuestionView]:
        """The document's questions asked right after the teaching of ``chunk_id``."""
        return [
            q for q in target.document_questions if q.stage == ON_CHUNK and q.chunk == chunk_id
        ]

    @classmethod
    def guides(cls, target: TargetView, chunk: ChunkView) -> bool:
        """Whether ``chunk``, once taught, is followed by its guided go: it is taught in
        depth (not said in passing) and nothing asks on it (no check of its own, no
        document question that checks it or is asked right after it). The tutor works
        through it with the learner, ungraded, and the lesson goes on."""
        return (
            chunk.check is None and not chunk.checked_by and not brief(chunk)
            and not cls.placed(target, chunk.id)
        )

    @staticmethod
    def practice(target: TargetView) -> list[str]:
        """What is asked at practice, in order: the document's practice questions (and a
        question placed on a chunk the target does not teach), then its tasks."""
        questions = [
            q.id for q in target.document_questions
            if q.stage == PRACTICE
            or (q.stage == ON_CHUNK and chunk_by_id(target, q.chunk) is None)
        ]
        return [*questions, *(task.id for task in target.tasks)]

    @staticmethod
    def mastery(target: TargetView) -> list[str]:
        """What is asked at mastery, in order: the document's mastery questions, then the
        target check."""
        found = [q.id for q in target.document_questions if q.stage == MASTERY]
        if target.target_check is not None:
            found.append(target.target_check.id)
        return found

    def next_practice(self, target: TargetView, state: TargetState) -> str:
        """The next practice question or task not yet asked, else ""."""
        return next((ident for ident in self.practice(target) if state.check(ident) is None), "")

    def next_mastery(self, target: TargetView, state: TargetState) -> str:
        """The next mastery question not yet asked, then the target check unless it was
        already answered (right before teaching, or decided at mastery), else ""."""
        due = (ident for ident in self.mastery(target) if self._due(target, state, ident))
        return next(due, "")

    def left(self, target: TargetView, state: TargetState) -> list[str]:
        """Every practice and mastery asking still to come, for the session estimate."""
        return [
            ident for ident in (*self.practice(target), *self.mastery(target))
            if self._due(target, state, ident)
        ]

    @staticmethod
    def _due(target: TargetView, state: TargetState, ident: str) -> bool:
        """Not yet asked; or the target check, asked before teaching and missed, which is
        asked again now that it was taught."""
        record = state.check(ident)
        if record is None:
            return True
        check = target.target_check
        return check is not None and ident == check.id and record.result == "unassessed"
