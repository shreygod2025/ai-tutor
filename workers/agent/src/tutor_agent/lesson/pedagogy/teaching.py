"""Teaching policy: the next move for one learning target, as a state machine on chunks.

The Lesson Engine decides which target comes next and where the learner is; this policy
decides how that target is taught from its plan and the learner's evidence; the model
only expresses the move it is given. Viji's loop: explain, example, guided practice,
independent practice, mastery check; after a miss, diagnose, scaffold, retry, then retry,
remediate or skip.

A target runs entry, chunks, practice and mastery and is done (``LIMITS.lesson.pedagogy.
stages``); an earlier target is asked its target check again later (retrieval,
``SessionPolicy``). The first move carries the target's ``bridge``.

- Entry: the target check is asked first only when the learner has shown or claimed the
  target (``entryCheck``). Right with no help: flagged ``expert``, past the chunks to
  practice and mastery. Anything else is acknowledged, never corrected, and the chunks are
  taught.
- Chunks, in order, each taught first (owner, 12 Nov 2026; TCY #4): explained, its
  examples shown and talked through (``explain``), then its check asked (``ask``: the
  tutor writes it live from the intent), on its case when it has one (the case goes up
  raw after the teaching, ``example``), or the document's question that checks it. A
  chunk whose every criterion the learner already showed (credits of kind shown) is
  ``credited`` and not taught: nothing is said of it. Only a check the document expressly
  sets to be tried before it is taught (``tried_first``) opens on its case before any
  teaching (``ask``, why ``case``); one they showed part of, or claimed, is checked first
  the same way. Right with no help, it ``passed`` and is never taught. Anything else is
  met by a response that teaches the chunk from their answer (``card_inputs["teach"]``:
  its points, notes and examples), the chunk is ``shown`` and the lesson goes on. A chunk
  taught in depth that nothing asks on (no check, no document question) is followed by its
  guided go (``guide``): the tutor works through it with the learner, who finishes its
  example or reacts to it; never graded, never counted, then the next chunk. A brief
  chunk, said in passing, asks nothing: the next chunk follows at once. The document's
  questions placed on a chunk follow its check.
- Practice: the document's practice questions, then its tasks (run by the task engine,
  whose outcome comes back as ``Evidence.task``).
- Mastery: the document's mastery questions, then the target check. The deciding check's
  unaided right answer makes the target mastered; a right answer with help ends it
  assisted, flagged ``retrieve``: its fresh, unaided asking is the retrieval, later in the
  lesson (``SessionPolicy``), never the same check again right after the answer.
- A miss on an open check is met once and the lesson goes on (``RemediationPolicy``;
  owner, 12 Nov 2026; TCY #7, #8): an answer in the right direction is completed
  (``complete``, the check assisted); a wrong answer, a wrong idea or none is set right
  and the idea taught from the chunk (``correct``, the check shown); an answer off the
  point has the check put once in fresh words (``rephrase``). No check is asked again for
  a better answer. A question or an unreadable answer is clarified and spends nothing.
- "Move on" with a check open (``Evidence.skip``) closes that check ``skipped`` and the
  target goes on; a skipped check never comes back. With nothing open, or at entry, the
  target is put aside (``Evidence.move_on``).
- "Quiz me" (``Evidence.quiz``): the check of the chunk the target is at is asked now,
  before whatever of that chunk was still to be taught (a check first, then) or shown.

``TeachingPolicy.next_move(target, state, evidence, clock, prefs) -> Move`` is pure: no
I/O, no model call, no reading of the learner's words; the assessor's reading and the
credits are the evidence. ``TeachingPolicy.credit`` applies credits to any target's state
without a move. The ``Move`` carries the target's next state, which the engine stores.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from tutor_agent.lesson.pedagogy.assessment import Assessment, Credit, _uncertain
from tutor_agent.lesson.pedagogy.checks import ChecksPolicy, all_met
from tutor_agent.lesson.pedagogy.config import (
    ACTIONS,
    DEFAULT,
    DELIVERIES,
    RESULTS,
    STAGES,
    VERDICTS,
    PolicyConfig,
)
from tutor_agent.lesson.pedagogy.feedback import FeedbackPolicy, TeachingDecision
from tutor_agent.lesson.pedagogy.mastery import MasteryPolicy
from tutor_agent.lesson.pedagogy.remediation import Diagnosis, RemediationPolicy
from tutor_agent.lesson.pedagogy.state import (
    GRADED_RESULTS,
    CheckRecord,
    ChunkRecord,
    TargetState,
    best,
)
from tutor_agent.lesson.pedagogy.target import (
    USES_LEARNER,
    CheckView,
    ChunkView,
    ExampleView,
    TargetView,
    brief,
    check_by_id,
    checked_chunk,
    chunk_by_id,
    chunk_of,
    criterion_check,
    example_by_id,
    has_case,
    question_by_id,
    question_graded,
    target_material,
    task_by_id,
    tried_first,
)

#: What happened since the last move: a delivery heard, a check answered, credits read
#: from what the learner said, a task's outcome, or the learner's choice for this target
#: (to put it aside, to skip the check on the floor, to be taught first, to be quizzed now).
EVIDENCE_KINDS = (
    "delivered", "answer", "credits", "task", "move_on", "skip", "teach_first", "quiz",
)
#: The ref of a chunk's guided go: its chunk's id and this suffix (``Move.ref``).
GUIDE_SUFFIX = ":go"
#: The key a quiz move's card inputs carry (``Evidence.quiz``): a check was found to ask now.
QUIZ = "quiz"
#: Why a check is asked (``card_inputs["purpose"]``): the target check before teaching
#: (entry), a chunk's check before teaching (check_first) or after it (check), the
#: document's question, a task, the target check at mastery, or again later (retrieval).
PURPOSES = ("entry", "check_first", "check", "question", "task", "mastery", "retrieval")
#: Why a check comes before its teaching (``card_inputs["why"]``, an entry or a check first):
#: they said they know it, their words showed part of it, they mastered every target it
#: needs, the policy opens every target on its check (entryCheck ``when_item``), they
#: asked to be quizzed now, or the chunk opens on its case (case first).
WHY_FIRST = ("claimed", "shown", "needs", "every", "quiz", "case")


@dataclass(frozen=True, slots=True)
class Evidence:
    """What the engine reports to the policy. ``ref`` is the delivered move's ref
    (``Move.ref``), the answered check's id or the task's; ``credited`` are the credits a
    ``credits`` report carries (``Credit``: a criterion shown or claimed in the learner's
    own words); ``result`` is a finished task's outcome as its own attempts left it."""

    kind: str
    ref: str = ""
    assessment: Assessment | None = None
    credited: tuple[Credit, ...] = ()
    result: str = ""

    def __post_init__(self) -> None:
        if self.kind not in EVIDENCE_KINDS:
            raise ValueError(f"unknown evidence kind: {self.kind}")
        if self.kind == "answer" and (self.assessment is None or not self.ref):
            raise ValueError("an answer names its check and carries its assessment")
        if self.kind == "credits" and not self.credited:
            raise ValueError("a credits report carries at least one credit")
        if self.kind != "credits" and self.credited:
            raise ValueError("only a credits report carries credits")
        if self.kind == "task" and (not self.ref or self.result not in RESULTS):
            raise ValueError("a task's outcome names the task and a result")
        if self.kind != "task" and self.result:
            raise ValueError("only a task's outcome carries a result")

    @classmethod
    def delivered(cls, ref: str) -> Evidence:
        return cls("delivered", ref)

    @classmethod
    def answer(cls, check_id: str, assessment: Assessment) -> Evidence:
        return cls("answer", check_id, assessment)

    @classmethod
    def credits(cls, credits: Iterable[Credit]) -> Evidence:
        return cls("credits", credited=tuple(credits))

    @classmethod
    def task(cls, task_id: str, result: str) -> Evidence:
        """The task ``task_id`` the policy asked is over: ``result`` is independent,
        assisted, shown, answered or skipped, as the task's own attempts left it. Its
        hints and its shown answer were the task's help: the policy does not help again."""
        return cls("task", task_id, result=result)

    @classmethod
    def move_on(cls) -> Evidence:
        """They put the target on the floor aside: it closes, moved on."""
        return cls("move_on")

    @classmethod
    def skip(cls) -> Evidence:
        """They moved on from the check on the floor: it closes skipped, never asked
        again, and the target goes on."""
        return cls("skip")

    @classmethod
    def teach_first(cls) -> Evidence:
        return cls("teach_first")

    @classmethod
    def quiz(cls) -> Evidence:
        """They asked to be quizzed on the idea they are on (INTENT quiz)."""
        return cls("quiz")


@dataclass(frozen=True, slots=True)
class Clock:
    """The session clock in seconds: elapsed since the learner joined, and the stop the
    lesson must end by (the safety stop)."""

    elapsed: float
    stop: float

    def remaining(self, reserve: float = 0.0) -> float:
        return self.stop - self.elapsed - reserve


@dataclass(frozen=True, slots=True)
class Prefs:
    """The learner's choices that shape teaching."""

    #: Targets the learner said they already know, whole (their opening answer, read
    #: privately): each opens on its target check (entryCheck ``when_claimed``,
    #: ``when_shown``), or, with none, has its chunks checked first.
    claimed_known: frozenset[str] = frozenset()
    #: Targets mastered so far this lesson: a target all of whose ``needs`` are among
    #: them is one the learner has shown they may know (entryCheck ``when_shown``).
    mastered: frozenset[str] = frozenset()
    #: The learner wants to be taught before being asked: no target check or chunk check
    #: is asked before its teaching.
    teach_first: bool = False


@dataclass(frozen=True, slots=True)
class Move:
    """One move of the Pedagogical Engine, for the model to express.

    ``stage`` and ``check_id`` are where the target is after the move: the check now open
    for an answer (a chunk's check, the document's question, a task or the target check),
    or None. ``action`` is what the tutor does first: a response to the learner's answer
    (``LIMITS.lesson.pedagogy.actions``) or a delivery (``deliveries``). ``card_inputs``
    holds the approved text and ids the card is built from (never an answer key, except
    the answer a ``correct`` move shows); when the turn goes on past the response it holds
    ``next``, the move that follows in the same turn. ``decision`` is the accepted
    response to an answer (praise gate, attempt, result). ``ref`` names a delivery so its
    receipt can be reported (``Evidence.delivered``). ``rung`` is the hint ladder's rung
    the move stands on (``LIMITS.lesson.pedagogy.ladder``), 0 before a miss. ``state`` is
    the target's state after the move: the engine stores it.
    """

    stage: str
    check_id: str | None
    action: str
    card_inputs: Mapping[str, Any]
    state: TargetState
    decision: TeachingDecision | None = None
    ref: str = ""
    rung: int = 0

    def __post_init__(self) -> None:
        if self.action not in (*ACTIONS, *DELIVERIES):
            raise ValueError(f"unknown move action: {self.action}")
        if self.stage not in STAGES:
            raise ValueError(f"unknown stage: {self.stage}")
        if isinstance(self.rung, bool) or not isinstance(self.rung, int) or self.rung < 0:
            raise ValueError(f"a move's rung is a count from 0, not {self.rung!r}")
        object.__setattr__(self, "card_inputs", MappingProxyType(dict(self.card_inputs)))

    @property
    def closes(self) -> bool:
        """The target is done after this move: the engine picks the next one."""
        return self.state.done


@dataclass(frozen=True, slots=True)
class OpenCriterion:
    """A criterion still open to credit: of an undecided chunk's check or of the target
    check of the current target and the next ``credits.lookaheadTargets`` targets."""

    target_id: str
    check_id: str
    #: The chunk whose check it is; "" for the target check.
    chunk_id: str
    criterion_id: str
    says: str


class TeachingPolicy:
    """How one target is taught. Stateless: every input is an argument."""

    def __init__(self, config: PolicyConfig = DEFAULT) -> None:
        self.config = config
        self.checks = ChecksPolicy(config)
        self.remediation = RemediationPolicy()
        self.mastery = MasteryPolicy(config, self.checks)

    # -- the one entry point -------------------------------------------------------------

    def next_move(
        self,
        target: TargetView,
        state: TargetState | None,
        evidence: Evidence | None,
        clock: Clock,
        prefs: Prefs = Prefs(),
    ) -> Move:
        """The next move for ``target`` given its ``state`` and what just happened.

        ``evidence`` None asks for the move at the current position again (after a
        resume, say) without changing anything; a first call starts the target. Credits
        are applied (``credit``) and the move at the current position is returned: they
        shape what comes next, never an asking already open. An answer to a check that is
        not open is refused (ValueError): the engine never grades a question the learner
        was not asked.
        """
        state = state if state is not None else TargetState(target.id)
        if state.target_id != target.id:
            raise ValueError("the state belongs to another target")
        if evidence is not None and evidence.kind == "credits":
            state = self.credit(target, state, evidence.credited)
        opening = state.status == "unseen"
        if opening:
            state = replace(
                state, status="in_progress", stage="entry", started_at=clock.elapsed,
            )
            if prefs.teach_first:
                state = state.with_flags("teach_first")
        kind = evidence.kind if evidence is not None else ""
        if kind in ("", "credits"):
            move = self._current(target, state, clock, prefs)
        elif kind == "delivered":
            assert evidence is not None
            move = self._delivered(target, state, evidence.ref, clock, prefs)
        elif kind == "answer":
            assert evidence is not None and evidence.assessment is not None
            move = self._answered(target, state, evidence.ref, evidence.assessment, clock, prefs)
        elif kind == "task":
            assert evidence is not None
            move = self._task_done(target, state, evidence.ref, evidence.result, clock, prefs)
        elif kind == "move_on":
            move = (
                self._current(target, state, clock, prefs) if state.done
                else self._move_on(target, state, clock)
            )
        elif kind == "skip":
            move = (
                self._current(target, state, clock, prefs) if state.done
                else self._skip(target, state, clock, prefs)
            )
        elif kind == "quiz":
            move = self._quiz(target, state, clock, prefs)
        else:
            move = self._teach_first(target, state, clock, prefs)
        if opening and target.bridge.strip():
            # A target opens with its bridge from what the learner already knows.
            move = replace(move, card_inputs={**move.card_inputs, "bridge": target.bridge})
        return move

    # -- credits -----------------------------------------------------------------------------

    def credit(
        self, target: TargetView, state: TargetState | None, credits: Iterable[Credit],
    ) -> TargetState:
        """``state`` with ``credits`` applied; no move, so the engine can credit any
        target, opened or not. A criterion credited ``shown`` is met; a chunk whose every
        criterion is met before its teaching began is ``credited``, and is not taught. A
        ``claimed`` credit is kept: it makes its chunk (or, on the target check, the
        target) open on its check. A credit is idempotent: a criterion already met, or
        already claimed, changes nothing. A credit for a criterion the target does not
        have is not this target's and changes nothing; one for a target already closed is
        kept as evidence and moves nothing."""
        state = state if state is not None else TargetState(target.id)
        if state.target_id != target.id:
            raise ValueError("the state belongs to another target")
        for credit in credits:
            owner = criterion_check(target, credit.criterion_id)
            if owner is None:
                continue
            chunk, _check = owner
            if chunk is None:
                met, kept = _credited(state.met, state.credits, credit)
                state = replace(state, met=met, credits=kept)
                continue
            record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            met, kept = _credited(record.met, record.credits, credit)
            record = replace(record, met=met, credits=kept)
            if (
                record.status == "unseen" and not state.done and state.pending != chunk.id
                and all_met(chunk, record)
            ):
                record = replace(record, status="credited")
            state = state.with_chunk(record)
        return state

    def open_criteria(
        self, targets: Sequence[TargetView], states: Mapping[str, TargetState],
        current: str | None, *, opening: bool = False,
    ) -> tuple[OpenCriterion, ...]:
        """The criteria open to credit (``openCriteria``): those of the current target's
        undecided chunks and of its target check, and of the next ``lookaheadTargets``
        targets'; for the reading of the opening answer (``opening``), every target's."""
        order = [target.id for target in targets]
        if opening or current is None or current not in order:
            scope = list(targets)
        else:
            start = order.index(current)
            scope = list(targets[start : start + 1 + self.config.lookahead_targets])
        found: list[OpenCriterion] = []
        for target in scope:
            state = states.get(target.id) or TargetState(target.id)
            if state.done or not hasattr(target, "chunks"):
                continue
            for chunk in target.chunks:
                record = state.chunk(chunk.id)
                if chunk.check is None or (record is not None and record.settled):
                    continue
                met = record.met if record is not None else ()
                found += [
                    OpenCriterion(target.id, chunk.check.id, chunk.id, c.id, c.says)
                    for c in chunk.check.criteria if c.id not in met
                ]
            check = target.target_check
            decided = state.check(check.id) if check is not None else None
            if check is not None and (decided is None or decided.result not in GRADED_RESULTS):
                found += [
                    OpenCriterion(target.id, check.id, "", c.id, c.says)
                    for c in check.criteria if c.id not in state.met
                ]
        return tuple(found)

    # -- positions -------------------------------------------------------------------------

    def _current(self, target: TargetView, state: TargetState, clock: Clock,
                 prefs: Prefs) -> Move:
        """The move at the current position, unchanged."""
        if state.done:
            return Move("done", None, "close", self._base(target), state)
        if state.check_id:
            inputs = {**self._base(target), **self._asking_inputs(target, state, state.check_id),
                      "again": True}
            record = state.check(state.check_id)
            return Move(state.stage, state.check_id, "ask", inputs, state,
                        rung=record.rung if record is not None else 0)
        if state.pending:
            return self._redeliver(target, state)
        return self._advance(target, state, clock, prefs)

    def _advance(self, target: TargetView, state: TargetState, clock: Clock,
                 prefs: Prefs) -> Move:
        """The next move from where the target is, stage by stage; it ends when nothing
        is left to teach or ask."""
        check = target.target_check
        if state.stage == "retrieval":
            if check is None:
                return Move("done", None, "close", self._base(target),
                            replace(state, stage="done", check_id="", chunk_id=""))
            return self._ask_check(target, state, check, None, purpose="retrieval",
                                   stage="retrieval", new=True)
        if state.stage == "entry":
            if (
                check is not None and state.check(check.id) is None
                and self._entry_applies(target, state, prefs)
            ):
                return self._instance_first(target, state, check, None, stage="entry") or (
                    self._ask_check(target, state, check, None, purpose="entry",
                                    stage="entry", new=True,
                                    why=self._entry_why(target, state, prefs))
                )
            state = replace(state, stage="chunks")
        if state.stage == "chunks":
            if not state.flagged("expert"):
                move, state = self._walk(target, state, prefs)
                if move is not None:
                    return move
            state = replace(state, stage="practice", chunk_id="")
        if state.stage == "practice":
            ident = self.checks.next_practice(target, state)
            if ident:
                return self._ask_document(target, state, ident, stage="practice")
            state = replace(state, stage="mastery")
        ident = self.checks.next_mastery(target, state)
        if ident and check is not None and ident == check.id:
            state = replace(state, stage="mastery")
            return self._instance_first(target, state, check, None, stage="mastery") or (
                self._ask_check(target, state, check, None, purpose="mastery",
                                stage="mastery", new=state.check(ident) is not None)
            )
        if ident:
            return self._ask_document(target, state, ident, stage="mastery")
        return self._close(target, state, "complete", clock)

    def _walk(self, target: TargetView, state: TargetState,
              prefs: Prefs) -> tuple[Move | None, TargetState]:
        """The chunks in order: the first move of the first chunk not yet through, or None
        (with the state the walk left, chunks credited on the way) when all are."""
        teach_first = self._teach_first_on(state, prefs)
        for chunk in target.chunks:
            record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            if record.status == "unseen" and all_met(chunk, record):
                # They showed every criterion already: not taught, nothing said.
                record = replace(record, status="credited")
                state = state.with_chunk(record)
            if record.status == "unseen":
                why = ""
                if chunk.check is not None and self._checks_first(
                    target, chunk, record, state, prefs, teach_first,
                ):
                    why = "shown" if record.met else "claimed"
                elif chunk.check is not None and self._case_first(chunk, state, teach_first):
                    why = "case"
                if why:
                    assert chunk.check is not None
                    return self._instance_first(
                        target, state, chunk.check, chunk, stage="chunks",
                    ) or self._ask_check(target, state, chunk.check, chunk,
                                         purpose="check_first", stage="chunks",
                                         new=True, why=why), state
                return self._teach(target, state, chunk), state
            if record.status == "taught":
                # Its examples went with its teaching: what follows is its check.
                if chunk.check is not None:
                    return self._instance_first(
                        target, state, chunk.check, chunk, stage="chunks",
                    ) or self._ask_check(target, state, chunk.check, chunk, purpose="check",
                                         stage="chunks",
                                         new=state.check(chunk.check.id) is not None), state
                if (
                    chunk.checked_by and state.check(chunk.checked_by) is None
                    and question_by_id(target, chunk.checked_by) is not None
                ):
                    return self._ask_document(target, state, chunk.checked_by,
                                              stage="chunks"), state
                if self._guides(target, chunk) and _guide_ref(chunk) not in state.delivered:
                    # Taught in depth, and nothing asks on it: its guided go, with them.
                    return self._guide(target, state, chunk), state
            for question in self.checks.placed(target, chunk.id):
                if state.check(question.id) is None:
                    return self._ask_document(target, state, question.id,
                                              stage="chunks"), state
        return None, state

    def _entry_applies(self, target: TargetView, state: TargetState, prefs: Prefs) -> bool:
        """Whether the target opens on its target check rather than on its chunks: never
        a guess before teaching unless the learner has shown or claimed it, or the policy
        opens every target so (``when_item``)."""
        return bool(self._entry_why(target, state, prefs))

    def _entry_why(self, target: TargetView, state: TargetState, prefs: Prefs) -> str:
        """Why the target opens on its target check (``WHY_FIRST``), or "" when it opens
        on its chunks."""
        if self._teach_first_on(state, prefs):
            return ""
        use = self.config.entry_check
        if use == "off":
            return ""
        claimed = target.id in prefs.claimed_known or state.claimed()
        check = target.target_check
        shown = check is not None and bool(check.criteria) and all(
            criterion.id in state.met for criterion in check.criteria
        )
        needs = set(target.needs)
        reasons = (
            ("claimed", claimed),
            ("shown", shown and use != "when_claimed"),
            ("needs", bool(needs and needs <= prefs.mastered) and use != "when_claimed"),
        )
        why = next((name for name, holds in reasons if holds), "")
        return why or ("every" if use == "when_item" else "")

    def _checks_first(self, target: TargetView, chunk: ChunkView, record: ChunkRecord,
                      state: TargetState, prefs: Prefs, teach_first: bool) -> bool:
        """A chunk is checked before it is taught when the learner showed part of it or
        claimed it, or claimed the whole target and no target check was asked of it."""
        if teach_first or chunk.check is None or state.check(chunk.check.id) is not None:
            return False
        if record.met or record.claimed():
            return True
        check = target.target_check
        return target.id in prefs.claimed_known and (
            check is None or state.check(check.id) is None
        )

    @staticmethod
    def _case_first(chunk: ChunkView, state: TargetState, teach_first: bool) -> bool:
        """A chunk opens on its check's case, before any teaching, only when the document
        expressly sets that check to be tried first (``tried_first``): the learner tries
        the case and the teaching follows from what they find. Every other chunk is taught
        first and asked after (owner, 12 Nov 2026; TCY #4: asked on a case before any
        teaching, learners were put on the spot). Not when they asked to be taught first,
        and not a check asked already."""
        check = chunk.check
        return (
            not teach_first and check is not None and has_case(check) and tried_first(check)
            and state.check(check.id) is None
        )

    def _guides(self, target: TargetView, chunk: ChunkView) -> bool:
        """Whether a taught chunk is followed by its guided go (``ChecksPolicy.guides``)."""
        return self.checks.guides(target, chunk)

    @staticmethod
    def _teach_first_on(state: TargetState, prefs: Prefs) -> bool:
        return prefs.teach_first or state.flagged("teach_first")

    # -- deliveries --------------------------------------------------------------------------

    def _delivered(self, target: TargetView, state: TargetState, ref: str, clock: Clock,
                   prefs: Prefs) -> Move:
        if not state.pending or ref != state.pending:
            # A late or repeated receipt changes nothing.
            return self._current(target, state, clock, prefs)
        state = replace(state, pending="", delivered=(*state.delivered, ref))
        chunk = chunk_by_id(target, ref)
        if chunk is not None:
            record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            if record.status == "unseen":
                state = state.with_chunk(replace(record, status="taught"))
            # Its examples went up and were talked through with its teaching.
            state = _with_examples(state, chunk)
        return self._advance(target, state, clock, prefs)

    def _teach(self, target: TargetView, state: TargetState, chunk: ChunkView) -> Move:
        state = replace(state, stage="chunks", chunk_id=chunk.id, check_id="", pending=chunk.id)
        inputs = {**self._base(target), **_teaching(chunk, state)}
        return Move("chunks", None, "explain", inputs, state, ref=chunk.id)

    def _guide(self, target: TargetView, state: TargetState, chunk: ChunkView) -> Move:
        """The guided go after ``chunk``, taught in depth with nothing to check: the tutor
        works through it with the learner, who finishes its example or reacts to it.
        Ungraded and never counted; its receipt (``Evidence.delivered`` of its ref) once
        their go is met leads to the next chunk. Never a quiz, a yes or no, or a second
        question."""
        ref = _guide_ref(chunk)
        state = replace(state, stage="chunks", chunk_id=chunk.id, check_id="", pending=ref)
        inputs = {
            **self._base(target), "chunkId": chunk.id,
            "guide": {
                "chunk": chunk.id,
                "points": [point.text for point in chunk.points],
                "material": chunk.material.text,
                "examples": [_example_inputs(example) for example in chunk.examples],
            },
        }
        return Move("chunks", None, "guide", inputs, state, ref=ref)

    def _show(self, target: TargetView, state: TargetState, chunk: ChunkView | None,
              example: ExampleView, *, stage: str = "chunks") -> Move:
        """Show one instance. ``chunk`` is the chunk the target is at (None at entry or
        mastery, before or after the chunks)."""
        state = replace(state, stage=stage, chunk_id=chunk.id if chunk is not None else "",
                        check_id="", pending=example.id)
        material = chunk.material.text if chunk is not None else target_material(target)
        inputs = {**self._base(target), "example": _example_inputs(example),
                  "chunkId": state.chunk_id, "material": material}
        return Move(stage, None, "example", inputs, state, ref=example.id)

    def _instance_first(self, target: TargetView, state: TargetState, check: CheckView,
                        chunk: ChunkView | None, *, stage: str) -> Move | None:
        """The instance a check is built on goes up before the check, when it is one of
        this target's and was not shown yet (its chunk was credited, or the check comes
        before teaching). One an earlier target showed is the engine's to keep in view."""
        used = example_by_id(target, check.uses)
        if used is None or used.id in state.delivered:
            return None
        return self._show(target, state, chunk, used, stage=stage)

    def _redeliver(self, target: TargetView, state: TargetState) -> Move:
        chunk = chunk_by_id(target, state.pending)
        if chunk is not None:
            return self._teach(target, state, chunk)
        guided = _guided_chunk(target, state.pending)
        if guided is not None:
            return self._guide(target, state, guided)
        example = example_by_id(target, state.pending)
        if example is None:
            raise ValueError(f"the pending delivery is not the target's: {state.pending}")
        return self._show(target, state, chunk_by_id(target, state.chunk_id), example,
                          stage=state.stage)

    # -- asking --------------------------------------------------------------------------------

    def _ask_check(self, target: TargetView, state: TargetState, check: CheckView,
                   chunk: ChunkView | None, *, purpose: str, stage: str, new: bool,
                   why: str = "") -> Move:
        """Open a check written live. ``new``: a new asking of a check asked before (after
        its chunk was taught, a retrieval), whose help starts
        again; otherwise the first asking, or the ladder's fresh check after a shown
        answer, which is the same asking on another case. ``why``: why a check asked
        before its teaching comes first (``WHY_FIRST``)."""
        record = state.check(check.id)
        if record is None:
            record = CheckRecord(check.id)
        elif new:
            # A new asking: its help starts again, and what earlier askings met is kept as
            # theirs, still met (``CheckRecord.earlier``).
            record = replace(record, help=(), misses=(), asked=record.asked + 1, met=(),
                             earlier=_merge(record.earlier, record.met))
        else:
            record = replace(record, asked=record.asked + 1)
        state = state.with_check(record)
        if chunk is not None:
            chunk_record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            state = state.with_chunk(replace(chunk_record, status="checking", rung=record.rung))
        state = replace(state, stage=stage, check_id=check.id,
                        chunk_id=chunk.id if chunk is not None else "", pending="")
        inputs = {**self._base(target), **self._check_inputs(target, state, check, chunk,
                                                             purpose)}
        if why and purpose in ("entry", "check_first"):
            inputs["why"] = why
        return Move(stage, check.id, "ask", inputs, state, rung=record.rung)

    def _ask_document(self, target: TargetView, state: TargetState, ident: str, *,
                      stage: str) -> Move:
        """Open the document's own question, or one of its tasks, asked once."""
        state = state.with_check(state.check(ident) or CheckRecord(ident))
        checks = checked_chunk(target, ident)
        if checks is not None:
            # The document's question is this chunk's check.
            record = state.chunk(checks.id) or ChunkRecord(checks.id)
            state = state.with_chunk(replace(record, status="checking"))
        chunk = chunk_of(target, ident)
        state = replace(state, stage=stage, check_id=ident,
                        chunk_id=chunk.id if chunk is not None else "", pending="")
        inputs = {**self._base(target), **self._asking_inputs(target, state, ident)}
        return Move(stage, ident, "ask", inputs, state)

    def _asking_inputs(self, target: TargetView, state: TargetState,
                       ident: str) -> dict[str, Any]:
        """What a card needs to ask the open check ``ident``; never a key."""
        check = check_by_id(target, ident)
        if check is not None:
            return self._check_inputs(target, state, check, chunk_of(target, ident),
                                      self._purpose(target, state, ident))
        question = question_by_id(target, ident)
        chunk = chunk_of(target, ident)
        if question is not None:
            return {
                "question": question.prompt, "document": True, "questionId": question.id,
                "media": list(question.media), "graded": question_graded(question),
                "chunkId": chunk.id if chunk is not None else "", "purpose": "question",
            }
        if task_by_id(target, ident) is not None:
            return {"task": ident, "document": True, "purpose": "task"}
        raise ValueError(f"the open check is not the target's: {ident}")

    def _check_inputs(self, target: TargetView, state: TargetState, check: CheckView,
                      chunk: ChunkView | None, purpose: str) -> dict[str, Any]:
        """A check written live: its intent and criteria, the material it may draw on, the
        instance it is built on, whether it was asked before (``retry``: ask it in a new
        way, on another case) and the target it comes back to at retrieval."""
        record = state.check(check.id)
        used = example_by_id(target, check.uses) if check.uses != USES_LEARNER else None
        return {
            "check": {
                "id": check.id, "intent": check.intent, "kind": check.kind,
                "criteria": [{"id": c.id, "says": c.says} for c in check.criteria],
                "uses": check.uses,
            },
            "material": chunk.material.text if chunk is not None else target_material(target),
            "example": _example_inputs(used) if used is not None else None,
            "retry": record is not None and record.asked > 1,
            "retrieval_of": target.display_title if purpose == "retrieval" else "",
            "chunkId": chunk.id if chunk is not None else "",
            "purpose": purpose,
        }

    def _purpose(self, target: TargetView, state: TargetState, ident: str) -> str:
        """Why the open check ``ident`` is asked."""
        check = check_by_id(target, ident)
        if check is None:
            return "task" if task_by_id(target, ident) is not None else "question"
        if state.stage == "retrieval":
            return "retrieval"
        if state.stage == "entry":
            return "entry"
        chunk = chunk_of(target, ident)
        if chunk is None:
            return "mastery"
        return "check" if chunk.id in state.delivered else "check_first"

    # -- answers ---------------------------------------------------------------------------------

    def _answered(self, target: TargetView, state: TargetState, ident: str,
                  assessment: Assessment, clock: Clock, prefs: Prefs) -> Move:
        if state.done or not state.check_id or ident != state.check_id:
            raise ValueError(f"an answer to a check that is not open: {ident}")
        if task_by_id(target, ident) is not None:
            raise ValueError(f"a task's outcome is reported with Evidence.task: {ident}")
        check = check_by_id(target, ident)
        question = question_by_id(target, ident)
        record = state.check(ident)
        if (check is None and question is None) or record is None:
            raise ValueError(f"the open check is not the target's: {ident}")
        if assessment.verdict not in VERDICTS:
            assessment = _uncertain(assessment.intent)
        graded = question_graded(question) if question is not None else True
        settled = FeedbackPolicy.settle(assessment, graded=graded, helped=bool(record.help))
        if settled is not None and settled.action == "clarify":
            # A question or an unreadable answer spends nothing; the check stays open.
            inputs = {**self._base(target), **self._asking_inputs(target, state, ident),
                      "feedback": _feedback_inputs(assessment)}
            return Move(state.stage, ident, "clarify", inputs, state, settled, rung=record.rung)
        if settled is not None and settled.action == "acknowledge":
            # The document's question with no key: heard and acknowledged, never evidence.
            state = replace(state.with_check(replace(record, result=best(record.result,
                                                                          "answered"))),
                            check_id="")
            chunk = checked_chunk(target, ident)
            if chunk is not None:
                # It checked a chunk: the chunk was taught, and nothing decides it.
                chunk_record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
                state = state.with_chunk(replace(chunk_record, status="taught",
                                                 result="answered"))
            then = self._advance(target, state, clock, prefs)
            return self._respond(target, settled, assessment, then, "acknowledge")
        purpose = self._purpose(target, state, ident)
        # What this answer met is kept with the asking: met, it stays met for the answers
        # after it on this check (``assessment.with_met_before``).
        own = _met(check, assessment) if check is not None else assessment.met_criteria
        record = replace(record, attempts=record.attempts + 1, met=_merge(record.met, own))
        if purpose == "retrieval":
            assert check is not None
            return self._retrieval_answer(target, state, check, record, assessment)
        if purpose in ("entry", "check_first"):
            assert check is not None
            return self._first_answer(target, state, check, record, assessment, purpose,
                                      clock, prefs)
        if assessment.verdict == "correct":
            return self._right(target, state, ident, check, record, assessment, settled,
                               clock, prefs)
        return self._miss(target, state, ident, check, record, assessment, clock, prefs)

    def _first_answer(self, target: TargetView, state: TargetState, check: CheckView,
                      record: CheckRecord, assessment: Assessment, purpose: str,
                      clock: Clock, prefs: Prefs) -> Move:
        """A check asked before teaching decides where teaching starts. Right with no
        help: the target is expert (entry) or the chunk passed (check first), and the
        teaching is passed over. Anything else at entry is acknowledged and the chunks are
        taught; the criteria it met are kept. Anything else on a chunk's check (the
        document set it to be tried first, or they claimed or showed part of it) is met by
        a response that teaches the chunk from their answer (``card_inputs["teach"]``):
        what they found is confirmed, the rest taught, its examples with it, the chunk is
        shown and the lesson goes on; the check is never asked again. Every response says
        the check was asked before the teaching (``card_inputs["first"]``): its card meets
        the answer as that, never as an answer to something taught."""
        chunk = chunk_of(target, check.id) if purpose == "check_first" else None
        unaided = assessment.verdict == "correct" and not record.help
        met = _met(check, assessment)
        if unaided:
            record = replace(record, result=best(record.result, "independent"))
        state = replace(state.with_check(record), check_id="")
        diagnosis = (
            self.remediation.classify(assessment, target)
            if assessment.verdict in ("partial", "incorrect") else None
        )
        decision = TeachingDecision("acknowledge", assessment.verdict, False, True, "unassessed")
        if chunk is None:
            state = replace(state, met=_merge(state.met, met))
            state = state.with_flags("expert") if unaided else state
            state = replace(state, stage="chunks")
        elif not unaided:
            # Taught from their answer, in the response: the chunk and its examples are
            # delivered with it, and the check closes shown.
            teach = _teaching(chunk, state)
            chunk_record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            chunk_record = replace(
                chunk_record, met=_merge(chunk_record.met, met),
                attempts=chunk_record.attempts + 1, status="taught",
            )
            taught = _with_examples(
                replace(state.with_chunk(chunk_record), stage="chunks", chunk_id=chunk.id,
                        delivered=(*state.delivered, chunk.id)),
                chunk,
            )
            shown = taught.with_check(replace(record, result=best(record.result, "shown")))
            shown = shown.with_chunk(replace(chunk_record, status="shown", result="shown"))
            then = self._advance(target, shown, clock, prefs)
            return self._respond(target, decision, assessment, then, "acknowledge",
                                 diagnosis=diagnosis, first=True, teach=teach)
        else:
            chunk_record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            chunk_record = replace(
                chunk_record, met=_merge(chunk_record.met, met),
                attempts=chunk_record.attempts + 1, status="passed", result="independent",
            )
            state = state.with_chunk(chunk_record)
        then = self._advance(target, state, clock, prefs)
        if unaided:
            settled = FeedbackPolicy.settle(assessment, graded=True, helped=False)
            assert settled is not None
            return self._respond(target, settled, assessment, then, "advance",
                                 recast=FeedbackPolicy.recast(assessment, target.focus),
                                 first=True)
        return self._respond(target, decision, assessment, then, "acknowledge",
                             diagnosis=diagnosis, first=True)

    def _right(self, target: TargetView, state: TargetState, ident: str,
               check: CheckView | None, record: CheckRecord, assessment: Assessment,
               settled: TeachingDecision | None, clock: Clock, prefs: Prefs) -> Move:
        """A right answer: independent with no help on this asking, else assisted. An
        answer right only with what an earlier asking met is assisted: that asking may have
        had help, and this one did not show it all. The lesson goes on either way: the
        deciding check answered right with help ends the target assisted, and its unaided
        chance is the retrieval later in the lesson. Asked again at once, on the one case
        its check has, its answer could only say again what was just said and called right
        (live, 5 Nov 2026, session c9c94fa7, ledger 14.1: "That is all four answers", then
        "some of what is in it you have not told me yet. Look at it again")."""
        assert settled is not None
        leaned = bool(set(assessment.carried) - set(record.met))
        result = self.mastery.result(helped=bool(record.help) or leaned)
        record = replace(record, result=best(record.result, result))
        state = replace(state.with_check(record), check_id="")
        state = self._chunk_answered(target, state, ident, assessment, record,
                                     "passed" if result == "independent" else "assisted",
                                     result)
        decision = replace(settled, result=result)
        then = self._advance(target, state, clock, prefs)
        return self._respond(target, decision, assessment, then, "advance",
                             recast=FeedbackPolicy.recast(assessment, target.focus))

    def _miss(self, target: TargetView, state: TargetState, ident: str,
              check: CheckView | None, record: CheckRecord, assessment: Assessment,
              clock: Clock, prefs: Prefs) -> Move:
        """A miss is met once and the lesson goes on (``RemediationPolicy.respond``): an
        answer in the right direction is completed and the check closes assisted; a wrong
        one, a wrong idea or none is set right, the idea taught from the chunk, and the
        check closes shown. An answer off the point has the same check put once in fresh
        words, which spends nothing. No check is asked again for a better answer (owner,
        12 Nov 2026; TCY #7: the tutor repeated a question until it heard the expected
        answer)."""
        diagnosis = self.remediation.classify(assessment, target)
        response = self.remediation.respond(record, diagnosis)
        record = replace(record, misses=(*record.misses, diagnosis.miss))
        state = self._chunk_met(target, state, ident, assessment)
        decision = FeedbackPolicy.miss(assessment, response.action)
        if response.again:
            # The same check, in fresh words: it may have been misheard.
            state = state.with_check(record)
            inputs = {
                **self._base(target), **self._asking_inputs(target, state, ident),
                "freshWords": True, "feedback": _feedback_inputs(assessment, diagnosis),
            }
            return Move(state.stage, ident, response.action, inputs, state, decision,
                        rung=record.rung)
        record = replace(record, help=(*record.help, response.action),
                         result=best(record.result, response.result))
        state = replace(state.with_check(record), check_id="",
                        remediation=(*state.remediation, response.charge))
        state = self._chunk_answered(target, state, ident, assessment, record,
                                     response.result, response.result)
        then = self._advance(target, state, clock, prefs)
        return self._respond(target, decision, assessment, then, response.action,
                             diagnosis=diagnosis, answer=self._answer(target, ident, assessment),
                             rung=record.rung, remedy=self._remedy(target, ident, diagnosis))

    def _retrieval_answer(self, target: TargetView, state: TargetState, check: CheckView,
                          record: CheckRecord, assessment: Assessment) -> Move:
        """An earlier target asked again: right with no help, it is mastered; a miss is met
        once as any miss is (completed, or set right and taught; rephrased once when off
        the point) and the lesson goes on. It never makes the target less than it was."""
        if assessment.verdict == "correct":
            settled = FeedbackPolicy.settle(assessment, graded=True, helped=bool(record.help))
            assert settled is not None
            result = self.mastery.result(helped=bool(record.help))
            record = replace(record, result=best(record.result, result))
            state = self.mastery.after_retrieval(state.with_check(record), check.id, result,
                                                 unaided=not record.help)
            done = Move("done", None, "close", self._base(target), state)
            return self._respond(target, replace(settled, result=result), assessment, done,
                                 "advance", recast=FeedbackPolicy.recast(assessment, target.focus))
        diagnosis = self.remediation.classify(assessment, target)
        response = self.remediation.respond(record, diagnosis)
        record = replace(record, misses=(*record.misses, diagnosis.miss))
        decision = FeedbackPolicy.miss(assessment, response.action)
        if response.again:
            state = state.with_check(record)
            inputs = {
                **self._base(target), **self._asking_inputs(target, state, check.id),
                "freshWords": True, "feedback": _feedback_inputs(assessment, diagnosis),
            }
            return Move("retrieval", check.id, response.action, inputs, state, decision,
                        rung=record.rung)
        record = replace(record, help=(*record.help, response.action),
                         result=best(record.result, response.result))
        state = self.mastery.after_retrieval(state.with_check(record), check.id,
                                             response.result, unaided=False)
        done = Move("done", None, "close", self._base(target), state)
        return self._respond(target, decision, assessment, done, response.action,
                             diagnosis=diagnosis, answer=self._answer(target, check.id, assessment),
                             rung=record.rung, remedy=self._remedy(target, check.id, diagnosis))

    def _task_done(self, target: TargetView, state: TargetState, task_id: str, result: str,
                   clock: Clock, prefs: Prefs) -> Move:
        """A task the policy asked is over: its outcome is its check's result, and the
        target goes on. The task's own hints and shown answer were its help."""
        if state.done or state.check_id != task_id or task_by_id(target, task_id) is None:
            raise ValueError(f"the outcome of a task that is not open: {task_id}")
        record = state.check(task_id) or CheckRecord(task_id)
        record = replace(record, attempts=max(1, record.attempts),
                         result=best(record.result, result))
        state = replace(state.with_check(record), check_id="")
        return self._advance(target, state, clock, prefs)

    # -- chunk evidence ----------------------------------------------------------------------------

    def _chunk_met(self, target: TargetView, state: TargetState, ident: str,
                   assessment: Assessment) -> TargetState:
        """The criteria an answer met, kept with the chunk the check belongs to (criteria
        met across answers to one check accumulate), or with the target check."""
        check = check_by_id(target, ident)
        if check is None:
            return state
        met = _met(check, assessment)
        chunk = checked_chunk(target, ident)
        if chunk is None:
            return replace(state, met=_merge(state.met, met))
        record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
        return state.with_chunk(replace(record, met=_merge(record.met, met),
                                        attempts=record.attempts + 1))

    def _chunk_rung(self, target: TargetView, state: TargetState, ident: str,
                    check: CheckRecord) -> TargetState:
        chunk = checked_chunk(target, ident)
        if chunk is None:
            return state
        record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
        return state.with_chunk(replace(record, rung=check.rung))

    def _chunk_answered(self, target: TargetView, state: TargetState, ident: str,
                        assessment: Assessment, check: CheckRecord, status: str,
                        result: str) -> TargetState:
        """A chunk's check (its own, or the document's question that checks it) is
        decided: the chunk is passed, assisted or shown with it."""
        if assessment.verdict == "correct":
            state = self._chunk_met(target, state, ident, assessment)
        chunk = checked_chunk(target, ident)
        if chunk is None:
            return state
        record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
        return state.with_chunk(replace(record, status=status, result=result,
                                        rung=check.rung))

    # -- learner choices -----------------------------------------------------------------------

    def _teach_first(self, target: TargetView, state: TargetState, clock: Clock,
                     prefs: Prefs) -> Move:
        """Teach before asking: a check open before its teaching (the target check at
        entry, a chunk's check asked first) is set aside unanswered, and the teaching
        starts; nothing is checked before it is taught from now on."""
        if state.done:
            return self._current(target, state, clock, prefs)
        state = state.with_flags("teach_first")
        if state.check_id:
            purpose = self._purpose(target, state, state.check_id)
            if purpose == "entry":
                state = replace(state, check_id="", stage="chunks")
                return self._advance(target, state, clock, prefs)
            if purpose == "check_first":
                chunk = chunk_of(target, state.check_id)
                assert chunk is not None
                record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
                state = replace(state.with_chunk(replace(record, status="unseen")),
                                check_id="")
                return self._advance(target, state, clock, prefs)
        return self._current(target, state, clock, prefs)

    def _quiz(self, target: TargetView, state: TargetState, clock: Clock,
              prefs: Prefs) -> Move:
        """They asked to be quizzed on the idea they are on: the check of the chunk the
        target is at is asked now, before whatever of that chunk was still to be taught or
        shown, and the move says so (``card_inputs["quiz"]``). Not yet taught, it is asked
        as a check first (right with no help, the chunk is passed; anything else is
        acknowledged and taught); taught, its answer meets the hint ladder as any. A chunk
        the document's question checks has that question asked. Past the chunks, the next
        asking from where the target is (the document's question, a task, the target
        check). With nothing to ask (a check already open, a chunk with no check, its
        check decided, the target done) the move at the current position is returned
        without ``quiz``, and the engine looks for the practice elsewhere."""
        if state.done or state.check_id:
            return self._current(target, state, clock, prefs)
        if state.stage in ("entry", "chunks"):
            chunk = _chunk_at(target, state)
            if chunk is not None and brief(chunk):
                # A brief chunk is said in passing with the chunk it leads to: that one is
                # the idea they are on.
                chunk = next((
                    later for later in target.chunks[target.chunks.index(chunk):]
                    if not brief(later)
                    and not (state.chunk(later.id) or ChunkRecord(later.id)).settled
                ), chunk)
            if chunk is None:
                return self._current(target, state, clock, prefs)
            # What of the chunk was still to be delivered waits: the check comes first.
            here = replace(state, stage="chunks", chunk_id=chunk.id, pending="")
            check = chunk.check
            if check is not None and not _decided(here, check.id):
                purpose = "check" if chunk.id in here.delivered else "check_first"
                return _quizzed(self._ask_check(
                    target, here, check, chunk, purpose=purpose, stage="chunks",
                    new=here.check(check.id) is not None, why="quiz",
                ))
            if (
                chunk.checked_by and here.check(chunk.checked_by) is None
                and question_by_id(target, chunk.checked_by) is not None
            ):
                return _quizzed(self._ask_document(target, here, chunk.checked_by,
                                                   stage="chunks"))
            return self._current(target, state, clock, prefs)
        move = self._advance(target, replace(state, pending=""), clock, prefs)
        if move.action in ("ask", "example") and not move.closes:
            return _quizzed(move)
        return self._current(target, state, clock, prefs)

    def _skip(self, target: TargetView, state: TargetState, clock: Clock,
              prefs: Prefs) -> Move:
        """The learner moved on from the check on the floor: it closes ``skipped`` (its
        chunk too, when it is the chunk's check) and is never asked again, here or as a
        retrieval; the target goes on from there. At entry, at retrieval, or with nothing
        open, the target is put aside (``_move_on``)."""
        ident = state.check_id
        if not ident or state.stage in ("entry", "retrieval"):
            return self._move_on(target, state, clock)
        record = state.check(ident) or CheckRecord(ident)
        record = replace(record, result=best(record.result, "skipped"))
        state = replace(state.with_check(record), check_id="")
        chunk = checked_chunk(target, ident)
        if chunk is not None:
            chunk_record = state.chunk(chunk.id) or ChunkRecord(chunk.id)
            if not chunk_record.settled:
                state = state.with_chunk(replace(chunk_record, status="skipped",
                                                 result="skipped"))
        return self._advance(target, state, clock, prefs)

    def _move_on(self, target: TargetView, state: TargetState, clock: Clock) -> Move:
        """The learner put the target aside. At retrieval the target is left as it was."""
        if state.stage == "retrieval":
            state = replace(state, stage="done", check_id="", chunk_id="", pending="",
                            retrievals=(*state.retrievals, "skipped"))
            return Move("done", None, "close", self._base(target), state)
        return self._close(target, state, "moved_on", clock)

    def _close(self, target: TargetView, state: TargetState, reason: str,
               clock: Clock) -> Move:
        closed = self.mastery.close(target, state, reason=reason, at=clock.elapsed)
        return Move("done", None, "close", self._base(target), closed)

    # -- card inputs ------------------------------------------------------------------------------

    @staticmethod
    def _base(target: TargetView) -> dict[str, Any]:
        return {
            "targetId": target.id, "capability": target.capability,
            "displayTitle": target.display_title, "focus": target.focus,
        }

    @staticmethod
    def _remedy(target: TargetView, ident: str, diagnosis: Diagnosis) -> dict[str, Any]:
        """What a response to a miss teaches from (``card_inputs["remedy"]``): the points
        of the chunk the check is on and its second angle (none for a check of the whole
        target), and the wrong idea it showed with the blocks that settle it, when it is
        one the target names. The words are the tutor's, from the material."""
        chunk = chunk_of(target, ident)
        misconception = diagnosis.misconception
        return {
            "miss": diagnosis.miss,
            "points": [point.text for point in chunk.points] if chunk is not None else [],
            "altAngle": chunk.alt_angle if chunk is not None else "",
            "misconception": None if misconception is None else {
                "id": misconception.id, "wrongIdea": misconception.wrong_idea,
                "cites": list(misconception.cites),
            },
        }

    @staticmethod
    def _answer(target: TargetView, ident: str, assessment: Assessment) -> dict[str, Any]:
        """The answer a ``correct`` move shows: the document's key for its own question;
        for a check written live, which has no written answer, what a right answer shows
        (its criteria, those still missing named) and the material it comes from."""
        question = question_by_id(target, ident)
        if question is not None:
            key = question.key
            return {
                "expected": key.expected if key is not None else "",
                "accept": list(key.accept) if key is not None else [],
                "cites": list(key.cites) if key is not None else [],
            }
        check = check_by_id(target, ident)
        chunk = chunk_of(target, ident)
        return {
            "criteria": [{"id": c.id, "says": c.says} for c in check.criteria]
            if check is not None else [],
            "missing": list(assessment.missing_criteria),
            "material": chunk.material.text if chunk is not None else target_material(target),
        }

    def _respond(self, target: TargetView, decision: TeachingDecision, assessment: Assessment,
                 then: Move, action: str, *, diagnosis: Diagnosis | None = None,
                 answer: Mapping[str, Any] | None = None, recast: str = "",
                 first: bool = False, rung: int | None = None,
                 teach: Mapping[str, Any] | None = None,
                 remedy: Mapping[str, Any] | None = None) -> Move:
        """A response to an answer followed, in the same turn, by ``then``. ``teach``: the
        chunk the response teaches from their answer (a first try that missed it).
        ``remedy``: what a response to a miss teaches from (``_remedy``)."""
        base = self._base(target)
        inputs: dict[str, Any] = {
            **base, "feedback": _feedback_inputs(assessment, diagnosis, recast=recast),
        }
        if answer is not None:
            inputs["answer"] = dict(answer)
        if first:
            # Asked before teaching: right with no help, the teaching is passed over;
            # anything else is met as a first try, and the teaching follows from it.
            inputs["first"] = True
        if teach is not None:
            inputs["teach"] = dict(teach)
        if remedy is not None:
            inputs["remedy"] = dict(remedy)
        inputs["next"] = {
            "action": then.action, "stage": then.stage, "checkId": then.check_id,
            "ref": then.ref,
            **{key: value for key, value in then.card_inputs.items() if key not in base},
        }
        return Move(then.stage, then.check_id, action, inputs, then.state, decision, then.ref,
                    rung=then.rung if rung is None else rung)


def _chunk_at(target: TargetView, state: TargetState) -> ChunkView | None:
    """The chunk the target is at: the one its state names while that is not through,
    else the first chunk in order that is not through; None past them all."""
    named = chunk_by_id(target, state.chunk_id) if state.chunk_id else None
    if named is not None and not (state.chunk(named.id) or ChunkRecord(named.id)).settled:
        return named
    return next(
        (chunk for chunk in target.chunks
         if not (state.chunk(chunk.id) or ChunkRecord(chunk.id)).settled),
        None,
    )


def _guide_ref(chunk: ChunkView) -> str:
    """The ref of ``chunk``'s guided go (``GUIDE_SUFFIX``)."""
    return f"{chunk.id}{GUIDE_SUFFIX}"


def _guided_chunk(target: TargetView, ref: str) -> ChunkView | None:
    """The chunk whose guided go ``ref`` names, else None."""
    if not ref.endswith(GUIDE_SUFFIX):
        return None
    return chunk_by_id(target, ref[: -len(GUIDE_SUFFIX)])


def _decided(state: TargetState, check_id: str) -> bool:
    """Whether a check already has a graded result (independent, assisted or shown)."""
    record = state.check(check_id)
    return record is not None and record.result in GRADED_RESULTS


def _quizzed(move: Move) -> Move:
    """``move`` marked as the asking a request to be quizzed found."""
    return replace(move, card_inputs={**move.card_inputs, QUIZ: True})


def _credited(met: tuple[str, ...], kept: tuple[Credit, ...],
              credit: Credit) -> tuple[tuple[str, ...], tuple[Credit, ...]]:
    """``met`` and ``kept`` with one credit applied, idempotently."""
    if credit.criterion_id in met:
        return met, kept
    if credit.kind == "shown":
        return (*met, credit.criterion_id), (*kept, credit)
    if any(c.criterion_id == credit.criterion_id and c.kind == credit.kind for c in kept):
        return met, kept
    return met, (*kept, credit)


def _met(check: CheckView, assessment: Assessment) -> tuple[str, ...]:
    """The criteria of ``check`` an assessment says were met."""
    ids = {criterion.id for criterion in check.criteria}
    return tuple(name for name in assessment.met_criteria if name in ids)


def _merge(have: tuple[str, ...], more: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*have, *more)))


def _example_inputs(example: ExampleView) -> dict[str, Any]:
    return {
        "id": example.id, "kind": example.kind, "text": example.text,
        "media": list(example.media), "cites": list(example.cites), "use": example.use,
    }


def _teaching(chunk: ChunkView, state: TargetState) -> dict[str, Any]:
    """What a card needs to teach ``chunk``: its points with their notes, its second angle,
    its material, its examples (shown and talked through with the teaching), and what the
    learner already showed of it (built on, never taught as new)."""
    record = state.chunk(chunk.id)
    shown = [credit for credit in record.credits if credit.kind == "shown"] if record else []
    says = {c.id: c.says for c in chunk.check.criteria} if chunk.check is not None else {}
    return {
        "chunk": {
            "id": chunk.id,
            "points": [
                {"id": point.id, "text": point.text, "cites": list(point.cites),
                 "board": list(point.board)}
                for point in chunk.points
            ],
            "altAngle": chunk.alt_angle,
            "material": chunk.material.text,
            "checked": chunk.check is not None or bool(chunk.checked_by),
            "examples": [_example_inputs(example) for example in chunk.examples],
        },
        # What they already showed of it: the card builds on it, never teaches it new.
        "shown": [
            {"criterion": credit.criterion_id, "says": says.get(credit.criterion_id, ""),
             "quote": credit.quote}
            for credit in shown
        ],
    }


def _with_examples(state: TargetState, chunk: ChunkView) -> TargetState:
    """``state`` with ``chunk``'s examples delivered: they go up with its teaching."""
    owed = tuple(e.id for e in chunk.examples if e.id not in state.delivered)
    return replace(state, delivered=(*state.delivered, *owed)) if owed else state


def _feedback_inputs(assessment: Assessment, diagnosis: Diagnosis | None = None, *,
                     recast: str = "") -> dict[str, Any]:
    return {
        "verdict": assessment.verdict, "reason": assessment.reason,
        "intent": assessment.intent,
        "missClass": diagnosis.miss if diagnosis is not None else "",
        "met": list(assessment.met_criteria), "missing": list(assessment.missing_criteria),
        "misconception": (
            diagnosis.misconception.id
            if diagnosis is not None and diagnosis.misconception is not None
            else assessment.misconception
        ),
        "evidence": assessment.evidence, "learnerQuestion": assessment.learner_question,
        "good": assessment.good, "fix": assessment.fix, "recast": recast,
    }
