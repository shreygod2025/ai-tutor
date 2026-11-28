"""What the policies read of a compiled learning target (Blueprint v3 ``TargetV3``).

The policies only read; they never build or change a target. These protocols name the
attributes read, so the blueprint's Pydantic models satisfy them as they are and a test
can satisfy them with small records. A target is taught in chunks (``ChunkView``): the
points of one idea, the slice of the document they rest on (``material``), real instances
of the idea the tutor explains (``examples``) and the check intent a check written live
must verify (``CheckView``, with the criteria a right answer meets and the practice case
the learner works it on, ``CaseView``). ``target_check`` is the check of
the whole capability, asked at mastery and again for entry and retrieval; the document's
own questions are asked word for word (``DocumentQuestionView``); the document's tasks are
run by the task engine (ADR-048).

The lookups below find a part of the target by its id; ids are unique across a plan (V4).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol


class CriterionView(Protocol):
    """One thing a right answer to a check shows (``Criterion``), and the blocks that make
    it right: its id is its check's and a number, ``t4c1k.1``."""

    id: str
    says: str
    cites: Sequence[str]


class CaseView(Protocol):
    """A check's practice case (``PracticeCase``): what the learner works on, put up when
    the check is asked and never explained first. A picture (``media``, its description on
    the plan's media) or the document's own words, never one made for the lesson. It has
    nothing to notice: what a right answer finds in it is the check's criteria."""

    id: str
    kind: str
    text: str
    media: Sequence[str]
    cites: Sequence[str]


class CheckView(Protocol):
    """A check intent (``CheckIntent``): what a check written live must verify, what kind
    of use of the idea it asks for, its criteria, its practice case (``case``, or None)
    and what it is built on (``uses``: its case's id or one an earlier check put up,
    ``learner``, or ""; never a chunk's example)."""

    id: str
    intent: str
    kind: str
    criteria: Sequence[CriterionView]
    uses: str
    case: CaseView | None


class PointView(Protocol):
    """One or two spoken sentences of a chunk's explanation and its board notes."""

    id: str
    text: str
    cites: Sequence[str]
    board: Sequence[Any]


class MaterialView(Protocol):
    """The slice of the document a chunk rests on, one block a line (code sets it)."""

    block_ids: Sequence[str]
    text: str


class ExampleView(Protocol):
    """A real instance of a chunk's idea (``ChunkExample``), which the tutor shows and
    explains: a picture (``media``) or the document's words, never one made for the
    lesson; ``use`` is what to notice. No check is built on it."""

    id: str
    kind: str
    text: str
    media: Sequence[str]
    cites: Sequence[str]
    use: str


class ChunkView(Protocol):
    """One idea a target teaches (``Chunk``): its points, another angle on it, its
    material and examples, its check intent, or the document's question that checks it
    (``checked_by``)."""

    id: str
    points: Sequence[PointView]
    alt_angle: str
    material: MaterialView
    examples: Sequence[ExampleView]
    check: CheckView | None
    checked_by: str

    @property
    def said_in_passing(self) -> bool:
        """Said in passing: nothing checks it and it rests on no section taught in depth."""
        ...


class KeyView(Protocol):
    """The document's own answer to its question."""

    expected: str
    accept: Sequence[str]
    criteria: Sequence[str]
    cites: Sequence[str]


class DocumentQuestionView(Protocol):
    """The document's own question (``DocumentQuestion``), asked word for word: right after
    the teaching of ``chunk`` (stage ``chunk``), or after the chunks at ``practice`` or
    ``mastery``. With no ``key`` it is asked and acknowledged, never graded."""

    id: str
    block_id: str
    prompt: str
    chunk: str
    stage: str
    key: KeyView | None
    media: Sequence[str]


class MisconceptionView(Protocol):
    """A wrong idea the assessor can name by id, and the blocks that settle it."""

    id: str
    wrong_idea: str
    cites: Sequence[str]


class TaskView(Protocol):
    """One of the document's tasks, run by the task engine (ADR-048)."""

    id: str
    items: Sequence[Any]


class TargetView(Protocol):
    """A learning target (``TargetV3``): its chunks in teaching order, its target check
    (also its entry and retrieval check), the document's own questions and its tasks
    (ADR-048, run by the task engine), and what the session and the assessor read of it."""

    id: str
    kind: str
    capability: str
    evidence: str
    focus: str
    needs: Sequence[str]
    difficulty: str
    priority: str
    display_title: str
    bridge: str
    chunks: Sequence[ChunkView]
    target_check: CheckView | None
    document_questions: Sequence[DocumentQuestionView]
    misconceptions: Sequence[MisconceptionView]
    tasks: Sequence[TaskView]


#: ``CheckView.uses`` when a check is built on the learner's own words.
USES_LEARNER = "learner"
#: The ``DocumentQuestionView.stage`` that asks a question right after its chunk.
ON_CHUNK = "chunk"


def has_case(check: CheckView) -> bool:
    """Whether a check works on a case (its own practice case, or one an earlier check put
    up), rather than on the learner's own words or on the idea alone."""
    return bool(check.uses) and check.uses != USES_LEARNER


#: The attribute by which a plan marks a check (or its practice case) or a task that the
#: document expressly sets to be tried before it is taught or its model shown.
TRY_FIRST = "try_first"


def tried_first(item: Any) -> bool:
    """Whether the document expressly sets ``item`` (a check, through itself or its practice
    case, or a task) to be tried before it is taught or its model is shown (``TRY_FIRST``).
    A plan with no such mark is taught first, and its worked example demonstrated."""
    if item is None:
        return False
    if bool(getattr(item, TRY_FIRST, False)):
        return True
    case = getattr(item, "case", None)
    return case is not None and bool(getattr(case, TRY_FIRST, False))


def brief(chunk: ChunkView) -> bool:
    """A chunk said in passing: nothing checks it and none of its blocks lies in a section
    taught in depth, so the lesson asks nothing on it. A chunk resting on a section taught
    in depth is taught whole, a move of its own, check or none
    (``Chunk.said_in_passing``)."""
    return chunk.said_in_passing


def chunk_by_id(target: TargetView, chunk_id: str) -> ChunkView | None:
    return next((chunk for chunk in target.chunks if chunk.id == chunk_id), None)


def question_by_id(target: TargetView, question_id: str) -> DocumentQuestionView | None:
    return next((q for q in target.document_questions if q.id == question_id), None)


def task_by_id(target: TargetView, task_id: str) -> TaskView | None:
    return next((task for task in target.tasks if task.id == task_id), None)


def check_by_id(target: TargetView, check_id: str) -> CheckView | None:
    """A chunk's check intent or the target check, by its id."""
    if target.target_check is not None and target.target_check.id == check_id:
        return target.target_check
    return next((
        chunk.check for chunk in target.chunks
        if chunk.check is not None and chunk.check.id == check_id
    ), None)


def chunk_of(target: TargetView, check_id: str) -> ChunkView | None:
    """The chunk ``check_id`` checks: its own check intent, the document question that
    checks it (``checked_by``) or one placed on it (stage ``chunk``)."""
    for chunk in target.chunks:
        if (chunk.check is not None and chunk.check.id == check_id) or (
            chunk.checked_by and chunk.checked_by == check_id
        ):
            return chunk
    question = question_by_id(target, check_id)
    if question is not None and question.stage == ON_CHUNK and question.chunk:
        return chunk_by_id(target, question.chunk)
    return None


def checked_chunk(target: TargetView, check_id: str) -> ChunkView | None:
    """The chunk whose check ``check_id`` is: its own check intent, or the document's
    question that checks it (``checked_by``). A question merely placed on a chunk is not
    its check."""
    return next((
        chunk for chunk in target.chunks
        if (chunk.check is not None and chunk.check.id == check_id)
        or (chunk.checked_by and chunk.checked_by == check_id)
    ), None)


def case_by_id(target: TargetView, case_id: str) -> CaseView | None:
    """A practice case of one of the target's checks, by its id. A check may also use the
    case an earlier target's check put up; that one is not the target's, and is None here."""
    if not case_id:
        return None
    checks = [chunk.check for chunk in target.chunks if chunk.check is not None]
    checks += [target.target_check] if target.target_check is not None else []
    return next((c.case for c in checks if c.case is not None and c.case.id == case_id), None)


def example_by_id(target: TargetView, example_id: str) -> ExampleView | CaseView | None:
    """An instance the target puts up, by its id: an example of one of its chunks, which
    the tutor shows and explains, or the practice case of one of its checks
    (``case_by_id``), which goes up right before its check is asked. A check may also use
    a case an earlier target put up; that one is not the target's, and is None here."""
    if not example_id:
        return None
    found = next((
        example for chunk in target.chunks for example in chunk.examples
        if example.id == example_id
    ), None)
    return found if found is not None else case_by_id(target, example_id)


def criterion_check(
    target: TargetView, criterion_id: str,
) -> tuple[ChunkView | None, CheckView] | None:
    """The check a criterion belongs to, with its chunk (None for the target check); None
    when the criterion is not the target's."""
    for chunk in target.chunks:
        if chunk.check is not None and any(c.id == criterion_id for c in chunk.check.criteria):
            return chunk, chunk.check
    check = target.target_check
    if check is not None and any(c.id == criterion_id for c in check.criteria):
        return None, check
    return None


def question_graded(question: DocumentQuestionView) -> bool:
    """A document question is graded only against the document's own key."""
    key = question.key
    return key is not None and bool(
        key.expected.strip()
        or any(value.strip() for value in key.accept)
        or any(value.strip() for value in key.criteria)
    )


def target_material(target: TargetView) -> str:
    """The target's material: each block its chunks rest on, once, in the order the
    chunks reach it. The target check is judged against the whole of it."""
    lines: dict[str, str] = {}
    for chunk in target.chunks:
        texts = chunk.material.text.split("\n") if chunk.material.text else []
        for block, line in zip(chunk.material.block_ids, texts, strict=False):
            lines.setdefault(block, line)
    return "\n".join(lines.values())


def misconception_by_id(target: Any, ident: str) -> Any | None:
    """The target's misconception the assessor named, by its id or, failing that, by its
    exact wrong idea (case aside). Nothing is matched by similarity."""
    name = " ".join(ident.split()).casefold()
    if not name:
        return None
    for misconception in target.misconceptions:
        if misconception.id.casefold() == name:
            return misconception
    for misconception in target.misconceptions:
        if " ".join(misconception.wrong_idea.split()).casefold() == name:
            return misconception
    return None
