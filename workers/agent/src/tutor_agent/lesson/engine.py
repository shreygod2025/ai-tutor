"""The Lesson Engine: which learning target comes next and where the learner is in it.

A compiled lesson (Blueprint v3) is a list of learning targets in teaching order. The
Lesson Engine holds the position, ``(target, stage, check)``, and moves it; the
Pedagogical Engine (``lesson.pedagogy``, ``TeachingPolicy.next_move``) decides how the
target at that position is taught from its state and the learner's evidence; the model
expresses the one move it is given. Each target runs, as Viji's loop has it:

    ENTRY        the target check, asked first only when the learner claimed or showed
                 the target. Right with no help and the policy passes over the chunks to
                 practice and mastery (expertise reversal).
    CHUNKS       each chunk in turn, taught first: its points (the target's bridge on
                 its first move), its examples shown and talked through, then its check
                 asked, on its case when it has one, written live by the tutor from the
                 check's intent, criteria and material, and open as the learner heard it.
                 A teaching move asks nothing itself: the check the policy puts next is
                 asked in the same turn. A chunk taught in depth that nothing asks on ends
                 its turn on its guided go (the policy's ``guide``): the learner finishes
                 its example or reacts to it, their words are met, never graded, and the
                 next chunk follows. A chunk the learner already showed is not taught; one
                 they claimed is checked first; only a check the document sets to be tried
                 first is asked before its teaching.
    PRACTICE     the document's own practice questions, word for word, then its tasks.
    MASTERY      the document's mastery questions, then the target check, unaided.
    → a miss is met once and the lesson goes on (an answer in the right direction
      completed, any other set right and its idea taught; an answer off the point put once
      in fresh words); no question is asked again for a better answer. A target ends
      mastered, assisted, shown, taught or skipped, flagged when it is to come back. An
      earlier target's check comes back later (retrieval), once.
    → RECAP when the targets are done, or when only the recap's time is left before the
      session's safety stop (``pace.recapReserveSeconds``). A move the LEARNER asked for
      that would reach the recap is the END OFFER instead.

What the learner shows or claims in any turn credits a criterion (``credit``), which the
policy reads. A check's answer is judged against its criteria and its material, whole:
every word said to it since it opened (``assessment_context``).

The document's tasks (ADR-048) run inside the target that owns them, as its practice, by
the task runner below. Its worked example is demonstrated, never attempted: its stimulus
goes up, then its model answer whole, and the tutor walks through it with why it works;
it is tried first only when the document sets it so (``try_first``). The learner steers:
stop, restart, next, quiz, goto, and the learner's choices for the target on the floor
(teach it first, move on from the check on the floor or put the target aside, show the
material's own words). What the learner meant is the model's reading
(INTENT) and so is its verdict on their answer; code acts on both and overrides neither.

Delivery (what was heard), assessment evidence (what the learner showed) and mastery (the
target's status) are kept apart: in ``TargetState`` for the policy, in
``LearningEvidence`` per question for the session record.

Nothing here calls a model: the live session and the harnesses drive the same object with
the same events, so what the harness measures is what learners get.
"""

from __future__ import annotations

import copy
import json
import math
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from typing import Any

from tutor_agent.ink_markers import voiced
from tutor_agent.lesson.answer import MID_MOVE, OPENING, OpenAnswer
from tutor_agent.lesson.blueprint import (
    USES_LEARNER,
    BlueprintV3,
    BoardItem,
    Media,
    TargetV3,
    Task,
    block_role,
    ideas_ahead,
    target_stated,
)
from tutor_agent.lesson.board_speech import (
    ASK_TOKEN,
    QUESTION_LABEL,
    asked_text,
    board_words,
    handover_start,
    pending_item,
    sentences_of,
    unlabelled,
    written_aliases,
)
from tutor_agent.lesson.brain_log import brain, brain_debug, card_text
from tutor_agent.lesson.delivery import Delivery
from tutor_agent.lesson.fidelity import FidelityInputs
from tutor_agent.lesson.navigate import (
    RANK_TASK,
    Destination,
    is_practice,
    locate,
    practice_candidates,
    practice_rank,
)
from tutor_agent.lesson.pedagogy import (
    Assessment,
    Clock,
    Evidence,
    LearningEvidence,
    Prefs,
    TargetState,
    TargetStates,
    TeachingDecision,
    TeachingPolicy,
    choose_action,
    fresh,
)
from tutor_agent.lesson.pedagogy import Move as PolicyMove
from tutor_agent.lesson.pedagogy.assessment import Credit, read_credits
from tutor_agent.lesson.pedagogy.session import SessionPolicy
from tutor_agent.lesson.pedagogy.target import (
    brief,
    question_graded,
    target_material,
    tried_first,
)
from tutor_agent.lesson.pedagogy.teaching import QUIZ
from tutor_agent.lesson.prompts import (
    AGAIN_SCOPES,
    BOARD_NOW_MARK,
    FOLLOWUP_TOKEN,
    GREETING_MARK,
    HERE_MARK,
    LEARNER_MARK,
    NEED_TOKEN,
    ON_AT_THE_END_PREFACE,
    PACE_MARK,
    PRESENCE_INTENTS,
    STEERING_INTENTS,
    STOP_PREFACE,
    TAUGHT_TOKEN,
    TEACH,
    THEIR_WORDS,
    THEIR_WORDS_MARK,
    TIME_MARK,
    Brief,
    Move,
    again_card,
    agreed_line,
    ask_card,
    board_now_line,
    check_card,
    end_offer_card,
    greeting_line,
    here_line,
    language_line,
    learner_line,
    offer_reply_card,
    pace_line,
    parse_intent,
    parse_intent_target,
    place_card,
    place_reading_card,
    recap_card,
    recap_resume_line,
    reply_card,
    show_source_card,
    speech_of,
    task_choice_card,
    task_clock_line,
    task_demo_card,
    task_feedback_card,
    task_model_card,
    task_perform_card,
    task_present_card,
    task_review_ack_card,
    task_review_card,
    teach_card,
    time_line,
    time_short,
    title_of,
    welcome_back_card,
)
from tutor_agent.lesson.source import LessonSource
from tutor_agent.lesson.text import reveals as text_reveals
from tutor_agent.lesson.text import sentences
from tutor_agent.limits import ENUMS, LESSON
from tutor_agent.tutor_language import response_locale

RECAP_ID = "recap"
#: The beat that asks, at the end of the lesson's targets, whether the learner wants to
#: wrap up now or do something more; the turn that answers their reply to it; and the beat
#: that ends the lesson with no turn of its own (the live session says the goodbye).
END_OFFER = "end_offer"
OFFER_REPLY = "offer_reply"
GOODBYE = "goodbye"
#: The preface of the turn that takes the lesson back to where the learner jumped to the
#: practice from, once the practice is done (``LessonEngine.return_to``).
PRACTICE_RETURN = (
    "The practice they asked for is done: the lesson goes back to where you were before "
    "it. Say so in a few words, then this card."
)
#: Why the recap came (the ``recap_reason`` brain event): the plan's own end, the learner
#: asking to finish, their choice at the end offer, or the clock.
RECAP_VIA = ("plan_end", "learner_stop", "offer", "time")
#: A note the tutor writes itself: ``[[note: the exact words]]``. Its board id, and the
#: token prefix the model uses.
ADHOC_ID = "adhoc"
ADHOC_PREFIX = "note:"
#: ``[[taught: t4]]``, ``[[need: t3]]``, ``[[followup: question]]``: what the model's turn
#: marks, never spoken.
_TAUGHT = re.compile(r"\[\[\s*" + TAUGHT_TOKEN + r"\s*:([^\]]*)\]\]", re.IGNORECASE)
_NEED = re.compile(r"\[\[\s*" + NEED_TOKEN + r"\s*:([^\]]*)\]\]", re.IGNORECASE)
_FOLLOWUP = re.compile(r"\[\[\s*" + FOLLOWUP_TOKEN + r"\s*:([^\]]*)\]\]", re.IGNORECASE)
_NAME_WORD = re.compile(r"[A-Za-z][\w'’-]*")
#: Markdown emphasis the model may put in its own note: its stars are dropped, and nothing
#: is ringed by it. A ring is the tutor's ``[[circle: words]]``, said with its reason.
_RINGED = re.compile(r"\*([^*\]]{1,40})\*")
_LIT = re.compile(r"=([^=\]]{1,40})=")
TURNS = LESSON["turns"]
PACE = LESSON["pace"]
MEMORY = LESSON["memory"]
#: How many words in a row of an answer give it away (the task guard's measure too).
HIDDEN_RUN = int(LESSON["tasks"]["taskTurns"]["hiddenRunWords"])
#: What the learner meant when the model has not said: they answered.
ANSWERED = "answered"
#: The recap card's opening when the clock, not the content, ends the teaching.
TIME_UP = (
    "Time is nearly up: say so in a few words, without apologising, then wrap up as this "
    "card says. A question still open is left for next time."
)
#: The lifecycle of the floor (``LessonEngine.stage``). ``teach``: a teaching move is being
#: spoken and nothing is open; ``ask``: a check is open and the learner's next words answer
#: it; ``task``: a task is being run; ``offer``: the end offer is on the floor.
_STAGES = ("opening", "teach", "ask", "task", "offer", "recap", "done")
LANGUAGE_MARK = "\nLANGUAGE:"
#: The language a lesson is taught in until the learner asks for another.
DEFAULT_LOCALE = ENUMS["locale"][0]
#: How the live session listens for each way a task is answered (``LIMITS.enums.listenMode``).
_LISTENING = {
    "spoken_monologue": "monologue",
    "spoken_short": "short",
    "spoken_items": "items",
    "typed_text": "typed",
    "selection": "short",
    "ordering": "short",
    "blanks": "short",
}
#: The phases of a task in which the learner's words are their attempt.
_ATTEMPTING = ("present", "prepare", "perform")
#: The phases after the attempt closed, where a request for another one is another go.
_AFTER_ATTEMPT = ("choice", "review")
#: Policy actions that keep the learner on the check: the turn ends on it, put once in fresh
#: words, and their next words answer it.
_HELP_ACTIONS = ("rephrase",)
#: Policy actions that help with the check and close it: an answer completed, or set right
#: and its idea taught. The lesson goes on after them.
_SUPPORT_ACTIONS = ("complete", "correct")
#: The deliveries a turn teaches; ``ask`` puts a check, ``close`` ends the target.
_TEACHING = ("explain", "example")
#: The purposes of a check asked before any teaching of its idea (``teaching.PURPOSES``).
_ASKED_FIRST = ("entry", "check_first")
#: The floor a turn hands back on a chunk's guided go (the policy's ``guide``,
#: ``prompts.Move.tries``): their words are met, never graded, and the lesson goes on.
TRY = "try"
#: The beats that carry a move on (a teaching turn, a check put on its own, a reply that
#: picks the move back up): spoken over, the move is carried on from what was heard of it.
_CARRIED = ("teach", "check", "quiz", "reply")
#: Personal or presence questions: the floor's, never a lesson question on the board.
_CONVERSATION = ("check_in", "personal", TRY)
#: How a check written live is known on the board until its words are heard: the board's key
#: for it (``prompts.Move.check_key``), never written as a line itself.
CHECK_KEY = "check:"


def spoken_sentences(speech: str) -> list[str]:
    """The sentences of a spoken turn as the voice said them: markers out, a pen mark's
    words in its place."""
    plain = " ".join(voiced(speech).split())
    return [x for x in sentences(plain) if x.strip()]


def _as_json(value: Any) -> str:
    """``value`` as canonical JSON: a checkpointed decision (lists) and a live one (tuples)
    compare equal."""
    return json.dumps(value, sort_keys=True, default=str)


def board_identity(text: str) -> str:
    """A board line's identity: the same words whatever their case, spacing or punctuation.
    A note whose identity matches a line already up is that line again, never a new one."""
    return " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())


def _engaged(state: TargetState) -> bool:
    """Something of the target was heard or asked."""
    return bool(state.delivered or state.checks)


@dataclass(frozen=True, slots=True)
class OpenCheck:
    """The check open for the learner's answer, as the learner heard it (REDESIGN 3.3):
    its id, the question the tutor wrote and spoke, and the beat that asked it."""

    check_id: str
    question: str
    turn_id: int


@dataclass(frozen=True, slots=True)
class Beat:
    #: teach | ask | respond | ack | reply | reask | presence | recap | end_offer |
    #: offer_reply | goodbye (no card: the lesson is over) | replay | the task beats
    kind: str
    card: str
    #: The learning target the beat belongs to; None outside every target (the recap).
    target_id: str | None
    board: tuple[BoardItem, ...] = ()
    #: Board items code draws before the turn starts: a task's instruction and model
    #: answer, the material's own words asked to be seen.
    auto_reveal: tuple[BoardItem, ...] = ()
    #: A heading code writes before the turn starts.
    heading: str = ""
    #: After this turn the learner has the floor (a check or a question is open).
    waits: bool = False
    #: The learner's response is assessed privately before this turn is rendered.
    grades: bool = False
    #: The turn answers the learner; its accepted intent may steer after speech completes.
    listens: bool = False
    #: Code can forbid praise in a teaching turn even though it does not grade.
    allows_praise: bool = True
    max_words: int = 0
    #: What the turn teaches or asks next, on the branch where the lesson moves on.
    then: Move | None = None
    #: The chunk a response teaches from the learner's first try at it, before ``then``.
    taught: Move | None = None
    #: The recordings and images the move this turn teaches works with.
    media: tuple[Media, ...] = ()
    #: Accepted academic evidence and the response action selected before any speech.
    assessment: Assessment | None = None
    decision: TeachingDecision | None = None
    #: The check the beat assesses or responds to (a check's or the document's question's
    #: id, or a task's question id) and its words.
    question_id: str = ""
    question: str = ""
    assisted: bool = False
    graded_question: bool | None = None
    #: The accepted attempt was recorded before expression. Delivery cannot count it again.
    attempt_recorded: bool = False
    #: The policy's move this beat expresses (a delivery, or the response to an answer).
    policy: PolicyMove | None = None
    #: The task this beat runs (ADR-048), its phase (``LIMITS.enums.taskPhase``) and item.
    task: Task | None = None
    task_phase: str = ""
    task_item: int = 0
    #: How the live session listens after this beat (``LIMITS.enums.listenMode``).
    listen_mode: str = ""
    #: What the voice detector measured of the spoken attempt a grade beat carries.
    delivery: Delivery | None = None
    #: Its ``auto_reveal`` is text the tutor talks about once it is there: put up whole
    #: before the turn. Otherwise it goes up at the pen's pace.
    show_first: bool = False
    #: The cases in words this turn offers for their token (``offered_cases``): each goes
    #: up as the line that leads to it is heard, else right before the question on it, else
    #: at the turn's end (``LiveLesson._put_owed_cases``).
    cases: tuple[BoardItem, ...] = ()
    #: The examples in words this turn offers for their token (``offered_examples``): each
    #: goes up as the line that points to it is heard, under its own part's heading; one
    #: the turn never pointed to is not drawn (``example_unsaid``).
    examples: tuple[BoardItem, ...] = ()
    #: The document's pictures this turn talks through as examples, each offered for its
    #: token (the example's id) with the images it shows (``offered_pictures``): they go up
    #: as the line that points to them is heard, never as the turn begins.
    pictures: tuple[tuple[str, tuple[Media, ...]], ...] = ()
    #: A task's closing feedback whose reveal has the document's model response: the next
    #: beat (``task_model``) puts the answer up whole, so this turn says and writes none.
    answer_follows: bool = False
    #: Words code says as they are, with no model call and nothing drawn (``replay``).
    script: str = ""
    #: The beat that starts the lesson again from its first move, on a clean board.
    fresh_board: bool = False

    @property
    def whole(self) -> frozenset[str]:
        """The board items this turn writes whole with their one token, every line at once
        as its sentence is heard: the notes of the chunks it says in passing."""
        return frozenset(
            item for move in (self.taught, self.then) if move is not None
            for item in move.whole_board
        )


@dataclass
class Echo:
    """Something the learner said in answer to a lesson question, kept for the recap: what
    they said well and what tripped them up, in their words, and the question as they heard
    it (``asked``), which their words answer."""

    title: str
    said: str
    right: bool
    asked: str = ""


@dataclass
class TurnResult:
    """What a finished tutor turn meant to the lesson."""

    speech: str
    verdict: str | None = None
    praise_allowed: bool = False
    #: The model's text must not be spoken: the turn agreed to nothing code can do.
    suppressed: bool = False


class LessonEngine:
    def __init__(
        self,
        blueprint: BlueprintV3,
        *,
        learner_name: str = "",
        session_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        source: LessonSource | None = None,
        policy: TeachingPolicy | None = None,
    ) -> None:
        self.blueprint = blueprint
        self.targets: list[TargetV3] = list(blueprint.targets)
        self.learner_name = learner_name
        self.session_seconds = session_seconds
        self.clock = clock
        self.started_at = clock()
        #: The document's text by block, for the learner who asks to see the material's own
        #: words (``show_source``); None when the session holds no source.
        self.source = source
        self.policy = policy or TeachingPolicy()
        #: Which target comes next at a boundary between targets: the one started, an
        #: earlier one due again, the next that fits the time (``lesson.pedagogy``).
        self.session = SessionPolicy(self.policy.config)
        #: The length the lesson is planned for (``lesson.pace``): its cards tighten while
        #: it runs behind that pace (``behind_pace``).
        self.planned_seconds = self.session.planned_seconds(self.targets)
        #: The language the lesson is taught in: the launch's, until the learner asks for
        #: another. Every card names it, with the rule to meet the learner's own mix.
        self.locale = blueprint.locale if blueprint.locale in ENUMS["locale"] else DEFAULT_LOCALE
        #: Where the learner is: the target (``index``), its stage and check are the
        #: target's state (``states``), and the floor's lifecycle is ``stage``.
        self.index = 0
        self.stage = "teach"
        #: Each target's state, as the Pedagogical Engine left it: stage, the open check,
        #: deliveries heard, evidence per chunk and per check, help spent, status, flags.
        self.states: dict[str, TargetState] = fresh(target.id for target in self.targets)
        #: The policy's move being expressed: a delivery awaiting its receipt, or the
        #: response to an answer. A teaching move and the ask the policy puts straight after
        #: it, said in one turn, are a fold.
        self._move: PolicyMove | None = None
        self._plan: _Plan | None = None
        #: The learner's choices: the targets they said they know at the opening (checked
        #: by each target's check first), and whether they want to be taught before asked.
        self.claimed: list[str] = []
        self.teach_first = False
        #: The lesson's gist has been said (after the learner's first reply).
        self.gist_said = False
        #: The task being run (ADR-048): which of the target's tasks, which of its items,
        #: and the phase (``LIMITS.enums.taskPhase``); -1 and "" outside a task.
        self.task_index = -1
        self.task_item = 0
        self.task_phase = ""
        self.task_attempt = ""
        self._task_attempted: set[str] = set()
        self._tasks_put: set[str] = set()
        self._tasks_done: set[str] = set()
        #: The task the policy asked (its check), so its outcome is reported to the policy.
        self._task_asked = ""
        #: Each task's last accepted assessment: its outcome, told to the policy as the
        #: task's result when the task is over.
        self._task_outcomes: dict[str, Assessment] = {}
        self._task_modelling = False
        self.revealed: set[str] = set()
        self.learning_evidence = LearningEvidence()
        #: Accepted evidence awaiting expression, checkpointed independently of delivery.
        self._accepted_response: dict[str, Any] | None = None
        #: An accepted decision whose feedback was not heard when the learner spoke again,
        #: held while their words are read with the answer (``_on_learner``): kept, counted
        #: or set aside once the private assessor says what those words were
        #: (``response.accept_assessment``); the beat that expressed it; their added words.
        self._held_response: dict[str, Any] | None = None
        self._held_beat: Beat | None = None
        #: How many pieces of the open answer were said when the held decision was taken.
        self._held_parts = 0
        self.added_words = ""
        #: A question of their own that the turn answering their answer answers first
        #: (``response.accept_assessment``'s ``also_asked``): once heard, a closed exchange.
        self.side_question = ""
        self.echoes: list[Echo] = []
        #: The answer the open question is collecting: every word the learner said to it
        #: since it was open, until a turn that answered them was heard (``answer.py``).
        #: Each assessment of it reads the whole (``pending_answer``).
        self.answer = OpenAnswer()
        self.pending_answer = ""
        self.pending_question = ""
        self.pending_kind = ""
        #: The open check: its id (the target that owns it may be an earlier one: a
        #: retrieval).
        self.pending_check = ""
        self.pending_document = False
        #: The learner may answer: the tutor finished (or at least reached) its question.
        self.floor_open = False
        self.last_beat: Beat | None = None
        self._adhoc_texts: list[str] = []
        #: How many of the tutor's own notes and written questions were up when the target
        #: on the floor began: the card's board lines are the ones since.
        self._board_mark: tuple[int, int] = (0, 0)
        #: What the learner said they find hard, by the target the model read it is about
        #: (``[[need: id]]``): that target opens by saying it is for what they told the tutor.
        self.needs: dict[str, str] = {}
        #: The lesson's questions already written on the board: each is written once.
        self.questions_written: set[str] = set()
        self._question_texts: list[str] = []
        self._question_lines: dict[str, str] = {}
        #: Each check (a chunk's or a target's), document question, instance and criterion
        #: by id, with the target that owns it; each keyed document question's answers, by
        #: its words.
        self._answer_keys: dict[str, list[str]] = {}
        self._checks: dict[str, tuple[int, Any, Any]] = {}
        self._questions: dict[str, tuple[int, Any]] = {}
        self._examples: dict[str, tuple[int, Any, Any]] = {}
        self._criteria: dict[str, tuple[int, str]] = {}
        #: The instances a check works on (some check's ``uses``): each goes up raw, and
        #: what it shows is the learner's to find, never said before they answer.
        self._cases: set[str] = set()
        self._index()
        #: How many times the learner asked for the lesson again from its first move.
        self.board_epoch = 0
        #: The evidence and states of each run of the lesson the learner restarted.
        self.earlier_runs: list[dict[str, Any]] = []
        #: What the model read in the learner's last words (``INTENTS``), for the verdict.
        self.pending_intent: str = ANSWERED
        #: The last sentences of the tutor's last turn, so the next card can forbid them.
        self._last_said: list[str] = []
        self._last_heard: str = ""
        #: Learner turns read so far. A request to move is decided once per reading.
        self._readings: int = 0
        self._steer_read: tuple[int, str, str] | None = None
        self._steer_made: bool = False
        #: A move the learner asked for, made the moment its INTENT line was read.
        self._moved: Beat | None = None
        self._moved_over: Beat | None = None
        self.moved_unspoken: Beat | None = None
        self._spoken: list[str] = []
        #: The tutor's last turn as it was heard (markers out), for "say that again".
        self.last_turn_speech: str = ""
        self._last_turn_no: int = 0
        #: The greeting as it was spoken, quoted on the first answer's card.
        self.greeting = ""
        #: What the learner said about themselves, in their words: the first and the latest.
        self.learner_told: list[str] = []
        self._opening_answer = ""
        #: What the learner heard of the opening before they spoke over it, while its first
        #: step is still to be settled: the turns that answer them carry the opening on from
        #: there (``_end_opening``), never start it again.
        self._opening_heard = ""
        #: What the learner heard of the move they spoke over, before the turn that
        #: answers them: that turn carries the move on from there (``reply_card``'s
        #: ``heard``), never from the top. Cleared once a turn is heard to its end.
        self._move_heard = ""
        #: The document's own text the tutor may say again word for word: its questions,
        #: its instances, its tasks.
        self._document_texts: list[str] = self._quotable_texts()
        #: Targets whose idea the tutor taught early, answering a question
        #: (``[[taught: t4]]``): each is said to have been covered when the lesson reaches it.
        self.taught_ahead: set[str] = set()
        self._taught_heard: set[str] = set()
        #: The learner shared a feeling or a worry: the tutor's turn asked them about it,
        #: and their next words answer that, not the lesson's question.
        self.aside: bool = False
        self.aside_question: str = ""
        self._followup_beat: Beat | None = None
        self._aside_answer: dict[str, Any] | None = None
        self._aside_returns_to_question = True
        self._aside_then: Move | None = None
        #: The policy moves the follow-up's destination was built from, so a restarted
        #: worker leads into the same move: ``(target index, move, the ask after it)``.
        self._aside_src: tuple[int, PolicyMove, tuple[PolicyMove, ...]] | None = None
        #: The last cards' moves and the policy moves each was built from.
        self._card_sources: list[tuple[Move, int, PolicyMove, tuple[PolicyMove, ...]]] = []
        #: For the brain log: the session this engine teaches and the beats emitted.
        self.session_id: str = ""
        self.turn_no: int = 0
        self._verdict_logged: tuple[Any, ...] = ()
        self._turn_reveals: int = 0
        #: What the last spoken turn explained ("taught_ahead", "shown" or ""), for the
        #: lab's explained-without-note gate; and the policy's last result.
        self.last_turn_explained: str = ""
        self._last_decision_result: str = ""
        self.names_used: int = 0
        #: The words of examples, cases and passages already written on the board.
        self._shown: set[str] = set()
        self._passage_previews: dict[str, str] = {}
        #: The target each offered source passage belongs to (``target_of_board``).
        self._passage_targets: dict[str, str] = {}
        #: Where the lesson stood when the recap came, and why (``RECAP_VIA``).
        self._recap_from: dict[str, Any] | None = None
        self._recap_heard: str = ""
        #: The last task run to its end, ``(target index, task number, item)``, and, at the
        #: end offer, the task "another go" puts again.
        self._last_task: tuple[int, int, int] | None = None
        self._offer_task: tuple[int, int, int] | None = None
        #: Where the learner jumped to the practice from (``{"index"}``): once that
        #: practice is done, the lesson goes back there.
        self.return_to: dict[str, Any] | None = None
        #: The check open as the learner heard it (REDESIGN 3.3), why it was asked, every
        #: check asked with its words, the credits read from the learner's own words (3.5),
        #: the instances put up, and what the learner said (the fidelity guard's "said by
        #: the learner").
        self._open_check: OpenCheck | None = None
        self._open_purpose = ""
        #: A check whose hand-over question the fidelity guard cut before it was heard
        #: (``after_tutor(..., asked=False)``): nothing opened, and the ask repair puts it
        #: (``resume_question``).
        self._unasked: Move | None = None
        #: The turn being settled handed over nothing: its question was cut.
        self._question_cut = False
        #: The turn being settled as the voice said it, its marks in place (``after_tutor``'s
        #: ``said``): what its hand-over question is read from. "" reads the text heard.
        self._said_marked = ""
        #: The document's own text, read once (``document_text``).
        self._document_text: str | None = None
        self._checks_asked: list[dict[str, Any]] = []
        self.credits_log: list[Credit] = []
        self._instances_shown: set[str] = set()
        self._learner_words: list[str] = []
        self._evidence_words: dict[int, tuple[str, frozenset[str]]] = {}

    def _brain(self, event: str, **fields: Any) -> None:
        """One brain log line for this decision, the session and the beat number first."""
        brain(event, session=self.session_id or None, turn=self.turn_no, **fields)

    # -- reading -----------------------------------------------------------

    @property
    def target(self) -> TargetV3 | None:
        if self.index < len(self.targets):
            return self.targets[self.index]
        return None

    @property
    def state(self) -> TargetState | None:
        target = self.target
        return self.states[target.id] if target is not None else None

    @property
    def finished(self) -> bool:
        return self.stage == "done"

    @property
    def closing_open(self) -> bool:
        """The recap asked what they will practise and their answer is awaited: the lesson
        is over, and the goodbye comes once they answer (or the room stays quiet)."""
        return self.stage == "done" and self.floor_open

    def elapsed(self) -> float:
        return self.clock() - self.started_at

    def remaining(self) -> float | None:
        if self.session_seconds is None:
            return None
        return self.session_seconds - self.elapsed()

    def cursor_step(self) -> str:
        """Which of a target's cursor steps the lesson is on: its teaching, a check open
        for the learner, or its task."""
        if self.stage == "task":
            return "task"
        return "check" if self.stage == "ask" else "teach"

    def step_media(self) -> tuple[Media, ...]:
        """The recordings and images of the move the lesson is on: what the learner's
        screen should offer right now. Inside a task, the task's stimulus and item's."""
        target = self.target
        if target is None or self.stage in ("offer", "recap", "done"):
            return ()
        if self.stage == "task" and self.task is not None:
            return self._task_media(self.task, self.task_item)
        beat = self.last_beat
        then = beat.then if beat is not None else None
        return then.media if then is not None else ()

    def _media(self, ids: Any) -> tuple[Media, ...]:
        known = self.blueprint.media_by_id()
        return tuple(known[key] for key in dict.fromkeys(ids) if key in known)

    def target_of_board(self, item_id: str) -> TargetV3 | None:
        """The target whose chunks' board holds ``item_id``, or whose text it is (an example
        or a case offered for its token, ``offered_examples``, ``offered_cases``): its
        heading goes up before it."""
        for target in self.targets:
            if any(item.id == item_id for item in self._board_items(target)):
                return target
        owner = self._passage_targets.get(item_id)
        if owner:
            return next((t for t in self.targets if t.id == owner), None)
        # A case offered for its token is known by its own id (``offered_cases``).
        found = self._examples.get(item_id)
        return self.targets[found[0]] if found is not None else None

    def _board_items(self, target: TargetV3) -> list[BoardItem]:
        """The compiled board items a target writes, in teaching order: its chunks'
        points'."""
        return [item for chunk in target.chunks for point in chunk.points for item in point.board]

    def all_board_items(self) -> list[BoardItem]:
        """Every compiled board item of the plan, in teaching order (the live session's
        board reads this)."""
        return [item for target in self.targets for item in self._board_items(target)]

    def reached(self) -> list[TargetV3]:
        """The targets the learner was actually taught or asked about, one whose tasks they
        did included."""
        return [
            target for target in self.targets
            if _engaged(self.states[target.id]) or target.id in self._tasks_done
        ]

    def recap_board(self) -> BoardItem:
        # Only what was taught: a takeaway the learner never heard is not theirs to take away.
        # A part the plan only states (brief or reference) was said in passing, and the
        # notes sheet holds it: the takeaways are the parts taught, a few lines.
        reached = self.reached() or list(self.targets)
        taught = [t for t in reached if not target_stated(t.id, self.blueprint.sections)]
        titles = [title_of(t) for t in taught or reached]
        limit = int(LESSON["compile"]["maxBoardLines"])
        if len(titles) > limit:
            step = len(titles) / limit
            titles = [titles[int(i * step)] for i in range(limit)]
        return BoardItem(id=RECAP_ID, kind="key_points", title="Today's takeaways", lines=titles)

    # -- the board -------------------------------------------------------------

    def reveal(self, beat: Beat, token: str) -> BoardItem | None:
        """The board item a token stands for, logged whether it is drawn or refused."""
        item = self._reveal(beat, token)
        key = token.strip()
        if item is not None:
            self._turn_reveals += 1
            self._brain(
                "board",
                token=key,
                drawn=item.id,
                kind=item.kind,
                text=getattr(item, "text", "") or getattr(item, "title", "") or None,
            )
        elif not key.lower().startswith(ADHOC_PREFIX):
            # A tutor's own note that was refused has already said why.
            self._brain(
                "board",
                token=key,
                drawn="none",
                reason="already revealed" if key in self.revealed else "not listed on this card",
                listed=[item.id for item in beat.board],
            )
        return item

    def _reveal(self, beat: Beat, token: str) -> BoardItem | None:
        """The board item a ``[[token]]`` spoken in ``beat`` stands for: once, if listed. A
        ``[[note: words]]`` token is a note the tutor writes itself: drawn as written,
        unless it is word for word a note already up."""
        token = token.strip()
        if token.lower().startswith(ADHOC_PREFIX):
            text = token[len(ADHOC_PREFIX) :].strip()
            offered = next((
                item for item in beat.examples
                if board_identity(item.text) == board_identity(text)
                and item.id not in self.revealed
            ), None)
            if offered is not None:
                # The turn's own example, in its own words, written as one of the tutor's:
                # it is that example, put up as the plan's (live, 5 Nov 2026, session
                # e4a587d2, ledger 6.1: t2c2's example was written as [[example: ...]]).
                self.revealed.add(offered.id)
                return offered
            return self._adhoc(beat, text)
        if token in self.revealed:
            return None
        allowed = {item.id: item for item in (*beat.board, *beat.cases, *beat.examples)}
        base, _dot, suffix = token.partition(".")
        if base in beat.whole and base in allowed:
            # A note said in passing goes up whole with its token, every line at once; a
            # line's own token writes it whole too, and once up it is not written again.
            item = allowed[base]
            if base in self.revealed:
                return None
            self.revealed.add(base)
            self.revealed.update(
                f"{base}.{item.piece_token(n)}" for n in range(1, item.pieces() + 1)
            )
            return item
        if suffix:
            # ``[[t2b1.2]]``: the second line of a list; ``[[t2b3.2.3]]``: row two, cell
            # three of a table. Written as the tutor says it.
            item = allowed.get(base)
            if item is None or item.piece_index(suffix) is None:
                return None
            self.revealed.add(token)
            self.revealed.add(base)
            return item.model_copy(update={"id": token})
        item = allowed.get(token)
        if item is None:
            return None
        self.revealed.add(token)
        return item

    def _adhoc(self, beat: Beat, text: str) -> BoardItem | None:
        highlight = (_LIT.search(text) or [None, ""])[1].strip()
        text = " ".join(_RINGED.sub(r"\1", _LIT.sub(r"\1", text)).split())
        if not text:
            self._brain("note_refused", text=text, reason="empty")
            return None
        # The one refusal is a note that is a line already up, whatever its case, spacing
        # or punctuation: written once, said once (``board_identity``).
        identity = board_identity(text)
        if identity and any(
            identity == board_identity(line) for line in (*self.board_lines(), *self._shown)
        ):
            # A passage or case already up counts too: the tutor's own example that repeats
            # one (live, 5 Nov 2026: refused by the board, it was kept as the tutor's own
            # and the notes printed it twice).
            self._brain("note_refused", text=text, reason="identical to a line already up")
            return None
        if text_reveals(text, self.open_answers(beat), run=HIDDEN_RUN, whole=True):
            # The learner meets a question before its answer is in front of them.
            self._brain("note_refused", text=text, reason="the answer to an open question")
            return None
        self._adhoc_texts.append(text)
        return BoardItem(
            id=f"{ADHOC_ID}{len(self._adhoc_texts)}",
            kind="note",
            text=text,
            highlight=highlight,
        )

    def open_answers(self, beat: Beat) -> list[str]:
        """The answers the board may not show in ``beat``: the document's answer to the
        question the turn ends on, and to the open one while help keeps it open. A shown
        answer and an advance free it. A check written live has no written answer."""
        keys: list[str] = []
        then = beat.then
        if then is not None and then.question:
            keys += self._answer_keys.get(then.question, [])
        decision = beat.decision
        if (
            decision is not None
            and decision.action in (*_HELP_ACTIONS, "clarify")
            and self.pending_question
        ):
            keys += self._answer_keys.get(self.pending_question, [])
        return keys

    def asked_question(self, beat: Beat, *, reasks: bool) -> str:
        """The lesson question ``beat`` ends on, when it is one the board writes: the open
        check for a turn that asks it again, else the check the turn hands over on. "" for
        a personal question (never written)."""
        then = beat.then
        if then is not None and then.asks and not reasks:
            # A check written live is known by its key until its words are heard.
            return then.question or then.check_key
        if self.pending_kind in _CONVERSATION or not self.pending_check:
            return ""
        return self.pending_question

    def question_note(self, question: str, text: str) -> BoardItem | None:
        """The board note for ``question`` as the tutor asks it, ``text`` its line
        (``board_speech.board_question``: the model's own ``[[ask: ...]]``, else the asking's
        question sentences, else the asking as spoken). Written once per lesson question."""
        text = " ".join(text.split())
        key = self._question_key(question)
        if not question or not text or key in self.questions_written:
            return None
        if text == question and question.startswith(CHECK_KEY):
            # A live check's key is no line: with no words of its own, nothing is written.
            return None
        self.questions_written.add(key)
        labelled = f"{QUESTION_LABEL} {unlabelled(text)}"
        self._question_texts.append(labelled)
        self._question_lines[key] = labelled
        return BoardItem(id=f"{ASK_TOKEN}{len(self.questions_written)}", kind="note", text=labelled)

    def question_line(self, question: str) -> str:
        """The line ``question`` went up as, "" when it is not on the board."""
        return self._question_lines.get(self._question_key(question), "")

    def _question_key(self, question: str) -> str:
        """Which question ``question`` is: a task's instruction is its task's own."""
        task = self.task if self.stage == "task" else None
        if task is not None and question == task.instruction:
            return f"{task.id}\n{question}"
        return question

    def board_lines(self) -> list[str]:
        """What is on the board now, as words: each of the lesson's own items up, the
        tutor's own notes and examples, and the questions written."""
        lines: list[str] = []
        for item in self._revealed_items():
            if item.kind == "note":
                lines.append(item.text)
                continue
            if item.title:
                lines.append(item.title)
            lines += [
                item.piece_phrase(number)
                for number in range(1, item.pieces() + 1)
                if f"{item.id}.{item.piece_token(number)}" in self.revealed
            ]
        lines += self._adhoc_texts
        lines += self._question_texts
        return [" ".join(line.split()) for line in lines if line.strip()]

    def _revealed_items(self) -> list[BoardItem]:
        """The lesson's own board items already up, in order."""
        return [item for item in self.all_board_items() if item.id in self.revealed]

    # -- the plan: the Lesson Engine asks the Pedagogical Engine ------------------------
    #
    # The position is (target, stage, item). Which target is the Lesson Engine's choice;
    # what happens in it is the policy's move. Every event that teaches the learner
    # something about a target is reported to the policy as evidence: a delivery heard, an
    # answer assessed, a choice the learner made for it. The policy is pure, so the move
    # after a delivery can be looked at before it is heard (``_fold``) without changing
    # anything.

    def _clock_view(self) -> Clock:
        stop = self.session_seconds if self.session_seconds is not None else math.inf
        return Clock(elapsed=self.elapsed(), stop=stop)

    def _prefs(self, states: Mapping[str, TargetState] | None = None) -> Prefs:
        """The learner's preferences and what they mastered; ``states``: target states this
        turn closes that are not stored yet, counted as they will be."""
        current = {**self.states, **(states or {})}
        return Prefs(
            claimed_known=frozenset(self.claimed), teach_first=self.teach_first,
            mastered=frozenset(tid for tid, s in current.items() if s.status == "mastered"),
        )

    def _policy_move(
        self, index: int, evidence: Evidence | None, *, peek: bool = False,
        state: TargetState | None = None, closing: Mapping[str, TargetState] | None = None,
    ) -> PolicyMove:
        """The Pedagogical Engine's next move for target ``index`` given ``evidence``. The
        target's state is stored unless ``peek``; ``state`` overrides the stored one (the
        state a move not yet heard leaves); ``closing``: the states of targets the turn
        closes, not stored yet, that the learner's preferences count."""
        target = self.targets[index]
        before = self.states[target.id] if state is None else state
        move = self.policy.next_move(
            target, before, evidence, self._clock_view(), self._prefs(closing),
        )
        if not peek:
            self.states[target.id] = move.state
            self._brain(
                "policy_move",
                target=target.id,
                evidence=evidence.kind if evidence is not None else None,
                ref=evidence.ref if evidence is not None and evidence.ref else None,
                stage=move.stage,
                check=move.check_id,
                action=move.action,
                status=move.state.status,
                flags=list(move.state.flags) or None,
            )
        return move

    def _fold(
        self, index: int, move: PolicyMove, *, taught: bool,
    ) -> tuple[tuple[PolicyMove, ...], str]:
        """The moves the policy puts straight after ``move``, said in the same turn, and
        what the turn ends on: ``ask`` (a check, the document's question or the target
        check: the floor is then the learner's), ``task`` (the document's task, which the
        task runner puts next: the turn says it is time to try it) or "" (nothing: the
        lesson goes on) or ``guide`` (the chunk's guided go: the floor is then the
        learner's, never graded). A turn holds any brief chunks (said in passing), at most
        one chunk taught whole, the case a check works on (up raw) and what it ends on.
        ``taught``:
        the turn has taught a chunk already (``move`` is one), or may teach none (any
        response); a second chunk to teach ends the run there. A chunk taught whole that
        nothing asks on is followed in its turn only by an asking after teaching (the
        target check, the document's question, a task): a chunk's case asked before any
        teaching of its idea comes after brief chunks only, so the run ends at the taught
        chunk, which hands the floor back on its own idea (its guided go), and the case is
        a floor of its own (live, 5 Nov 2026, session e4a587d2: the place turn taught t1c1,
        in depth with no check, then put up t1c2's case and asked on it, so t1c1's five
        points ran on into a question about another idea). The run also ends at the end of
        the target."""
        if move.action == "guide":
            # A guided go on its own (its chunk's teaching was heard before): it ends the
            # turn.
            return (), "guide"
        chain: list[PolicyMove] = []
        current = move
        for _ in range(2 * len(self.targets[index].chunks) + 2):
            if current.action not in _TEACHING or not current.ref:
                break
            after = self._policy_move(
                index, Evidence.delivered(current.ref), peek=True, state=current.state,
            )
            if after.closes:
                break
            if after.action == "guide":
                # The chunk taught in depth with nothing to check: its guided go ends the
                # turn, the floor the learner's.
                chain.append(after)
                return tuple(chain), "guide"
            if self._taught_unasked(index, current) and not (
                after.action == "ask" and after.check_id
                and after.card_inputs.get("purpose") not in _ASKED_FIRST
            ):
                break
            if after.action == "ask":
                if not after.check_id:
                    break
                chain.append(after)
                return tuple(chain), "task" if self._is_task_move(after) else "ask"
            if self._teaches(index, after):
                if taught:
                    break
                taught = True
            chain.append(after)
            current = after
        return tuple(chain), ""

    def _lead_on(
        self, index: int, moves: tuple[PolicyMove, ...], *, taught: bool,
        states: Mapping[str, TargetState] | None = None,
    ) -> tuple[int, PolicyMove, tuple[PolicyMove, ...], PolicyMove] | None:
        """A run of brief chunks that ends target ``index`` (``moves``, said in passing,
        asking nothing) leads into the next target's first asking in the same turn: the
        run is a sentence or two that bridges into the next case and its question, never
        a turn of its own before it. Returns the next target's index, its first move, the
        moves folded after it and the move that closes target ``index``; None when the run
        teaches or shows anything, the lesson does not go on to a target being taught (the
        clock, the end, a retrieval or a carried-over pick), or the next target's first
        move is a task or ends on no question. ``taught``: the turn has taught a chunk
        whole already (a response), so the next target's must not be one. ``states``: the
        states of targets this turn closes that are not stored yet (the target a response
        closes)."""
        if not moves or any(
            move.action != "explain" or self._teaches(index, move) for move in moves
        ):
            return None
        last = moves[-1]
        closing = self._policy_move(
            index, Evidence.delivered(str(last.ref)), peek=True, state=last.state,
        )
        if not closing.closes or self.wrap_due():
            return None
        closed = {**(states or {}), closing.state.target_id: closing.state}
        pick = self.session.next_target(
            self.targets, {**self.states, **closed}, self._clock_view(), self._prefs(closed),
        )
        if pick.target_id is None or pick.mode != "teach" or pick.states:
            return None
        following = next(n for n, t in enumerate(self.targets) if t.id == pick.target_id)
        first = self._policy_move(following, None, peek=True, closing=closed)
        if first.closes or (first.action == "ask" and self._is_task_move(first)):
            return None
        chain: tuple[PolicyMove, ...] = ()
        if first.action in _TEACHING:
            teaches = self._teaches(following, first)
            if teaches and taught:
                return None
            chain, ends = self._fold(following, first, taught=teaches or taught)
            if ends != "ask":
                return None
        self._brain(
            "lead_on", target=self.targets[index].id, to=self.targets[following].id,
            briefs=[str(move.ref) for move in moves],
        )
        return following, first, chain, closing

    def _lead_on_card(
        self, index: int, moves: tuple[PolicyMove, ...], following: int, first: PolicyMove,
        chain: tuple[PolicyMove, ...],
    ) -> tuple[Move, Move]:
        """The card of a turn that says the end of target ``index`` in passing (``moves``)
        and goes on to target ``following``'s first move: that move's card, with the brief
        chunks before it (``Brief.of`` names the target they end), their notes and their
        material. Also the card of the brief run alone, for what the turn starts on."""
        passing = self._card_move(index, moves[0], chain=moves[1:])
        card = self._card_move(following, first, chain=chain)
        title = title_of(self.targets[index])
        led = replace(
            card,
            briefs=(*(replace(part, of=title) for part in passing.briefs), *card.briefs),
            board=(*passing.board, *card.board),
            material="\n".join(t for t in (passing.material, card.material) if t.strip()),
            passing="\n".join(t for t in (passing.passing, card.passing) if t.strip()),
            max_words=card.max_words + board_words(passing.board),
        )
        self._card_sources = [*self._card_sources[-3:], (led, following, first, tuple(chain))]
        return led, passing

    def _entered(self, move: Move) -> Move:
        """``move`` of a target the learner has already been asked in: a response's
        teaching or next asking in the target its answer was on. Its first move's lines
        (the target's capability, its bridge, what they said is hard) were said with that
        asking, so none is said again. It stands for the card it replaces."""
        entered = replace(move, first=False, bridge="", builds_on="", need="")
        self._card_sources = [
            (entered if card is move else card, index, policy, chain)
            for card, index, policy, chain in self._card_sources
        ]
        return entered

    def _teaches(self, index: int, move: PolicyMove) -> bool:
        """Whether ``move`` teaches a chunk whole: one its check or the document's question
        checks. A brief chunk is said in passing, and a case goes up raw: neither does."""
        if move.action != "explain":
            return False
        chunk = self.targets[index].chunk(str(move.ref))
        return chunk is not None and not brief(chunk)

    def _taught_unasked(self, index: int, move: PolicyMove) -> bool:
        """Whether ``move`` teaches a chunk whole that nothing asks on: no check of its own,
        no document question that checks it or is asked right after it. Such a chunk is
        taught in depth in a turn of its own that ends on its guided go, never graded."""
        if not self._teaches(index, move):
            return False
        target = self.targets[index]
        chunk = target.chunk(str(move.ref))
        return chunk is not None and chunk.check is None and not chunk.checked_by and not any(
            question.chunk == chunk.id for question in target.document_questions
        )

    def _is_task_move(self, move: PolicyMove) -> bool:
        """Whether ``move`` asks one of the document's tasks, which the task runner runs."""
        return "task" in move.card_inputs

    def _builds_on(self, target: TargetV3) -> str:
        """The titles of the earlier targets ``target`` needs, for its first card."""
        titles = {t.id: title_of(t) for t in self.targets}
        return "; ".join(f'"{titles[tid]}"' for tid in target.needs if tid in titles)

    @staticmethod
    def _teach_words(board: tuple[BoardItem, ...] = ()) -> int:
        """The words one move may take before its question: the idea, plus the words its
        board notes are said in."""
        return int(TEACH["teachWordsMax"]) + board_words(board)

    def stops_at_question(self, beat: Beat, verdict: str | None) -> bool:
        """Whether a turn that answers the learner must end at its first question: a help
        move or a clarification ends on the open check, and anything said after it would
        teach ahead of where the lesson is. Code cuts it; progression is never the
        model's."""
        del verdict
        decision = beat.decision
        return decision is not None and decision.action in (*_HELP_ACTIONS, "clarify")

    def _turn_words(self, move: Move | None, lead: int = 0) -> int:
        words = lead
        if move is not None:
            words += move.max_words + int(TEACH["engageWordsMax"])
        return words

    # -- which target comes next ----------------------------------------------------

    def _next_target(self) -> int | None:
        """The next target, as the session policy picks it at a boundary between targets:
        one already started first, an earlier one due to be asked again (retrieval), else
        the next that fits the time. A target behind a skipped prerequisite is skipped with
        it; when the targets do not all fit, fewer are taught fully and the rest are carried
        over with their state. None when no target is left to teach."""
        pick = self.session.next_target(
            self.targets, dict(self.states), self._clock_view(), self._prefs(),
        )
        self.states.update(pick.states)
        self._brain(
            "pick", target=pick.target_id, mode=pick.mode,
            carry_over=list(pick.plan.carry_over) or None,
            changed=sorted(pick.states) or None,
        )
        if pick.target_id is None:
            return None
        return next(at for at, t in enumerate(self.targets) if t.id == pick.target_id)

    def _targets_left(self) -> int:
        """Targets still to teach, this one included."""
        if self.stage in ("recap", "done"):
            return 0
        return sum(1 for t in self.targets[self.index :] if not self.states[t.id].done)

    # -- the clock ---------------------------------------------------------------

    def align_clock(self, seconds_left: float) -> None:
        """The session's deadline is known (the learner joined, or rejoined): the lesson's
        clock counts down to it from now, whenever this engine was built."""
        self.session_seconds = self.elapsed() + max(0.0, float(seconds_left))
        self._brain("clock", seconds_left=round(float(seconds_left)))

    def wrap_due(self) -> bool:
        """Only the recap's time is left (``pace.recapReserveSeconds``)."""
        left = self.remaining()
        return left is not None and left <= float(PACE["recapReserveSeconds"])

    def short_of_time(self) -> bool:
        """The cards keep each part to its core: the lesson runs behind its planned pace
        (``behind_pace``), or less than ``pace.partMinSeconds`` per target remains before
        the safety stop's recap."""
        left = self.remaining()
        near = left is not None and time_short(left, self._targets_left())
        return near or self.behind_pace()

    def behind_pace(self) -> bool:
        """The lesson runs behind the pace it is planned for (``lesson.pace.baseMinutes``,
        ``SessionPolicy.behind``): the time gone and the teaching still to come would run
        past the planned length. Its cards tighten (``pace_line``); the learner is never
        asked about time."""
        if self.stage in ("opening", "offer", "recap", "done"):
            return False
        return self.session.behind(
            self.targets, self.states, self.elapsed(), self.planned_seconds, self._prefs(),
        )

    def _time_preface(self) -> str:
        return TIME_UP if self.wrap_due() else ""

    def wrap_up(self) -> Beat | None:
        """The session's time is nearly up and the lesson has not reached its recap: it goes
        there now, from wherever it is. ``None`` when the recap is already done."""
        if self.stage in ("recap", "done"):
            return None
        return self._emit(self._wrap_beat())

    def _wrap_beat(self) -> Beat:
        """The recap, now, because only its time is left. The targets not finished are
        carried over to the next lesson with their state."""
        if self.stage == "task":
            self._leave_task()
        self._accepted_response = None
        self.aside, self._aside_then, self.aside_question = False, None, ""
        self._followup_beat = None
        left = self.remaining()
        self._brain("wrap_up", stage=self.stage, seconds_left=round(left) if left else None)
        return self._recap_beat(preface=TIME_UP)

    def _carry_over(self) -> list[str]:
        """The targets the lesson leaves for next time: not started, or started and not
        finished. Their state stays as it is (the learner record keeps it) and they are
        flagged carried over."""
        carried = []
        for target in self.targets:
            state = self.states[target.id]
            if state.done:
                continue
            self.states[target.id] = state.with_flags("carried_over")
            carried.append(target.id)
        if carried:
            self._brain("carried_over", targets=carried)
        return carried

    # -- moving through a target ---------------------------------------------------------

    def _enter(self, index: int, *, preface: str = "", evidence: Evidence | None = None) -> Beat:
        """The lesson arrives at target ``index`` (or carries on in it): the policy's move
        there, as a beat."""
        if index != self.index or self.states[self.targets[index].id].started_at < 0:
            self._board_mark = (len(self._adhoc_texts), len(self._question_texts))
        self.index = index
        state = self.states[self.targets[index].id]
        if state.started_at < 0:
            self.states[self.targets[index].id] = replace(state, started_at=self.elapsed())
        return self._beat_for(index, self._policy_move(index, evidence), preface=preface)

    def _beat_for(
        self, index: int, move: PolicyMove, *, preface: str = "", asked: bool = False,
    ) -> Beat:
        """The beat that expresses the policy's ``move`` for target ``index``: a teaching
        move (with the check it is folded with), a check put on its own, a task the policy
        asked, or the end of the target."""
        self._move, self._plan = move, None
        self.pending_check = ""
        self._move_heard = ""
        if move.closes:
            return self._target_done(index, preface=preface, asked=asked)
        if move.action in _TEACHING or move.action == "guide":
            return self._teach_beat(index, move, preface=preface)
        if move.action == "ask" and "task" in move.card_inputs:
            return self._task_for(index, str(move.card_inputs["task"]), preface=preface)
        return self._check_beat(index, move, preface=preface)

    def _target_done(self, index: int, *, preface: str = "", asked: bool = False) -> Beat:
        """The target is done: its status is the policy's (mastered, assisted, shown or
        skipped). The lesson goes on to the next target, or to the recap."""
        target = self.targets[index]
        state = self.states[target.id]
        if state.closed_at < 0:
            self.states[target.id] = replace(state, closed_at=self.elapsed())
        self._brain(
            "target_done", target=target.id, status=state.status,
            flags=list(state.flags) or None,
        )
        return self._continue(preface=preface, asked=asked)

    def _go_on(
        self, index: int, evidence: Evidence | None, *, preface: str = "", asked: bool = False,
    ) -> Beat:
        """The policy's next move in target ``index`` after ``evidence``, as a beat; the
        recap when only its time is left."""
        if self.wrap_due():
            return self._recap_beat(preface="\n".join(p for p in (preface, TIME_UP) if p))
        return self._beat_for(
            index, self._policy_move(index, evidence), preface=preface, asked=asked,
        )

    def _continue(self, *, preface: str = "", asked: bool = False) -> Beat:
        """On past the target the lesson is on: the next target, else the recap; the recap
        when only its time is left. ``asked``: the learner asked to go on, so the end of
        the targets is the end offer."""
        if self.wrap_due():
            return self._recap_beat(preface="\n".join(p for p in (preface, TIME_UP) if p))
        back = self._return_from_practice()
        if back is not None:
            return back
        following = self._next_target()
        if following is None:
            if asked:
                return self._end_offer(via="task_next")
            return self._recap_beat(preface=preface)
        return self._enter(following, preface=preface)

    def _teach_beat(self, index: int, move: PolicyMove, *, preface: str = "") -> Beat:
        """A turn that teaches ``move`` (a chunk, an instance) and, when the policy puts a
        check straight after it, ends on that check."""
        chain, ends = self._fold(index, move, taught=self._teaches(index, move))
        # A target said wholly in passing to its end leads into the next target's first
        # case and its question, in this same turn.
        lead = None if ends else self._lead_on(index, (move, *chain), taught=False)
        if lead is not None:
            following, first, folded, closing = lead
            self._plan = _Plan(following, (*chain, closing, first, *folded))
            card_move, passing = self._lead_on_card(index, (move, *chain), following, first,
                                                    folded)
            owner = passing.target
            heading = title_of(passing.target) if passing.first else ""
        else:
            self._plan = _Plan(index, chain,
                               delivered="" if ends == "ask" or ends == "task"
                               else (chain or (move,))[-1].ref)
            card_move = self._card_move(index, move, chain=chain)
            owner = card_move.target
            heading = title_of(card_move.target) if card_move.first else ""
            if ends == "guide":
                card_move = self._tries(card_move)
        self.stage = "teach"
        self.floor_open = False
        self.pending_question = ""
        cases = self.offered_cases(card_move)
        praise = self._answer_praised()
        return Beat(
            "teach",
            teach_card(card_move, preface=preface, praise=praise),
            owner.id,
            board=card_move.board,
            heading=heading,
            cases=cases,
            examples=self.offered_examples(card_move),
            pictures=self.offered_pictures(card_move),
            waits=card_move.asks or card_move.tries,
            max_words=self._turn_words(
                card_move, int(TEACH["feedbackWordsMax"]) if preface else 0,
            ),
            then=card_move,
            media=card_move.media,
            policy=move,
            allows_praise=praise,
        )

    def _answer_praised(self) -> bool:
        """Whether a turn code starts now may praise: not right after a response to an
        answer the praise gate held praise back from (the last beat's accepted decision),
        whose words are on the card and which that turn may link to (``TEACH_NO_PRAISE``;
        live, 5 Nov 2026, session c1011c5e, ledger 16.0)."""
        beat = self.last_beat
        decision = beat.decision if beat is not None else None
        return decision is None or decision.praise_allowed

    def _check_beat(self, index: int, move: PolicyMove, *, preface: str = "") -> Beat:
        """A check put on its own: the target check before the target is taught (entry),
        the document's question, the target check at mastery, or an earlier target's again
        (retrieval)."""
        card_move = self._card_move(index, move)
        self._plan = _Plan(index)
        self.stage = "teach"
        self.floor_open = False
        self.pending_question = ""
        cases = self.offered_cases(card_move)
        praise = self._answer_praised()
        return Beat(
            "check",
            teach_card(card_move, preface=preface, praise=praise),
            card_move.target.id,
            board=card_move.board,
            heading=title_of(card_move.target) if card_move.first else "",
            cases=cases,
            examples=self.offered_examples(card_move),
            pictures=self.offered_pictures(card_move),
            waits=card_move.asks,
            max_words=int(TEACH["checkWordsMax"]) + board_words(card_move.board),
            then=card_move,
            media=card_move.media,
            policy=move,
            allows_praise=praise,
        )

    def _open(self, move: Move, heard: str = "") -> None:
        """``move``'s check has been asked: the learner has the floor on it. A check written
        live is open as the learner heard it (``heard``, the question the tutor wrote and
        spoke: REDESIGN 3.3); the document's question as written."""
        self.index = move.number - 1
        self.stage = "ask"
        self._unasked = None
        self.pending_check = move.check_id
        self.pending_question, self.pending_kind = move.question, move.ask_kind
        self.pending_document = move.document
        self.floor_open = move.asks
        if move.asks:
            self._open_heard(move, move.question or heard)

    # -- beats -------------------------------------------------------------

    def _emit(self, beat: Beat | None) -> Beat | None:
        if beat is not None and not beat.card:
            # A silent beat (a task's preparation window, the learner's go after the task
            # was put): no model turn, so no card lines; the session listens as it says.
            self.last_beat = beat
            self.turn_no += 1
            self._brain(
                "beat",
                kind=beat.kind,
                target=beat.target_id,
                stage=self.stage,
                index=self.index,
                task=beat.task.id if beat.task is not None else None,
                phase=beat.task_phase or None,
                listen_mode=beat.listen_mode or None,
                waits=beat.waits,
                silent=True,
            )
            return beat
        if beat is not None:
            selected_scope = beat.decision is not None and beat.decision.action in (
                *_HELP_ACTIONS, "clarify",
            )
            # The standing rules (the expression protocol, the turn's shape, the example rule,
            # THE DOCUMENT SAYS, the lesson's parts) are said once, in the system message
            # (``turns.agent_instructions``); a listening card names the part it is on.
            if beat.listens and HERE_MARK not in beat.card and self.target is not None:
                beat = replace(beat, card=(
                    f"{beat.card}\n"
                    f"{here_line(self.target, tried=frozenset(self._task_attempted))}"
                ))
            left = self.remaining()
            clock = time_line(left, self._targets_left()) if left is not None else ""
            if not clock and beat.kind not in ("recap",) and self.behind_pace():
                # Behind its planned pace, every card tightens the lesson; nothing about
                # time is said to the learner.
                clock = pace_line()
            if clock and TIME_MARK not in beat.card and PACE_MARK not in beat.card:
                # A card speaks of the clock only when the lesson runs behind its planned
                # pace or the session's safety stop is near.
                beat = replace(beat, card=f"{beat.card}\n{clock}")
            self._turn_reveals = 0
            up = self._board_now() if beat.task is None and beat.kind != "recap" else []
            if up and BOARD_NOW_MARK not in beat.card:
                # The model cannot see the board: the card shows the lines that bear on this
                # target, so nothing is written or explained twice (TCY C9).
                beat = replace(beat, card=f"{beat.card}\n{board_now_line(up)}")
            if (
                self.learner_told and LEARNER_MARK not in beat.card and beat.task is None
                and not selected_scope
            ):
                beat = replace(beat, card=f"{beat.card}\n{learner_line(self.learner_told)}")
            beat = self.in_language(beat)
            self.last_beat = beat
            self.turn_no += 1
            then = beat.then
            state = self.state
            self._brain(
                "beat",
                kind=beat.kind,
                target=beat.target_id,
                stage=self.stage,
                index=self.index,
                target_stage=state.stage if state is not None else None,
                check=state.check_id or None if state is not None else None,
                then_stage=then.stage if then is not None else None,
                question=then.question if then is not None else self.pending_question,
                board=[item.id for item in beat.board],
                media=[item.id for item in beat.media],
                waits=beat.waits,
                listens=beat.listens,
                grades=beat.grades,
                heading=beat.heading or None,
                max_words=beat.max_words,
                task=beat.task.id if beat.task is not None else None,
                phase=beat.task_phase or None,
                listen_mode=beat.listen_mode or None,
            )
            brain_debug(
                "card",
                session=self.session_id or None,
                turn=self.turn_no,
                kind=beat.kind,
                card=card_text(beat.card),
            )
        return beat

    def _board_now(self) -> list[str]:
        """The board lines that bear on the target on the floor: its own items up, those of
        the targets it needs, and the tutor's own notes and the questions written since it
        began. The whole board is the memory's; a card carries what this turn could repeat."""
        target = self.target
        if target is None:
            return self.board_lines()
        near = {target.id, *target.needs}
        lines: list[str] = []
        for t in self.targets:
            if t.id not in near:
                continue
            for item in self._board_items(t):
                if item.id not in self.revealed:
                    continue
                if item.kind == "note":
                    lines.append(item.text)
                    continue
                if item.title:
                    lines.append(item.title)
                lines += [
                    item.piece_phrase(number)
                    for number in range(1, item.pieces() + 1)
                    if f"{item.id}.{item.piece_token(number)}" in self.revealed
                ]
        notes, questions = self._board_mark
        lines += self._adhoc_texts[notes:]
        lines += self._question_texts[questions:]
        return [" ".join(line.split()) for line in lines if line.strip()]

    def hear(self, text: str) -> None:
        """The learner said ``text``. Only a request for a language changes the lesson's."""
        self.locale = response_locale(self.locale, text)

    def in_language(self, beat: Beat) -> Beat:
        """``beat`` with the lines every card states once: what holds the tutor to the
        learner's own words (``THEIR_WORDS``), then the lesson's language."""
        card = beat.card
        if not card:
            return beat
        if THEIR_WORDS_MARK not in card:
            card = f"{card}\n{THEIR_WORDS}"
        if LANGUAGE_MARK not in card:
            card = f"{card}\n{language_line(self.locale)}"
        return beat if card == beat.card else replace(beat, card=card)

    def offered_examples(self, *moves: Move | None) -> tuple[BoardItem, ...]:
        """The examples in words the moves of one turn talk through (the examples its
        teaching shows, an instance that is only an example), offered for their token, which
        is the example's own id, as a case is (``offered_cases``). The tutor begins the
        sentence that points the learner to it with that token, so the example goes up as
        that sentence is heard, under its own part's heading; the learner reads it there, and
        the tutor says what to notice in it instead of reading it all aloud. One the tutor never
        points to is not drawn: live, 5 Nov 2026 (session e4a587d2), t3c1's example, a chart
        dated 2010, went up at the turn's start, was never mentioned, and stood right above
        t3c2's case, a process with no dates, when the tutor said "the chart up on the
        board"; and t2c2's example, put up as the turn that taught it began, stood under
        t1's part, above t2's heading. An example already up is not offered again. It counts
        as shown once it is drawn (``passage_delivered``)."""
        items: list[BoardItem] = []
        for move in moves:
            if move is None:
                continue
            found = [example for example in move.examples]
            if move.instance is not None and move.shows and not move.raw:
                found.append(move.instance)
            for example in found:
                if example.kind == "picture" or not example.text.strip():
                    continue
                key = " ".join(example.text.split()).casefold()
                if key in self._shown or any(item.id == example.id for item in items):
                    continue
                item = BoardItem(id=example.id, kind="note", text=example.text)
                self._passage_targets[item.id] = move.target.id
                self._passage_previews[item.id] = key
                items.append(item)
        return tuple(items)

    def offered_pictures(
        self, *moves: Move | None,
    ) -> tuple[tuple[str, tuple[Media, ...]], ...]:
        """The document's pictures the moves of one turn talk through as examples, each
        offered for its token, the example's own id, with the images it shows, as an example
        in words is (``offered_examples``): the tutor begins the sentence that points the
        learner to it with that token, and the picture goes up as that sentence is heard,
        under its own part's heading (live, 5 Nov 2026, session 9f706d84, ledger 17.1: M1,
        t4c1's example, went up as the turn began, 43 seconds before the tutor pointed to
        it). Only the pictures of the chunk a move teaches whole (``Move.pointed_pictures``):
        a chunk said in passing has its picture up with the turn. One already pointed to is
        not offered again, and one the turn never points to is not drawn."""
        found: dict[str, tuple[Media, ...]] = {}
        for move in moves:
            if move is None:
                continue
            examples = list(move.examples)
            if move.instance is not None and move.shows and not move.raw:
                examples.append(move.instance)
            pointed = move.pointed_pictures
            for example in examples:
                if example.id not in pointed or example.id in self.revealed or (
                    example.id in found
                ):
                    continue
                media = self._media(example.media)
                if media:
                    found[example.id] = media
                    self._passage_targets[example.id] = move.target.id
        return tuple(found.items())

    def picture_pointed(self, beat: Beat, token: str) -> tuple[Media, ...]:
        """The images of the picture ``beat`` offered for ``token`` (``offered_pictures``),
        now pointed to and counted as up; () for any other token."""
        key = token.strip()
        media = dict(beat.pictures).get(key, ())
        if not media or key in self.revealed:
            return ()
        self.revealed.add(key)
        self._turn_reveals += 1
        self._brain("board", token=key, drawn=key, kind="picture",
                    media=[item.id for item in media])
        return media

    def examples_unsaid(self, beat: Beat) -> tuple[str, ...]:
        """The examples ``beat`` offered that its words never pointed to, pictures among
        them: never drawn."""
        return tuple(
            key for key in (
                *(item.id for item in beat.examples), *(key for key, _ in beat.pictures),
            ) if key not in self.revealed
        )

    def owed_board(self, beat: Beat) -> tuple[BoardItem, ...]:
        """The board items of the chunks ``beat`` taught that its words wrote none of: no
        token of the item's, or of any of its rows, was heard. The turn was heard to its
        end, so its chunks are taught (``_settle``) and code puts these up whole before the
        floor is the learner's (``LiveLesson._put_owed_board``): live, 5 Nov 2026 (session
        e4a587d2, ledger 18.0), t3c1's teaching turn wrote no token, its three items were
        never drawn, the lesson moved on past t3c1, and nothing logged the loss. A list begun
        and left part-written is not among them: its rows not said are logged
        (``list_left``) and its chunk's next card lists them as still to write. A turn that
        asked a personal question in place of its move taught nothing of it."""
        if beat.script or self._followup_beat is beat or beat is self._moved_over:
            return ()
        plan = {item.id for item in self.all_board_items()}
        written = written_aliases(self.all_board_items(), self.revealed)
        return tuple(
            item for item in beat.board
            if item.id in plan and item.id not in written and not any(
                f"{item.id}.{item.piece_token(number)}" in written
                for number in range(1, item.pieces() + 1)
            )
        )

    def write_whole(self, item: BoardItem, beat: Beat, *, why: str) -> set[str]:
        """``item``, owed by ``beat`` (``owed_board``), is written whole by code, every row
        at once, logged ``board_owed`` with ``why`` it goes up now: what it adds to
        ``revealed``, so a draw that fails can take it back."""
        added = {item.id, *(
            f"{item.id}.{item.piece_token(number)}" for number in range(1, item.pieces() + 1)
        )} - self.revealed
        self.revealed |= added
        self._brain("board_owed", item=item.id, kind=item.kind, why=why, beat=beat.kind,
                    target=beat.target_id, text=item.text or item.title or None)
        return added

    def offered_cases(self, *moves: Move | None) -> tuple[BoardItem, ...]:
        """The cases in words the moves of one turn put up (an instance a check works on,
        ``Move.raw``), offered for their token, which is the case's own id. The tutor begins
        the sentence that leads the learner to the case, said right before the question on
        it, with that token, so the case goes up as that sentence is heard, under its own
        part's heading, right above its question (live, 5 Nov 2026, session 99897a8e: a case put
        up at the turn's start had a whole run of notes written under it before its
        question came, 81 seconds later). A case the tutor did not lead to goes up right
        before the question on it, else at the turn's end (``LiveLesson._put_owed_cases``).
        It counts as shown once it is drawn (``passage_delivered``)."""
        items: list[BoardItem] = []
        for move in moves:
            case = move.instance if move is not None else None
            if (
                move is None or case is None or not move.shows or not move.raw
                or case.kind == "picture" or not case.text.strip()
            ):
                continue
            key = " ".join(case.text.split()).casefold()
            if key in self._shown or any(item.id == case.id for item in items):
                continue
            item = BoardItem(id=case.id, kind="note", text=case.text)
            self._passage_targets[item.id] = move.target.id
            self._passage_previews[item.id] = key
            items.append(item)
        return tuple(items)

    def passage_delivered(self, item: BoardItem) -> None:
        """Commit an offered text (an example, a case) only after its board draw succeeds:
        its words are up, and an instance of the plan's is shown."""
        key = " ".join(item.text.split()).casefold()
        if key and self._passage_previews.get(item.id) == key:
            self._shown.add(key)
            if item.id in self._examples:
                self._instances_shown.add(item.id)
            self._brain("passage_delivered", item=item.id)

    def _recap_beat(self, *, preface: str = "", via: str = "plan_end") -> Beat:
        """The wrap-up. ``via`` is why it came (``RECAP_VIA``). Where the lesson stood is
        kept (``_recap_from``) so a request to go somewhere during the recap undoes it from
        there. The targets not finished are carried over to the next lesson."""
        if self.stage in ("recap", "done"):
            if self._recap_from is not None:
                via = str(self._recap_from.get("via", via))
        else:
            if via == "plan_end" and self.wrap_due():
                via = "time"
            self._recap_from = self._recap_position(via)
            self._recap_heard = ""
        if via == "learner_stop" and STOP_PREFACE not in preface:
            preface = f"{STOP_PREFACE}\n{preface}".strip()
        self._brain(
            "recap_reason", via=via, target=self.target.id if self.target else None,
            from_stage=self._recap_from.get("stage") if self._recap_from else None,
            again=self.stage in ("recap", "done") or None,
        )
        carried = set(self._carry_over()) if self.stage not in ("recap", "done") else {
            t.id for t in self.targets if self.states[t.id].flagged("carried_over")
        }
        self.stage = "recap"
        self.floor_open = False
        self.pending_question = ""
        item = self.recap_board()
        states = self.states
        titles = {t.id: title_of(t) for t in self.targets}
        known = [
            titles[t] for t, s in states.items()
            if s.flagged("expert") and s.status == "mastered"
        ]
        strong = [
            titles[t] for t, s in states.items()
            if s.status == "mastered" and not s.flagged("expert")
        ]
        revisit = [
            titles[t] for t, s in states.items()
            if s.status in ("assisted", "shown") or (
                s.status == "skipped" and t not in carried
            )
        ]
        unreached = [
            titles[t] for t, s in states.items() if t in carried
        ]
        limit = int(TEACH["maxEchoes"])
        # The lesson reached its own end: the recap asks what they will practise, and the
        # goodbye comes once they answer. When they asked to finish (a stop, or their choice
        # at the end offer) or the clock ended it, nothing is asked: the goodbye follows the
        # recap at once.
        asks = via == "plan_end"
        return Beat(
            "recap",
            (preface + "\n" if preface else "")
            + recap_card(
                self.blueprint,
                [item],
                self.learner_name,
                strong=strong,
                revisit=revisit,
                unreached=unreached,
                known=known,
                said_well=[e.said for e in self.echoes if e.right][-limit:],
                tripped=[e.said for e in self.echoes if not e.right][-limit:],
                stopped=via == "learner_stop",
                timed_out=via == "time",
                asks=asks,
            )
            + "\nQUESTION EVIDENCE (assisted is supported success, never independent mastery):\n"
            + self.learning_evidence.summary(),
            None,
            board=(item,),
            heading="Wrap-up",
            waits=asks,
            max_words=int(TEACH["recapWordsMax"]) + board_words((item,)),
        )

    # -- the end of the lesson's targets ---------------------------------------------

    def _position(self) -> dict[str, Any]:
        """Where the lesson stands, as the recap keeps it and gives it back."""
        return {
            "index": self.index,
            "stage": self.stage,
            "taskIndex": self.task_index,
            "taskItem": self.task_item,
            "taskPhase": self.task_phase,
            "pendingCheck": self.pending_check,
            "pendingQuestion": self.pending_question,
            "pendingKind": self.pending_kind,
            "pendingDocument": self.pending_document,
            "floorOpen": self.floor_open,
            "offerTask": list(self._offer_task) if self._offer_task is not None else None,
        }

    def _set_position(self, saved: dict[str, Any]) -> None:
        self.index, self.stage = int(saved["index"]), str(saved["stage"])
        self.task_index = int(saved.get("taskIndex", -1))
        self.task_item = int(saved.get("taskItem", 0))
        self.task_phase = str(saved.get("taskPhase", ""))
        self.pending_check = _saved_check(saved)
        self.pending_question = str(saved.get("pendingQuestion", ""))
        self.pending_kind = str(saved.get("pendingKind", ""))
        self.pending_document = bool(saved.get("pendingDocument", False))
        self.floor_open = bool(saved.get("floorOpen", False))
        task = saved.get("offerTask")
        self._offer_task = (
            (int(task[0]), int(task[1]), int(task[2]))
            if isinstance(task, list) and len(task) == 3 else None
        )

    @contextmanager
    def _placed(self, saved: dict[str, Any]) -> Iterator[None]:
        """The lesson at ``saved`` for as long as a question about it is asked, then back."""
        here = self._position()
        self._set_position(saved)
        try:
            yield
        finally:
            self._set_position(here)

    def _recap_position(self, via: str) -> dict[str, Any]:
        """The place a recap keeps to give back: after the lesson's own end or the end
        offer, the end offer; after a stop or the clock, where the learner was."""
        saved = self._position()
        if via not in ("learner_stop", "time"):
            offered = self._offer_task if self.stage == "offer" else self._task_here()
            saved.update(
                stage="offer", taskIndex=-1, taskItem=0, taskPhase="", pendingCheck="",
                pendingQuestion="", pendingKind="", pendingDocument=False,
                offerTask=list(offered) if offered is not None else None,
            )
        saved.update(floorOpen=False, via=via)
        return saved

    def _task_here(self) -> tuple[int, int, int] | None:
        """The last task run on the target the lesson is on, if any."""
        return self._last_task if (
            self._last_task is not None and self._last_task[0] == self.index
        ) else None

    def _skipped_targets(self) -> list[TargetV3]:
        """The targets the learner went past or put aside: skipped by their choice."""
        return [
            t for t in self.targets
            if self.states[t.id].status == "skipped" and (
                self.states[t.id].flagged("moved_on") or not self.states[t.id].flags
            )
        ]

    def _offer(self, task: tuple[int, int, int] | None) -> tuple[str, str]:
        """``(kind, words)``: what the end offer puts beside wrapping up. The targets they
        went past, else another go at the task they last did, else anything to ask."""
        skipped = self._skipped_targets()
        if skipped:
            titles = "; ".join(title_of(t) for t in skipped)
            return "go_back", f"go back to: {titles}"
        if task is not None:
            return "another_go", "have another go at this task"
        return "ask", "ask you anything first"

    def _open_offer(self, *, via: str, put: bool) -> str:
        """The lesson stands at the end offer: nothing more is taught until the learner
        chooses. ``put``: the offer has been asked (its floor is open)."""
        target = self.target
        assert target is not None
        self._clear_task()
        self.stage = "offer"
        kind, offer = self._offer(self._offer_task)
        self.pending_question = f"whether they want to wrap up now or {offer}"
        self.pending_kind, self.pending_document, self.pending_check = "check_in", False, ""
        self.pending_answer = ""
        self.floor_open = put
        self._brain(
            "end_offer", left=target.id,
            skipped=[t.id for t in self._skipped_targets()] or None, offers=kind,
            task=target.tasks[self._offer_task[1]].id if self._offer_task is not None else None,
            via=via,
        )
        return offer

    def _end_offer(self, *, via: str) -> Beat:
        """A move the learner asked for reached the end of the lesson's targets: it asks
        whether they want to wrap up now or something more."""
        self._offer_task = self._task_here()
        self._open_offer(via=via, put=False)
        return self._end_offer_beat()

    def _end_offer_beat(self) -> Beat:
        target = self.target
        assert target is not None
        _kind, offer = self._offer(self._offer_task)
        return Beat(
            END_OFFER,
            end_offer_card(target, offer=offer),
            target.id,
            waits=True,
            allows_praise=False,
            max_words=int(TEACH["engageWordsMax"]),
        )

    def _offer_reply_beat(self, text: str) -> Beat:
        """Their answer to the end offer, read by the model."""
        target = self.target
        assert target is not None
        self.pending_answer = text
        self.floor_open = False
        _kind, offer = self._offer(self._offer_task)
        return Beat(
            OFFER_REPLY,
            offer_reply_card(target, said=text, offer=offer),
            target.id,
            waits=True,
            listens=True,
            allows_praise=False,
            max_words=int(TEACH["reactWordsMax"]) + int(TEACH["engageWordsMax"]),
        )

    def _offered_task(self) -> tuple[int, int, int] | None:
        """The task the end offer's "another go" puts again, when it is on this target."""
        if self._offer_task is None:
            return None
        index, task_no, _item = self._offer_task
        tasks = self.targets[index].tasks
        return self._offer_task if index == self.index and 0 <= task_no < len(tasks) else None

    def _can_offer_another(self) -> bool:
        return (
            self._offered_task() is not None or self._asking_on_request(self.index) is not None
        )

    def _offer_another(self) -> Beat | None:
        """Another go, asked for at the end offer: the task they last did on this target
        again, else this target's own asking past its chunks (the document's own
        questions, then its target check)."""
        offered = self._offered_task()
        if offered is not None:
            _index, task_no, item = offered
            items = len(self.targets[self.index].tasks[task_no].items)
            self.stage = "task"
            self.task_index, self.task_phase = task_no, "choice"
            self.task_item = min(max(0, item), max(0, items - 1))
            return self._task_another()
        return self._ask_on_request(self.index)

    def _goodbye(self) -> Beat:
        """The lesson is over with no turn of its own: the live session says the goodbye."""
        self.stage = "done"
        self.floor_open = False
        self.pending_question = ""
        return Beat(GOODBYE, "", None)

    def _steer_from_recap(self, intent: str, target: str) -> Beat | None:
        """A request read while the recap was being given. A stop ends the lesson; anything
        else that moves puts the lesson back where the recap found it and moves from
        there, once."""
        if intent == "stop":
            self._brain("goodbye", via="stop_in_recap")
            return self._goodbye()
        saved = self._recap_from
        if saved is None or saved.get("via") == "time":
            return None
        here = self._position()
        self._recap_from = None
        self._set_position(saved)
        beat = self._steer(intent, target)
        if beat is None:
            self._set_position(here)
            self._recap_from = saved
            return None
        self._brain(
            "recap_undone", to_target=beat.target_id, intent=intent, via=saved.get("via"),
            moved=beat.kind,
        )
        return beat

    def _after_recap_reply(self, beat: Beat) -> Beat | None:
        """The learner spoke over the recap and asked for no move. After the lesson's own
        end the recap is undone back to the end offer; after a stop the wrap-up owed
        carries on from where they spoke."""
        del beat
        saved = self._recap_from
        if saved is not None and saved.get("via") not in ("learner_stop", "time"):
            self._recap_from = None
            self._set_position(saved)
            self._open_offer(via="recap_undone", put=True)
            self._brain(
                "recap_undone", to_target=self.target.id if self.target else None,
                intent=self.pending_intent, via=saved.get("via"), moved=END_OFFER,
            )
            return None
        heard, self._recap_heard = self._recap_heard, ""
        self._brain("recap_owed", after="reply", heard=bool(heard))
        return self._emit(self._recap_beat(preface=recap_resume_line(heard) if heard else ""))

    def owed_ending(self, failed: Beat | None = None) -> Beat | None:
        """A turn nobody heard while the lesson is ending: what is owed comes now. None
        when the lesson is not ending."""
        if self.stage not in ("recap", "done"):
            return None
        held = self.pending_move()
        if self.stage == "recap" and (failed is None or failed.kind != "recap") and (
            held is None or held.kind != GOODBYE
        ):
            beat = held if held is not None else self._recap_beat()
        else:
            beat = self._goodbye()
        self._brain(
            "ending_owed", owed=beat.kind, failed=failed.kind if failed is not None else None,
        )
        return self._emit(beat)

    # -- the opening -------------------------------------------------------------

    def opening(self) -> Beat:
        """The lesson from its first target with no opening question before it."""
        return self._emit(self._enter(0))  # type: ignore[return-value]

    def open_with(self, question: str, *, greeting: str = "") -> None:
        """The greeting ended on ``question``, about the learner and the task: the lesson
        begins from their answer. ``greeting`` is everything the learner heard before it."""
        self.stage = "opening"
        self.pending_question, self.pending_kind = question, "check_in"
        self.pending_check = ""
        self.greeting = " ".join(greeting.split())
        self.floor_open = True
        self.last_turn_speech = " ".join(f"{self.greeting} {question}".split())

    def note_learner(self, text: str) -> None:
        """Keep what the learner said about themselves: their first words and the latest."""
        said = " ".join(text.split()[: int(MEMORY["maxLineWords"])])
        if not said:
            return
        self.learner_told = [said] if not self.learner_told else [self.learner_told[0], said]

    def note_need(self, target_id: str) -> None:
        """The model read that the difficulty the learner just named is what target
        ``target_id`` is for: their words are kept for its first turn."""
        target_id = target_id.strip().strip("[]()")
        known = {t.id for t in self.targets}
        said = " ".join(self._last_heard.split()[: int(MEMORY["maxLineWords"])])
        if (
            target_id not in known or not said or _engaged(self.states[target_id])
        ):
            self._brain("need_ignored", target=target_id or None)
            return
        self.needs[target_id] = said
        self._brain("need", target=target_id, heard=said)

    @property
    def listening_question(self) -> str:
        """The actual question on the floor, separate from the lesson's position."""
        return self.aside_question if self.aside and self.aside_question else self.pending_question

    def taught_delivered(self, listed: str) -> None:
        """``[[taught: ids]]`` was heard: those targets' ideas were taught early; the lesson
        says so and goes through them quickly when it gets there, skipping none of their
        checks or tasks. Only a target still ahead counts."""
        order = {t.id: at for at, t in enumerate(self.targets)}
        for tid in re.split(r"[,\s]+", listed):
            name = tid.strip()
            at = order.get(name)
            if at is not None and at > self.index:
                self._taught_heard.add(name)
            elif at is not None:
                self._brain("taught_ignored", target=name, reason="not ahead")

    def followup_refused(self, beat: Beat) -> bool:
        """A personal question never displaces the check a turn hands over. Only the cards
        that offer one may end on it in place of their move: an ungraded answer met (ACK)
        and a feeling. On any other turn whose move asks a check, a receipt the model writes
        anyway is refused: the turn's check opens as heard, and the learner's next words
        answer it (live, 5 Nov 2026, session c97eccc0: a response put up t1c2's case and
        asked on it, then added a personal question with its receipt; t1c2k never opened,
        and the learner's right answer went ungraded). The opening (WHERE TO BEGIN) offers
        none: it says what today covers and takes the first step, so a receipt on it is
        refused whatever its move (TCY, 6 Nov 2026: "there is not a clear starting
        point")."""
        if beat.kind == "place":
            return beat.then is not None
        feeling = beat.assessment is not None and beat.assessment.intent == "feeling"
        return (
            beat.then is not None and beat.then.asks
            and beat.kind != "ack" and not feeling
        )

    def followup_delivered(self, beat: Beat, question: str) -> None:
        """Receipt for the model's personal question after it was heard in full."""
        question = " ".join(question.split())
        if not question or self.stage in ("offer", "recap", "done", "task"):
            return
        if self.followup_refused(beat):
            assert beat.then is not None
            self._brain(
                "followup_refused", question=question, beat=beat.kind,
                check=beat.then.check_id or None, reason="the turn hands over its check",
            )
            return
        self.aside = True
        self.aside_question = question
        feeling = (
            beat.assessment.intent == "feeling" if beat.assessment is not None
            else self.pending_intent == "feeling"
        )
        still_open = feeling or (
            beat.decision is not None
            and beat.decision.action in (*_HELP_ACTIONS, "clarify")
        )
        moves_on = not still_open and (beat.kind == "ack" or beat.then is not None)
        self._aside_returns_to_question = not moves_on
        self._aside_then = beat.then if moves_on else None
        self._aside_src = next(
            ((index, move, chain) for card, index, move, chain in self._card_sources
             if card is beat.then),
            None,
        ) if moves_on else None
        self._followup_beat = beat
        self.floor_open = True
        self._brain("followup_delivered", question=question, opening=self.stage == "opening")

    def _opening_response(self, text: str) -> Beat:
        """The learner answered the opening question. Their answer is read privately before
        the turn that meets it (REDESIGN 3.5): this beat holds the place, and
        ``place_beat`` puts the card (the gist and the first move the policy makes there)
        once ``read_opening`` has the claims and credits."""
        self.index = 0
        self.floor_open = False
        self._opening_answer = text
        return Beat(
            "place",
            "TURN CARD — WHERE TO BEGIN\nTheir answer is read privately first; the card "
            "that meets it replaces this one.",
            self.targets[0].id if self.targets else None,
            grades=True,
            listens=True,
            waits=True,
            question=self.pending_question,
            max_words=int(TEACH["reactWordsMax"]),
        )

    # -- presence, replay and the learner's own requests ---------------------------
    def presence_open(self, beat: Beat) -> bool:
        """Whether a greeting, a filler or a fragment answering ``beat`` meets a question of
        the tutor's that is open: the lesson's, the greeting's (the opening question), or the
        one it asked them about themselves that ``beat`` was replying to (graded or not, it
        is presence, never an answer)."""
        if self.stage == "opening":
            return bool(self.pending_question)
        if self.stage != "ask":
            return False
        held = self._aside_answer
        return bool(self.pending_question) or (held is not None and held.get("beat") is beat)

    def wait_on_question(self, intent: str) -> None:
        """A greeting, a check that the tutor is there, a fragment ("I", "Okay."), a remark
        or a few words too short to judge while a lesson question is open: nothing is
        graded and the question is not asked again; it stays open. Presence and a fragment
        get the live session's short scripted line (``LiveLesson.acknowledge_presence``), a
        remark the model's own reply. Their words stay with the answer the question is
        collecting (``answer``) until a turn that answered them is heard: a cut-off answer
        (INTENT more) is joined with their next words."""
        self.floor_open = True
        self._brain("wait", intent=intent, pending_question=self.pending_question or None)

    def _replay_beat(self, scope: str = "") -> Beat | None:
        """"Say that again": the tutor's last words once more, exactly as they were heard.
        A scripted beat: no model call, nothing drawn, and nothing of the lesson moves."""
        said = spoken_sentences(self.last_turn_speech)
        scope = scope.strip().casefold() if scope.strip().casefold() in AGAIN_SCOPES else (
            AGAIN_SCOPES[0]
        )
        if self.stage == "task" and self.task_phase in _ATTEMPTING:
            scope = "all"
        if not said:
            self._brain("replay", scope=scope, chars=0, nothing_said=True)
            return None
        if scope == "all":
            kept = said
        else:
            kept = said[-2:] if said[-1].endswith("?") and len(said) > 1 else said[-1:]
        question = " ".join(self.listening_question.split())
        if (
            question and not kept[-1].endswith("?")
            and question not in " ".join(" ".join(kept).split())
            and not (self.stage == "task" and self.task_phase in _ATTEMPTING)
        ):
            kept = [*kept, question]
        text = " ".join(kept)
        self._brain("replay", scope=scope, chars=len(text), of_turn=self._last_turn_no)
        task = self.task if self.stage == "task" else None
        return Beat(
            "replay",
            "",
            self.target.id if self.target is not None else None,
            script=text,
            task=task,
            task_phase=self.task_phase if task is not None else "",
            task_item=self.task_item if task is not None else 0,
            listen_mode=self.listen_mode(),
        )

    def say_again(self, scope: str = "") -> Beat:
        """The learner asked to hear the tutor's last words again (INTENT again): said once
        more by code, or, when the lesson holds none of them or they asked for the question
        itself, a short turn of the model's own that puts the question again."""
        if self.stage == "task" and self.task is not None and self.task_phase == "grade":
            self.task_phase, self.task_attempt = "perform", ""
            self.pending_answer = ""
        the_question = scope.strip().casefold() == "question" and not (
            self.stage == "task" and self.task is not None and self.task_phase in _ATTEMPTING
        )
        if the_question:
            self._brain("again_question", question=self.listening_question or None)
        beat = None if the_question else self._replay_beat(scope)
        if beat is not None:
            self.floor_open = True
            return self._emit(beat) or beat
        if self.stage == "task" and self.task is not None and self.task_phase in _ATTEMPTING:
            present = self._task_present(
                self.index, self.task_index, item=self.task_item,
                preface="They asked to hear that again: say so in a few words, then this "
                "card as written.",
            )
            return self._emit(present) or present
        question = self.listening_question
        fallback = Beat(
            "ask",
            again_card(question, the_question=the_question),
            self.target.id if self.target is not None else None,
            waits=bool(question),
            allows_praise=False,
            max_words=int(TEACH["engageWordsMax"]),
        )
        return self._emit(fallback) or fallback

    def note_intent(self, intent: str | None) -> None:
        """What the model read in the learner's last words, before the verdict is decided."""
        was = self.pending_intent
        self.pending_intent = intent or ANSWERED
        if self.pending_intent != was:
            self._brain("intent", intent=self.pending_intent, heard=self._last_heard or None)

    def _cited_blocks(self) -> list[tuple[str, str]]:
        """The document's own words for what is on the floor: the blocks the open check
        rests on, else the blocks the chunk being taught cites, else the target's teaching
        sources; ``(block id, text)`` each, in order, when the session holds the source."""
        target = self.target
        if self.source is None or target is None:
            return []
        cites: list[str] = self._open_cites()
        move = self._move
        if not cites and move is not None and move.action == "explain":
            chunk = target.chunk(move.ref)
            cites += chunk.cited_block_ids() if chunk is not None else []
        if not cites:
            cites += [ref.block_id for ref in target.sources if ref.role == "teach"]
        paragraphs = self.source.by_id()
        found = []
        for block in dict.fromkeys(cites):
            paragraph = paragraphs.get(block)
            if paragraph is not None and paragraph.text.strip():
                found.append((block, paragraph.text))
        return found

    def document_blocks(self) -> list[tuple[str, str]]:
        """The document's teaching text, in its own order: every block a target of the
        whole plan teaches, shows as an example or keeps as reference, wherever the lesson
        is (never a practice block, which may hold a task's answer, nor a heading);
        ``(block id, text)`` each, when the session holds the source. The lesson's system
        message holds it, once (``agent_instructions(..., document=...)``), so an exam
        question is answered from the whole document: live, 5 Nov 2026, session c1011c5e
        (ledger 13.1), "if I am silent for 5 seconds at the start, is that okay?" was told
        "today's material gives no rule for five seconds at the start", where P33 says more
        than three seconds of silence stops the recording."""
        if self.source is None:
            return []
        taught = {
            ref.block_id for target in self.targets for ref in target.sources
            if ref.role in ("teach", "example", "reference")
        }
        return [
            (paragraph.id, paragraph.text) for paragraph in self.source.paragraphs
            if paragraph.id in taught and paragraph.kind != "heading" and paragraph.text.strip()
            and block_role(paragraph) != "furniture"
        ]

    def _show_source_beat(self) -> Beat | None:
        """The learner asked to see the material's own words for what is on the floor: the
        cited blocks go up whole before the turn, which points to what matters and carries
        on from where the lesson stands. Nothing moves; an open check stays open."""
        blocks = self._cited_blocks()
        target = self.target
        if not blocks or target is None:
            return None
        items = tuple(
            BoardItem(id=f"src-{block}", kind="note", text=text)
            for block, text in blocks
            if f"src-{block}" not in self.revealed
        )
        self.revealed.update(item.id for item in items)
        for item in items:
            self._shown.add(" ".join(item.text.split()).casefold())
        self._brain("show_source", target=target.id, blocks=[b for b, _ in blocks])
        return Beat(
            "show_source",
            show_source_card(
                target, texts=[text for _, text in blocks],
                question=self.pending_question if self.stage == "ask" else "",
                document=self.pending_document,
            ),
            target.id,
            auto_reveal=items,
            show_first=True,
            waits=self.stage == "ask",
            allows_praise=False,
            max_words=int(TEACH["replyWordsMax"]),
        )

    # -- an answer, assessed --------------------------------------------------------
    #
    # The learner answers the open check. It is assessed privately (the response path,
    # ``response.accept_assessment``); the policy reads the accepted assessment and chooses
    # the response (advance, the hint ladder's move for the miss's class, the answer shown,
    # a clarification) and the move after it; the response beat expresses both. The
    # target's new state is stored before a word is spoken: a miss counts the moment its
    # verdict lands. The document's question with no key is acknowledged.

    def assessment_context(self, beat: Beat) -> dict[str, Any]:
        """The open check's rubric (REDESIGN 3.4): a check written live is judged against
        its criteria (by id) and its material, with no written answer; the document's
        question against the document's own key. Never another check's."""
        check_id = beat.question_id or self.pending_check
        found = self._where(check_id)
        if found is None or found[1] == "task":
            raise ValueError("there is no open check")
        index, kind, check, chunk = found
        owner = self.targets[index]
        state = self.states[owner.id]
        record = state.check(check_id)
        if kind == "check":
            items = tuple({"id": c.id, "says": c.says} for c in check.criteria)
            criteria: tuple[str, ...] = tuple(c.id for c in check.criteria)
            material = chunk.material.text if chunk is not None else target_material(owner)
            question = self.pending_question or (record.question_as_heard if record else "")
            expected, accept, graded, live, key_present = "", (), True, True, True
            instance = self._instance_text(check.uses)
        else:
            key = check.key
            graded = question_graded(check)
            expected = key.expected if key is not None else ""
            accept = tuple(key.accept) if key is not None else ()
            criteria = (
                tuple(key.criteria or ([expected] if expected else accept))
                if key is not None else ()
            )
            items = ()
            material = self._blocks_text(
                [check.block_id, *(key.cites if key is not None else [])],
                chunk.material.text if chunk is not None else target_material(owner),
            )
            question, live, instance = check.prompt, False, ""
            key_present = bool(expected.strip() or accept or criteria)
        opened = tuple(
            {"id": entry.criterion_id, "says": entry.says}
            for entry in self.open_criteria() if entry.check_id != check_id
        )
        # What earlier answers on this check met stays met: the current asking's, and its
        # earlier askings' too, except at a retrieval, which asks it afresh much later.
        before: tuple[str, ...] = ()
        if record is not None:
            earlier = () if state.stage == "retrieval" else record.earlier
            before = tuple(name for name in criteria if name in {*record.met, *earlier})
        says = {str(entry["id"]): str(entry["says"]) for entry in items}
        return {
            "question": question,
            "answer": self.pending_answer,
            "objective": owner.capability,
            "expected": expected,
            "accept": accept,
            "criteria": criteria,
            "criteria_items": items,
            "material": material,
            "instance": instance,
            "live": live,
            "open_criteria": opened,
            "met_before": tuple({"id": name, "says": says.get(name, name)} for name in before),
            "misconceptions": tuple(
                {"id": m.id, "wrongIdea": m.wrong_idea} for m in owner.misconceptions
            ),
            "focus": owner.focus,
            "misconception": "",
            "hint": "",
            "graded": graded,
            "attempt": (record.attempts if record is not None else 0) + 1,
            "final": False,
            "assisted": self.learning_evidence.has_assistance(check_id),
            "key_present": key_present,
            "question_id": check_id,
            "target_id": owner.id,
        }

    def respond(
        self, beat: Beat, assessment: Assessment, context: dict[str, Any], *,
        also_asked: str | None = None,
    ) -> Beat:
        """The open check's answer is accepted: the policy's response (the ladder's rung
        after a miss, REDESIGN 3.6) and the move after it, as one RESPOND card. Recovery
        re-expresses the decision already accepted for this same submission, without asking
        the policy again; so does a held decision kept over words added before its feedback
        was heard, whose question or aside (``also_asked``) the turn answers first."""
        from tutor_agent.lesson.prompts import respond_card

        check_id = str(context["question_id"])
        found = self._where(check_id)
        assert found is not None
        index = found[0]
        owner = self.targets[index]
        if also_asked is None:
            also_asked = assessment.learner_question
        saved = self.accepted_assessment(context)
        if saved is not None and saved[3] is not None:
            assessment, decision, context, move = saved  # type: ignore[assignment]
        else:
            move = self._policy_move(index, Evidence.answer(check_id, assessment), peek=True)
            decision = move.decision or choose_action(
                assessment, attempt=context["attempt"], assisted=context["assisted"],
                graded=context["graded"],
            )
        self._move = move
        self._last_decision_result = decision.result
        inputs = _plain(move.card_inputs)
        feedback = inputs.get("feedback") or {}
        then: Move | None = None
        goes_on = False
        taught: Move | None = None
        if decision.action in (*_HELP_ACTIONS, "clarify"):
            # The same check stays open: the help, then their turn on it.
            self._plan = _Plan(index)
        else:
            teach = inputs.get("teach")
            if isinstance(teach, dict) and decision.action == "acknowledge":
                # A first try that missed it: the response teaches the chunk from it.
                chunk_id = str((teach.get("chunk") or {}).get("id", ""))
                taught = self._entered(self._card_move(index, replace(
                    move, action="explain", check_id=None, ref=chunk_id, card_inputs=teach,
                )))
            then, goes_on = self._next_after(index, move)
            if then is not None and then.target.id == owner.id:
                then = self._entered(then)
        shown = inputs.get("answer") or {}
        wrong = inputs.get("misconception") or {}
        # The policy says when the check was asked before its teaching (an entry or a
        # check-first asking): the card meets the answer as that.
        first = bool(inputs.get("first"))
        card = respond_card(
            owner,
            action=decision.action,
            verdict=decision.verdict,
            intent=assessment.intent,
            praise=decision.praise_allowed,
            rung=move.rung,
            asked=str(context["question"]),
            answer=str(context["answer"]),
            met=assessment.met_criteria,
            missing=assessment.missing_criteria,
            criteria={str(c["id"]): str(c["says"]) for c in context.get("criteria_items", ())},
            material=str(shown.get("material", "")) or str(context.get("material", "")),
            misconception=str(wrong.get("wrongIdea", "")) if isinstance(wrong, dict) else "",
            answer_shown=str(shown.get("expected", "")),
            recast=str(inputs.get("recast", "")) or str(feedback.get("recast", "")),
            first=first and decision.action in ("advance", "acknowledge"),
            document=self.pending_document,
            also_asked=also_asked or "",
            then=then,
            goes_on=goes_on,
            taught=taught,
            held=self._held_back(index, found[3].id) if found[3] is not None else (),
            remedy=inputs.get("remedy"),
        )
        lead = "Answer what they also asked, then express" if also_asked else "Express"
        card += f"\nLENGTH: {lead} only the selected action above, briefly. Follow only its " \
            "specified question, if any. No extra explanation, second task or summary."
        self.side_question = also_asked or ""
        teaches = then is not None and decision.action not in _HELP_ACTIONS
        parts = tuple(card for card in (taught, then if teaches else None) if card is not None)
        cases = self.offered_cases(*parts)
        selected = replace(
            beat, card=card, assessment=assessment, decision=decision,
            question_id=check_id, question=str(context["question"]),
            assisted=context["assisted"], graded_question=context["graded"],
            allows_praise=decision.praise_allowed, then=then, policy=move, taught=taught,
            board=(
                *(taught.board if taught is not None else ()),
                *(then.board if then is not None else ()),
            ),
            media=(
                *(taught.media if taught is not None else ()),
                *(then.media if then is not None else ()),
            ),
            cases=cases,
            examples=self.offered_examples(*parts),
            pictures=self.offered_pictures(*parts),
            heading=title_of(then.target) if teaches and then is not None and then.first else "",
            max_words=self._turn_words(
                then, int(TEACH["feedbackWordsMax"]) + (taught.max_words if taught else 0),
            ),
        )
        selected = self.accept_response(selected, context)
        return self._emit(selected) or selected

    def _next_after(self, index: int, move: PolicyMove) -> tuple[Move | None, bool]:
        """What the turn that closes a check goes on to in the same turn, decided now
        (``card_inputs["next"]``), and whether the lesson goes on past it. A response
        teaches no chunk whole after it: it goes on only to an asking, put whole (the next
        chunk's case and its check, after any brief chunks that lead to them; the next
        check it opened; the document's question; the target check), or, when the target
        closed, the next target's first asking. Anything else (a chunk to teach, a task,
        brief chunks that lead to no asking) is the next turn's, and this one ends on its
        response: (None, True). (None, False): the teaching ends here. The moves are the
        turn's plan, stored once it is heard."""
        upcoming = move.card_inputs.get("next", {})
        action = str(upcoming.get("action", ""))
        # The card is built from the next move's own inputs, which ``next`` carries.
        inputs = {
            key: value for key, value in upcoming.items()
            if key not in ("action", "stage", "checkId", "ref")
        }
        self._plan = _Plan(index)
        if action in _TEACHING:
            delivery = replace(move, action=action, check_id=None, card_inputs=inputs)
            if self._teaches(index, delivery):
                return None, True
            chain, ends = self._fold(index, delivery, taught=True)
            if not ends:
                # Brief chunks that end the target lead into the next target's first
                # asking, when it has one that teaches nothing whole.
                lead = self._lead_on(index, (delivery, *chain), taught=True)
                if lead is None:
                    return None, True
                following, first, folded, closing = lead
                self._plan = _Plan(following, (*chain, closing, first, *folded))
                return self._lead_on_card(index, (delivery, *chain), following, first,
                                          folded)[0], True
            self._plan = _Plan(index, chain)
            return self._card_move(index, delivery, chain=chain), True
        asked = replace(move, action="ask", card_inputs=inputs)
        if action == "ask" and move.check_id and not self._is_task_move(asked):
            return self._card_move(index, asked), True
        if action != "close":
            return None, True
        if self.wrap_due():
            return None, False
        # The target this answer closes is closed in the state the policy chose, which is
        # stored only once the feedback is heard: the next target is picked from that.
        closed = {move.state.target_id: move.state}
        pick = self.session.next_target(
            self.targets, {**self.states, **closed}, self._clock_view(), self._prefs(closed),
        )
        if pick.target_id is None:
            return None, False
        if pick.mode != "teach" or pick.states:
            return None, True
        following = self.targets.index(next(t for t in self.targets if t.id == pick.target_id))
        first = self._policy_move(following, None, peek=True, closing=closed)
        if first.closes or (first.action == "ask" and self._is_task_move(first)):
            return None, True
        chain: tuple[PolicyMove, ...] = ()
        if first.action in _TEACHING:
            if self._teaches(following, first):
                return None, True
            chain, ends = self._fold(following, first, taught=True)
            if not ends:
                # The next target is said wholly in passing: it leads into the one after's
                # first asking, when that has one that teaches nothing whole.
                lead = self._lead_on(following, (first, *chain), taught=True,
                                     states={move.state.target_id: move.state})
                if lead is None:
                    return None, True
                after, opens, folded, closing = lead
                self._plan = _Plan(after, (first, *chain, closing, opens, *folded))
                return self._lead_on_card(following, (first, *chain), after, opens,
                                          folded)[0], True
        self._plan = _Plan(following, (first, *chain))
        return self._card_move(following, first, chain=chain), True

    def _hand_over(self, then: Move, heard: str, *, cut: bool) -> None:
        """The turn handed the floor over on ``then``'s question, or, when the fidelity
        guard cut that question before it was heard (a live check's), handed nothing over:
        no check opens on a sentence of teaching, the floor stays closed, and the ask
        repair puts the check on its own (``resume_question``)."""
        if not cut:
            self._open(then, heard)
            return
        self.index = then.number - 1
        self.floor_open = False
        self._unasked = then
        self._brain("check_unheard", target=then.target.id, check=then.check_id)

    def open_unasked(self) -> bool:
        """The ask repair's own question was cut too: the floor opens on the check all the
        same, with no question heard, so the learner's next words are read against it and
        a quiet floor hears the listening line. Code words no question of its own. False
        when no check waits to be asked."""
        move = self._unasked
        if move is None or not move.asks:
            return False
        self._open(move)
        return self.floor_open

    def _tries(self, move: Move) -> Move:
        """``move``, a turn that teaches a chunk whole that nothing asks on, ending on the
        chunk's guided go (the policy's ``guide``, ``Move.tries``): the floor is handed back
        on it, never running into the next chunk's teaching. A floor holds one chunk taught
        whole (ab-confirm3, DI tcy-feedback: seven of t8's unchecked chunks ran on in one
        933-word floor). It stands for the card it replaces."""
        tried = replace(move, tries=True)
        self._card_sources = [
            (tried if card is move else card, index, policy, chain)
            for card, index, policy, chain in self._card_sources
        ]
        return tried

    def _open_try(self, plan: _Plan, heard: str) -> None:
        """A chunk taught with nothing to check handed the floor back on ``heard``, its
        guided go: their words are met and never graded (``TRY``), and the guided go is
        received once that reply is heard, so the next chunk is taught in a floor of its
        own."""
        self.index = plan.index
        self._plan = _Plan(plan.index, (), plan.delivered)
        self.stage = "ask"
        self.floor_open = True
        self.pending_check, self.pending_document = "", False
        self.pending_question, self.pending_kind = heard, TRY
        self._brain("try_opened", target=self.targets[plan.index].id, chunk=plan.delivered,
                    question=heard)

    def _try_reply(self, text: str) -> Beat:
        """Their go on a chunk's guided go: worked through with them (``guide_reply_card``:
        their go built on, the example finished together, a wrong idea put right; nothing
        graded, no praise, no question), and the lesson goes on in a turn of its own once
        it is heard (``_plan``)."""
        from tutor_agent.lesson.prompts import guide_reply_card

        plan = self._plan if self._plan is not None else _Plan(self.index)
        self._plan = plan
        owner = self.targets[plan.index]
        return Beat(
            "ack",
            guide_reply_card(owner, asked=self.pending_question, answer=text),
            owner.id,
            listens=True,
            waits=True,
            allows_praise=False,
            max_words=int(TEACH["reactWordsMax"]),
        )

    def _settle(self, beat: Beat, raw: str = "") -> Beat | None:
        """A turn that expressed the plan's moves has been heard: they are stored, and the
        floor is the learner's on the check the turn ended on; otherwise the lesson goes on
        to the move after them. ``raw`` is the turn as heard: a check written live opens
        with the question the tutor wrote in it (REDESIGN 3.3); a check whose question the
        fidelity guard cut before it was heard opens nothing (``_hand_over``)."""
        plan, self._plan = self._plan, None
        then = beat.then
        tries = then is not None and then.tries
        cut = self._question_cut and then is not None and (then.check is not None or tries)
        heard = (
            self._heard_question(raw, self.case_words(beat), self.case_points(beat))
            if then is not None and (then.check is not None or tries) and not cut else ""
        )
        if then is not None and then.instance is not None and then.shows and then.raw and (
            not cut or then.instance.id in self.revealed
        ):
            # A case is up by the time the floor opens on it (``LiveLesson._put_owed_cases``);
            # an example is shown once it is drawn (``passage_delivered``). A turn whose
            # question was cut opened no floor: its case is shown once it is drawn.
            self._instances_shown.add(then.instance.id)
        if then is None or not then.asks or cut:
            # The check answered is closed: nothing is on the floor until the next one.
            self.pending_check, self.pending_question, self.pending_kind = "", "", ""
            self.pending_document = False
        if plan is None:
            if then is not None and then.asks:
                self._hand_over(then, heard, cut=cut)
            return None
        # The opening's first step has been heard: nothing of it is carried on any more.
        self._opening_heard = ""
        self.index = plan.index
        for move in plan.moves:
            self.states[move.state.target_id] = move.state
            self._recredit(move.state.target_id)
            self._move = move
            self._brain(
                "policy_move", target=move.state.target_id, evidence="heard", stage=move.stage,
                check=move.check_id, action=move.action, status=move.state.status,
            )
        if then is not None and then.asks:
            self._hand_over(then, heard, cut=cut)
            return None
        if tries and heard and plan.delivered:
            # The chunk taught with nothing to check ended on its guided go: the floor is
            # theirs, and the lesson goes on once their go is met.
            self._open_try(plan, heard)
            return None
        if plan.delivered:
            return self._emit(self._go_on(plan.index, Evidence.delivered(plan.delivered)))
        state = self.states[self.targets[plan.index].id]
        if state.done:
            return self._emit(self._target_done(plan.index))
        if state.check_id and any(
            task.id == state.check_id for task in self.targets[plan.index].tasks
        ):
            return self._emit(self._task_for(plan.index, state.check_id))
        return self._emit(self._go_on(plan.index, None))

    def _record_assessment(
        self, beat: Beat, assessment: Assessment, decision: TeachingDecision,
        *, delivered: bool = True,
    ) -> None:
        """The question-level ledger for the session record, beside the policy's state."""
        context = self.assessment_context(beat)
        self.learning_evidence.record(
            beat.question_id or context["question_id"],
            context["target_id"],
            beat.question or context["question"],
            assessment,
            replace(decision, result="unassessed")
            if not delivered and decision.result == "shown" else decision,
            assisted=beat.assisted or context["assisted"],
            graded=context["graded"] if beat.graded_question is None else beat.graded_question,
            provides_assistance=delivered,
        )

    def accepted_assessment(
        self, context: dict[str, Any],
    ) -> tuple[Assessment, TeachingDecision, dict[str, Any], PolicyMove | None] | None:
        """The accepted decision for this still-pending submission, including recovery."""
        saved = self._accepted_response
        if saved is None or not isinstance(saved.get("context"), dict):
            return None
        original = saved["context"]
        if any(original.get(key) != context.get(key) for key in ("question_id", "answer")):
            return None
        try:
            value = dict(saved["assessment"])
            for key in ("met_criteria", "missing_criteria"):
                value[key] = tuple(value.get(key, ()))
            assessment = Assessment(**value)
            decision = TeachingDecision(**saved["decision"])
            owner = self.check_target(str(original["question_id"]))
            move = saved.get("move") or {}
            if owner is None:
                # A task attempt's: the task runner, not the policy, moves on from it.
                return assessment, decision, {**context, **original}, None
            state = TargetState.from_json(move.get("state")) or self.states[owner.id]
            policy = PolicyMove(
                stage=str(move.get("stage", state.stage)),
                check_id=move.get("check_id"),
                action=str(move.get("action", decision.action)),
                card_inputs=dict(move.get("card_inputs", {})),
                state=state,
                decision=decision,
                ref=str(move.get("ref", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None
        return assessment, decision, {**context, **original}, policy

    def held_assessment(
        self, context: dict[str, Any],
    ) -> tuple[Assessment, TeachingDecision, dict[str, Any]] | None:
        """The decision held while words added before its feedback was heard are read
        (``_on_learner``), when it is on this question: its assessment, decision and the
        context it was taken in (the answer as it was then)."""
        held = self._held_response
        if held is None or not isinstance(held.get("context"), dict):
            return None
        original = held["context"]
        if original.get("question_id") != context.get("question_id"):
            return None
        try:
            value = dict(held["assessment"])
            for key in ("met_criteria", "missing_criteria"):
                value[key] = tuple(value.get(key, ()))
            assessment = Assessment(**value)
            decision = TeachingDecision(**held["decision"])
        except (KeyError, TypeError, ValueError):
            return None
        return assessment, decision, {**context, **original}

    def keep_held(self, why: str) -> None:
        """The held decision stands as it was taken: it is the open decision again, with the
        policy's move it chose (it counts, and the target moves, once its feedback is
        heard), on the answer as it was then."""
        held, self._held_response = self._held_response, None
        self._held_beat = None
        if held is None:
            return
        self._accepted_response = held
        self.pending_answer = str(held.get("context", {}).get("answer", self.pending_answer))
        if why != "answer" and self._held_parts:
            # A question or an aside of their own is its own turn, never part of the answer
            # the open question collects.
            self.answer.keep_first(self._held_parts)
        self._held_parts = 0
        self._brain(
            "answer_kept", why=why, verdict=held.get("assessment", {}).get("verdict"),
            added=self.added_words or None,
        )

    def count_held(self, why: str) -> None:
        """The held decision stands and counts now, the target moving where the policy put
        it: the learner moved the lesson on over its feedback."""
        held, beat = self._held_response, self._held_beat
        self._held_response, self._held_beat, self._held_parts = None, None, 0
        if held is None or beat is None:
            return
        self._accepted_response = held
        self._brain("answer_kept", why=why, verdict=held.get("assessment", {}).get("verdict"))
        self.count_accepted(beat)

    def drop_held(self) -> None:
        """Their added words went on with the answer: the whole is the answer, and the
        decision on its first part is set aside."""
        self._held_response, self._held_beat, self._held_parts = None, None, 0

    def accept_response(self, beat: Beat, context: dict[str, Any]) -> Beat:
        """Freeze an accepted decision once, before speech (checkpointed: a resume
        expresses it again and never assesses the same words twice). The attempt counts,
        and the target's state the policy chose moves, only once its feedback has been
        heard (``count_accepted``): words that arrive before that join the answer, which
        is assessed again (``_on_learner``)."""
        if beat.attempt_recorded:
            return beat
        assessment, decision = beat.assessment, beat.decision
        if assessment is None or decision is None or not decision.counts_attempt:
            return beat
        if self.accepted_assessment(context) is not None:
            return replace(beat, attempt_recorded=True)
        move = beat.policy
        self._accepted_response = {
            "context": {key: value for key, value in context.items() if key != "task"},
            "assessment": asdict(assessment),
            "decision": asdict(decision),
            "move": {
                "stage": move.stage, "check_id": move.check_id, "action": move.action,
                "card_inputs": _plain(move.card_inputs), "ref": move.ref,
                "state": move.state.to_json(),
            } if move is not None else None,
            "counted": False,
        }
        self._brain(
            "attempt_accepted", question_id=beat.question_id,
            verdict=assessment.verdict, action=decision.action,
        )
        return replace(beat, attempt_recorded=True)

    @property
    def answer_open(self) -> bool:
        """An accepted decision whose feedback nobody has heard yet: the learner's words that
        arrive now are more of the same answer."""
        saved = self._accepted_response
        return saved is not None and not saved.get("counted", True)

    def count_accepted(self, beat: Beat) -> None:
        """The feedback on an accepted attempt was heard: the attempt counts now, once. The
        ledger records it and the target's state moves to where the policy put it."""
        saved = self._accepted_response
        if (
            saved is None or saved.get("counted", True) or not beat.attempt_recorded
            or beat.assessment is None or beat.decision is None
            or saved.get("context", {}).get("question_id") != beat.question_id
            or _as_json(saved.get("assessment")) != _as_json(asdict(beat.assessment))
            or _as_json(saved.get("decision")) != _as_json(asdict(beat.decision))
        ):
            return  # not the decision still open: an earlier turn's late receipt
        saved["counted"] = True
        # Its feedback was heard: what they say next is a new answer.
        self.answer.close()
        if beat.task is not None:
            self._record_task(beat, delivered=False)
        else:
            if beat.policy is not None:
                self.states[beat.policy.state.target_id] = beat.policy.state
                self._recredit(beat.policy.state.target_id)
            self._record_assessment(beat, beat.assessment, beat.decision, delivered=False)
        self._brain(
            "attempt_counted", question_id=beat.question_id,
            verdict=beat.assessment.verdict, action=beat.decision.action,
        )

    def feedback_delivered(
        self, beat: Beat, *, assistance: bool = False, answer: bool = False,
    ) -> None:
        """Apply an audio/board delivery receipt without assessing or spending a second
        attempt. Help or an answer that reached the learner is feedback heard: the attempt it
        answers counts now, once (``count_accepted``)."""
        if not beat.question_id:
            return
        if answer or assistance:
            self.count_accepted(beat)
        if answer:
            self.learning_evidence.mark_shown(beat.question_id)
        elif assistance:
            self.learning_evidence.mark_assisted(beat.question_id)
        else:
            return
        self._brain(
            "feedback_delivered", question_id=beat.question_id,
            assistance=assistance or answer, answer=answer,
        )

    def _remember(self, right: bool, asked: str = "") -> None:
        """Keep the learner's own answer, right or not, to come back to later, with the
        question it answered as they heard it."""
        target = self.check_target(self.pending_check) or self.target
        words = self.pending_answer.split()
        if target is None or len(words) < int(TEACH["minAnswerWords"]):
            return
        said = " ".join(words[: int(TEACH["maxEchoWords"])])
        self.echoes.append(Echo(title_of(target), said, right, " ".join(asked.split())))

    # -- events ------------------------------------------------------------

    def names(self, speech: str) -> bool:
        """Whether ``speech`` says the learner's name."""
        wanted = self.learner_name.casefold()
        return bool(wanted) and any(w.casefold() == wanted for w in _NAME_WORD.findall(speech))

    def decide(self, verdict: str | None, beat: Beat | None = None) -> str:
        """The verdict that counts, logged against what the model said."""
        aside = self.aside
        kept = self._decide(verdict, beat)
        key = (self.turn_no, verdict, kept, beat.kind if beat is not None else None)
        if key == self._verdict_logged:
            return kept
        self._verdict_logged = key
        self._brain(
            "verdict",
            said=verdict or "none",
            kept=kept,
            beat=beat.kind if beat is not None else None,
            intent=self.pending_intent,
            stage=self.stage,
            aside=aside,
            assessed=(
                beat.assessment.verdict
                if beat is not None and beat.assessment is not None
                else None
            ),
            overruled=kept != (verdict or "question"),
        )
        return kept

    def _decide(self, verdict: str | None, beat: Beat | None = None) -> str:
        """The verdict that counts: the private assessment's, when the beat has one. A turn
        with none grades nothing: an acknowledgement is met, anything else keeps the check
        open. An answer to the tutor's own question about the learner is met, never
        graded."""
        if self.aside:
            self.aside = False
            return "question"
        if beat is not None and beat.assessment is not None:
            accepted = (
                beat.decision.verdict if beat.decision is not None else beat.assessment.verdict
            )
            return "question" if accepted == "uncertain" else accepted
        del verdict
        return "correct" if beat is not None and beat.kind == "ack" else "question"

    def _acknowledged(self, beat: Beat) -> None:
        """An answer to the document's question with no key was met: the target's state
        moves to where the policy put it (the question answered, the move after it
        planned)."""
        move = beat.policy
        if move is not None and beat.question_id and move.decision is not None:
            self.states[move.state.target_id] = move.state
            self._recredit(move.state.target_id)

    def _followed_up(self, beat: Beat, speech: str) -> TurnResult:
        """A turn that ended on a personal follow-up: its accepted verdict is reported, and
        where the lesson goes waits for the learner's answer to that question."""
        decision = beat.decision
        if beat.assessment is None or decision is None:
            if beat.kind == "ack" and self.pending_answer:
                self.note_learner(self.pending_answer)
            if beat.kind == "ack" and not self._aside_returns_to_question:
                self._acknowledged(beat)
            return TurnResult(speech)
        self._last_decision_result = decision.result
        if decision.action == "acknowledge":
            self.note_learner(self.pending_answer)
        praise = decision.praise_allowed and beat.allows_praise and decision.verdict == "correct"
        return TurnResult(speech, decision.verdict, praise_allowed=praise)

    def _after_policy(
        self, beat: Beat, raw: str, *, interrupted: bool,
    ) -> tuple[TurnResult, Beat | None]:
        """The selected feedback was spoken. The speaker expressed an accepted decision and
        had no grading authority; where the lesson goes is the policy's plan."""
        assessment = beat.assessment
        decision = beat.decision
        assert assessment is not None and decision is not None
        self._brain(
            "policy",
            action=decision.action,
            verdict=decision.verdict,
            assessed=assessment.verdict,
            reason=assessment.reason,
            intent=assessment.intent,
            met=len(assessment.met_criteria),
            missing=len(assessment.missing_criteria),
            misconception=assessment.misconception or None,
            counts_attempt=decision.counts_attempt,
            praise=decision.praise_allowed,
            result=decision.result,
            interrupted=interrupted,
            beat=beat.kind,
        )
        self._last_decision_result = decision.result
        speech = speech_of(raw, graded=beat.grades)
        if interrupted:
            # The feedback was not heard: the attempt is not counted, and their next words
            # are more of the same answer (``answer``, left open).
            self.floor_open = True
            return TurnResult(speech), None
        speech_result = TurnResult(speech, "question")
        if assessment.intent == "feeling" and self.pending_question and self.stage == "ask":
            # They shared how they feel: the turn met it and asked them about it. Their
            # next words answer that question, not the check's; nothing is graded.
            self.aside = True
            self._aside_returns_to_question = True
            self._aside_then = None
            self.floor_open = True
            return speech_result, None
        if not beat.attempt_recorded and decision.counts_attempt:
            self._record_assessment(beat, assessment, decision)
        praise = decision.praise_allowed and beat.allows_praise and decision.verdict == "correct"
        result = TurnResult(speech, decision.verdict, praise_allowed=praise)
        if decision.action == "clarify":
            self._plan = None
            self.floor_open = True
            return result, None
        if decision.action == "acknowledge":
            self.note_learner(self.pending_answer)
        else:
            self._remember(decision.verdict == "correct", beat.question)
        if decision.action in _HELP_ACTIONS:
            # The help was given and the turn ended on the check the policy left open: the
            # same one, put again.
            self._plan = None
            state = self.states[beat.policy.state.target_id] if beat.policy is not None else None
            if beat.then is not None and beat.then.asks:
                self._open(beat.then, self._heard_question(
                    raw, self.case_words(beat), self.case_points(beat),
                ))
            elif state is not None and state.check_id:
                self.pending_check = state.check_id
                self.stage = "ask"
                self.floor_open = True
            return result, None
        return result, self._settle(beat, raw)

    def after_tutor(
        self, beat: Beat, raw: str, *, interrupted: bool = False, asked: bool = True,
        said: str = "",
    ) -> tuple[TurnResult, Beat | None]:
        """A tutor turn has been spoken. Returns what it meant and the next beat (or None:
        wait). ``asked`` False: the turn's hand-over question was cut before it was heard
        (the live fidelity guard), so a check it was to hand over opens nothing and the ask
        repair puts it (``resume_question``). ``said``: the turn as the voice said it with
        its marks in place (the live stream's text), when ``raw`` is the transcript with
        them stripped: the question it handed over on is read from it, as its question
        line was, so the check opens on the line's asking (``_heard_question``)."""
        before = (self.index, self.stage, len(self.taught_ahead), self.names_used)
        expected = self._pending_expected() if beat.grades else ""
        self._last_decision_result = ""
        decision = beat.decision
        if decision is not None and beat.attempt_recorded:
            delivered = bool(" ".join(spoken_sentences(speech_of(raw, graded=beat.grades))))
            if decision.action in _SUPPORT_ACTIONS and not delivered:
                interrupted = True
            if not interrupted:
                # Its feedback was heard: the attempt counts now, once.
                self.count_accepted(beat)
            support = decision.action in _SUPPORT_ACTIONS
            self.feedback_delivered(
                beat, assistance=delivered and not interrupted and support,
                answer=delivered and not interrupted and decision.action == "correct",
            )
        self._question_cut = not asked
        self._said_marked = said if not interrupted else ""
        try:
            result, next_beat = self._after_tutor(beat, raw, interrupted=interrupted)
        finally:
            self._question_cut = False
            self._said_marked = ""
        if not interrupted:
            self._accepted_response = None
            if not beat.script:
                # Heard to its end: a move it carried on is whole again.
                self._move_heard = ""
            if not result.suppressed and not beat.script:
                # A turn of the tutor's was heard to its end: whatever the learner says
                # next is a new answer. A line said for presence, and a replay of the
                # tutor's words, answered nothing of theirs and close nothing.
                self.answer.close()
        elif self.heard_in_part(beat, raw):
            # A turn with no verdict that they heard some of answered what they had said:
            # their words over it are a turn of their own, never more of the answer it was
            # meeting (live, 6 Nov 2026: c63a6205's opening met their answer again from its
            # start three times, each time with their latest words joined to it).
            self.answer.close()
        explained = ""
        if len(self.taught_ahead) != before[2]:
            explained = "taught_ahead"
        elif beat.grades and self._last_decision_result == "shown" and expected:
            explained = "shown"
        self.last_turn_explained = explained
        attempting = beat.task is not None and beat.task_phase in ("prepare", "perform")
        if explained and not interrupted and not attempting and self._turn_reveals == 0:
            self._brain(
                "code_note", why=explained, written=False, beat=beat.kind,
                reason="nothing goes on the board unspoken",
            )
        self._brain(
            "spoken",
            beat=beat.kind,
            target=beat.target_id,
            interrupted=interrupted,
            chars=len(result.speech),
            verdict=result.verdict,
            praise=result.praise_allowed,
            suppressed=result.suppressed,
            next=next_beat.kind if next_beat is not None else "wait",
            next_target=next_beat.target_id if next_beat is not None else None,
            floor_open=self.floor_open,
            stage=self.stage,
            index=self.index,
            moved=(self.index, self.stage) != before[:2],
            taught_ahead=sorted(self.taught_ahead) if len(self.taught_ahead) != before[2] else None,
            named=self.names_used if self.names_used != before[3] else None,
            pending_question=self.pending_question or None,
        )
        brain_debug(
            "spoken_text",
            session=self.session_id or None,
            turn=self.turn_no,
            text=card_text(result.speech),
        )
        return result, next_beat

    def heard_in_part(self, beat: Beat, raw: str) -> bool:
        """``beat`` was spoken over after some of it was heard, and it held no verdict (the
        place turn, an ACK, a reply, teaching): it answered what the learner had said, so
        the answer it met is closed. Feedback on a verdict spoken over keeps the answer
        open: the decision is held and the whole answer judged (``answer_open``). A turn
        cut before any of it was heard answered nothing."""
        return (
            beat.decision is None and not beat.script
            and bool(voiced(speech_of(raw, graded=beat.grades)).strip())
        )

    def spoken_over(self, beat: Beat, heard: str) -> None:
        """The learner's words arrived while ``beat`` was still being spoken, before its
        end was settled: ``heard`` is what they had heard of it (the captions released in
        time with the voice, ``LiveLesson.audible``). The turn that answers them carries
        the move on from there (``_carry_heard``)."""
        self._carry_heard(beat, " ".join(voiced(heard).split()))

    def _carry_heard(self, beat: Beat, heard: str) -> None:
        """A move the learner spoke over (a teaching turn, a check, a reply that picked it
        back up) is carried on from what they heard of it, never said again from the top
        (TCY #10; live, 10 Nov 2026: a teaching turn spoken over was said again from its
        start). A reply's words add to what was heard of the move it carries on."""
        if not heard or beat.then is None or beat.kind not in _CARRIED or beat.script:
            return
        self._move_heard = (
            " ".join(f"{self._move_heard} {heard}".split()) if beat.kind == "reply" else heard
        )
        self._brain("move_spoken_over", beat=beat.kind, target=beat.target_id,
                    heard_chars=len(heard))

    def _end_opening(self, beat: Beat, heard: str) -> None:
        """The place turn was spoken over after they heard some of it: their opening answer
        was met, so the greeting's question is closed and the lesson has begun. The turn's
        first move stands (``_plan``); what they say now is answered, and the turn that
        answers it carries the opening on from what they heard (``reply_card``'s
        ``opening``): what today covers, if they have not heard it, and the first step.
        Nothing of the opening starts again."""
        if self._opening_answer and self.pending_intent in ("answer", "feeling", "dont_know"):
            self.note_learner(self._opening_answer)
        self._opening_answer = ""
        self.pending_question, self.pending_kind = "", ""
        self.pending_check = ""
        self.pending_document = False
        self.floor_open = False
        self.stage = "teach"
        self.gist_said = True
        self._opening_heard = " ".join(heard.split())
        self._brain("opening_spoken_over", target=beat.target_id, heard_chars=len(heard))

    def _after_tutor(
        self, beat: Beat, raw: str, *, interrupted: bool = False
    ) -> tuple[TurnResult, Beat | None]:
        if beat.script:
            # The tutor's last words said once more by code (a replay): nothing moved.
            return TurnResult(beat.script), None
        if beat.listens and not interrupted and (
            beat.assessment.intent if beat.assessment is not None else parse_intent(raw)[0]
        ) == "again":
            self.note_intent("again")
            scope = (
                beat.assessment.navigation_target if beat.assessment is not None
                else parse_intent_target(raw)
            )
            return TurnResult("", "question", suppressed=True), self.say_again(scope)
        plain_speech = speech_of(raw, graded=beat.grades)
        said = spoken_sentences(plain_speech)
        if said or not beat.card:
            self._last_said = said[-int(TEACH["lastSaidSentences"]) :] if said else (
                self._last_said
            )
        else:
            self._last_said = []
        self._spoken.extend(said)
        if said:
            self.last_turn_speech = " ".join(said)
            self._last_turn_no = self.turn_no
        if beat.kind == "recap":
            self._recap_heard = " ".join(said)
        if self.learner_name and self.names(plain_speech):
            self.names_used += 1
        if beat is self._moved_over:
            self._moved_over = None
            self._brain("steer_spoken_over", beat=beat.kind, chars=len(plain_speech))
            return TurnResult(plain_speech), None
        if beat.listens:
            self.note_intent(
                beat.assessment.intent if beat.assessment is not None else parse_intent(raw)[0]
            )
        if (
            beat.kind == "place" and self._opening_answer
            and (not interrupted or self._followup_beat is beat)
            and self.pending_intent in ("answer", "feeling", "dont_know")
        ):
            self.note_learner(self._opening_answer)
            self._opening_answer = ""
        if beat.listens:
            for named in _NEED.findall(raw):
                self.note_need(named)
        if not interrupted:
            found = list(_FOLLOWUP.finditer(raw))
            if found:
                marker = found[-1]
                question = " ".join(marker.group(1).split())
                before_marker = " ".join(
                    voiced(speech_of(raw[:marker.start()], graded=beat.grades)).split()
                )
                if question and before_marker:
                    self.followup_delivered(beat, question)
        if self._followup_beat is beat:
            self._followup_beat = None
            return self._followed_up(beat, plain_speech), None
        for listed in _TAUGHT.findall(raw):
            self.taught_delivered(listed)
        self.taught_ahead |= self._taught_heard
        self._taught_heard.clear()
        if beat.listens:
            intent = beat.assessment.intent if beat.assessment is not None else parse_intent(raw)[0]
            self.note_intent(intent)
            if intent in STEERING_INTENTS or beat.kind == OFFER_REPLY:
                # The learner asked the lesson to go somewhere, as the model read it. The
                # move was made when the INTENT line was read (``steers``) and the turn just
                # spoken agreed in a sentence: the destination follows it.
                target = (
                    beat.assessment.navigation_target
                    if beat.assessment is not None else parse_intent_target(raw)
                )
                if interrupted:
                    if self._moved is not None:
                        self._brain(
                            "steer_interrupted", intent=intent, target=target or None,
                            held=self._moved.kind, to_target=self._moved.target_id,
                        )
                        return TurnResult(speech_of(raw, graded=beat.grades)), None
                elif self.steers(intent, target):
                    moved = self.pending_move()
                    return TurnResult(speech_of(raw, graded=beat.grades)), (
                        self._emit(moved) if moved is not None else None
                    )
            if (
                beat.assessment is None and intent in (*PRESENCE_INTENTS, "chat")
                and self.presence_open(beat)
            ):
                # A greeting, a check that the tutor is there, a few words too short to
                # judge, or a remark ("okay", "thank you"), while a question of the
                # tutor's is open: nothing is graded, no go is counted, the question is
                # not put again. Presence is answered by the live session's short
                # scripted line; a remark by the model's own brief reply, just spoken.
                held = self._aside_answer
                if held is not None and held.get("beat") is beat:
                    # Over the tutor's own question to them ("Hello? Are you there?" after
                    # it asked how they feel): that question is still the one open, and
                    # their words were no answer to keep about them.
                    self._aside_answer = None
                    self.aside, self.aside_question = True, str(held["asked"])
                    self._aside_then = held["then"]
                    self._aside_returns_to_question = bool(held["back"])
                    self.learner_told = list(held.get("told", self.learner_told))
                if self.stage == "opening":
                    # Over the greeting's question: their words were no answer to it.
                    self._opening_answer = ""
                self.wait_on_question(intent)
                if intent == "chat":
                    return TurnResult(speech_of(raw, graded=beat.grades), "question"), None
                return TurnResult("", "question", suppressed=True), None
            if (
                beat.assessment is None and intent == "feeling"
                and self.pending_question and self.stage == "ask"
            ):
                self.aside = True
                self._aside_returns_to_question = True
                self.floor_open = True
                return TurnResult(speech_of(raw, graded=beat.grades), "question"), None
            if (
                beat.assessment is None and beat.kind == "ack" and intent == "question"
                and self.pending_question and self.stage == "ask"
            ):
                self.floor_open = True
                return TurnResult(speech_of(raw, graded=beat.grades), "question"), None
        if beat.task is not None and self.stage == "task":
            return self._after_task(beat, raw, interrupted=interrupted)
        if beat.assessment is not None:
            return self._after_policy(beat, raw, interrupted=interrupted)
        if interrupted:
            held = self._aside_answer
            if held is not None and held.get("beat") is beat:
                held["open_at"] = self.clock()
            # Reaching the question hands over the floor even if its last words were cut
            # off. Cut off before it, the learner's words are a reply that picks it up. A
            # turn that asked a personal question instead ([[followup: ...]]) never asked
            # the move's: its question mark is the personal question's, and opens nothing;
            # unless its card offers none, when the receipt is refused and the move's
            # check opens as heard (``followup_refused``).
            heard = " ".join(voiced(plain_speech).split())
            if beat.kind == "place" and self.stage == "opening" and heard:
                self._end_opening(beat, heard)
            elif self._opening_heard and heard:
                # A turn carrying the opening on, spoken over in its turn: what they heard of
                # it is part of what the next one carries on from.
                self._opening_heard = f"{self._opening_heard} {heard}"
            else:
                self._carry_heard(beat, heard)
            if (
                beat.then is not None and beat.then.asks and "?" in heard
                and (_FOLLOWUP.search(raw) is None or self.followup_refused(beat))
            ):
                return TurnResult(raw), self._settle(beat, raw)
            if beat.waits and beat.then is None:
                self.floor_open = True
            return TurnResult(raw), None
        if beat.kind == "place":
            # What they claim was read privately before this turn (``read_opening``): the
            # first move it put is the one this turn made.
            self.gist_said = True
            return TurnResult(speech_of(raw, graded=False)), self._settle(beat, raw)
        if beat.kind in ("teach", "check", "quiz", "reply", "ask") and beat.then is not None:
            # An ask beat with a move is a check put again (``resume_question``): it opens
            # as heard, as any hand-over does.
            return TurnResult(raw), self._settle(beat, raw)
        if beat.kind == "ack":
            if self.pending_answer:
                self.note_learner(self.pending_answer)
            self._acknowledged(beat)
            return TurnResult(raw), self._settle(beat, raw)
        if beat.kind in ("ask", "reask", "presence", "quiz"):
            self.floor_open = True
            return TurnResult(raw), None
        if beat.kind == "show_source":
            if self.stage == "ask":
                self.floor_open = True
                return TurnResult(raw), None
            return TurnResult(raw), self._settle(beat, raw) if self._plan is not None else None
        if beat.kind in (END_OFFER, OFFER_REPLY):
            self.floor_open = True
            return TurnResult(raw), None
        if beat.kind == "reply":
            if self.stage == "recap":
                return TurnResult(raw), self._after_recap_reply(beat)
            return TurnResult(raw), None
        if beat.kind == "recap":
            self.stage = "done"
            # A recap that asked what they will practise leaves them the floor: their answer
            # is met in a line (``_closing_reply``), then the goodbye.
            self.floor_open = beat.waits and not interrupted
            return TurnResult(raw), None
        return TurnResult(raw), None

    def on_learner(self, text: str) -> Beat:
        """The learner spoke. Returns the beat that responds."""
        self._brain(
            "learner",
            heard=text,
            stage=self.stage,
            floor_open=self.floor_open,
            pending_check=self.pending_check or None,
            pending_question=self.pending_question or None,
            aside=self.aside,
            answer_so_far=self.answer.so_far(self._answer_key()) or None,
            locale=self.locale,
        )
        beat = self._on_learner(text)
        merged = self._last_heard != " ".join(text.split())
        self._brain(
            "learner_read",
            intent=self.pending_intent,
            merged=merged,
            answer=self._last_heard if merged else None,
            locale=self.locale,
            responds=beat.kind,
        )
        return beat

    def _answer_key(self) -> str:
        """The open question the learner's words are read against, by which the answer it
        collects is kept (``answer``): the greeting's question (``OPENING``), else the check
        or the question on the floor; while the tutor teaches with no question open, what
        they say over it (``MID_MOVE``), so words said before any of the reply to them was
        heard are one turn with what they say next. "" when their words go elsewhere: a
        move they made that is still to be spoken, the tutor's question about them, a task,
        the end."""
        if self.move_held:
            return ""
        if self.stage == "opening":
            return OPENING if self.pending_question else ""
        if self.stage == "ask" and self.floor_open and not self.aside:
            return self.pending_check or self.pending_question
        if self.stage == "teach":
            return MID_MOVE
        return ""

    @property
    def answering(self) -> bool:
        """A question of the tutor's is open for the learner's answer: the greeting's, until
        a turn that answers it is heard, or the lesson's or the tutor's question about them
        while the floor is theirs. A pause in their words is then more often the middle of
        an answer than its end (``turn_taking.endpointing_delays``)."""
        if self.move_held:
            return False
        if self.stage == "opening":
            return bool(self.pending_question)
        return self.stage == "ask" and self.floor_open and bool(self.listening_question)

    @property
    def answer_continues(self) -> bool:
        """The learner's next words join an answer the open question is still collecting:
        nothing of the tutor's that answered what they said so far has been heard."""
        return bool(self.answer.so_far(self._answer_key()))

    def _on_learner(self, text: str) -> Beat:
        # Every word the learner says to the open question, from the moment it is open
        # until a turn that answered them has been heard, is one answer, and the whole of
        # it is what is read (``answer.OpenAnswer``): a piece whose reading the next piece
        # superseded before any verdict (live, 4 Nov 2026: three pieces of one answer were
        # assessed one by one and the first two thrown away), words over feedback nobody
        # heard, the rest of an answer after "go on".
        key = self._answer_key()
        open_answer = self.answer_open
        if open_answer:
            # Words before the feedback on an accepted answer was heard: the decision taken
            # on it is held, uncounted (the target's state never moved), and the private
            # assessor says whether they went on with the answer (the whole is then
            # judged, never lower) or were a turn of their own, a question or an aside,
            # answered while the decision on the answer stands
            # (``response.accept_assessment``).
            self._held_response, self._held_beat = self._accepted_response, self.last_beat
            self._held_parts = len(self.answer.parts) if self.answer.so_far(key) else 0
            self.added_words = text
        elif self._held_response is not None and self.answer.so_far(key):
            # The reading of their words over a held decision was itself superseded by
            # more of their words: the decision stays held over the whole.
            self.added_words = f"{self.added_words} {text}".strip()
        else:
            self._held_response, self._held_beat, self._held_parts = None, None, 0
            self.added_words = ""
        self.side_question = ""
        self._accepted_response = None
        target = self.target
        self.hear(text)
        merge_window = float(TURNS["answerMergeSeconds"])
        held, self._aside_answer = self._aside_answer, None
        if (
            held is not None and held.get("open_at") is not None
            and self.clock() - float(held["open_at"]) <= merge_window
            and self.stage == "ask"
        ):
            text = f"{held['text']} {text}".strip()
            self.aside, self.aside_question = True, str(held["asked"])
            self._aside_then = held["then"]
            self._aside_returns_to_question = bool(held["back"])
            self._brain("aside_joined", heard=text)
        elif key:
            whole = self.answer.add(key, text)
            if len(self.answer.parts) > 1:
                if open_answer:
                    self._plan = None
                text = whole
                self._brain("answer_joined", answer=text, parts=len(self.answer.parts))
        elif open_answer and self.pending_answer:
            # A task attempt whose feedback nobody heard yet: their words are more of it.
            text = f"{self.pending_answer} {text}".strip()
            self._plan = None
            self._brain("answer_joined", answer=text)
        self.pending_intent = ANSWERED
        self._last_heard = text
        self._readings += 1
        self._keep_learner_words(text)
        moved = self._take_move(text)
        if moved is not None:
            return moved
        if self.stage == "opening":
            return self._emit(self._opening_response(text))  # type: ignore[return-value]
        if self.stage == "task" and target is not None and self.task is not None:
            return self._emit(self._task_learner(text))  # type: ignore[return-value]
        if self.stage == "offer" and target is not None:
            return self._emit(self._offer_reply_beat(text))  # type: ignore[return-value]
        if self.stage == "recap":
            return self._emit(self._recap_reply_beat(text))  # type: ignore[return-value]
        if self.stage == "done":
            return self._emit(self._closing_reply(text))  # type: ignore[return-value]
        if target is None:
            return self._emit(  # type: ignore[return-value]
                Beat(
                    "reply",
                    reply_card(
                        None, said=text,
                        closing="lead back into the lesson",
                    ),
                    None,
                    listens=True,
                    max_words=int(TEACH["replyWordsMax"]),
                )
            )
        if self.aside and self.stage == "ask":
            # Their words answer the tutor's question about them: met, never graded.
            self.aside = False
            asked, self.aside_question = self.aside_question, ""
            then, self._aside_then = self._aside_then, None
            told = list(self.learner_told)
            self.note_learner(text)
            reply = self._emit(
                self._after_aside_beat(
                    target, text, then, asked=asked,
                    return_to_question=self._aside_returns_to_question,
                )
            )
            self._aside_answer = {
                "text": text, "asked": asked, "then": then,
                "back": self._aside_returns_to_question, "beat": reply, "open_at": None,
                "told": told,
            }
            return reply  # type: ignore[return-value]
        if self.stage == "ask" and self.floor_open and self.pending_kind == TRY:
            # Their words on a chunk's try question: met, never graded, then the lesson on.
            return self._emit(self._try_reply(text))  # type: ignore[return-value]
        if self.stage == "ask" and self.floor_open:
            # Whatever they said is read by the model: an answer, a question back, or a
            # request, which code acts on once it is read.
            self.pending_answer = text
            return self._emit(self._answer_beat(text))  # type: ignore[return-value]
        # They spoke over the tutor, mid-move: answer them, finish the move, hand over. Over
        # the opening, the move is the opening's first step, carried on from what they heard.
        then = self.last_beat.then if self.last_beat is not None else None
        return self._emit(  # type: ignore[return-value]
            Beat(
                "reply",
                reply_card(
                    target, said=text, closing="lead back into the lesson", then=then,
                    opening=self._opening_heard,
                    gist=self.blueprint.gist if self._opening_heard else "",
                    heard="" if self._opening_heard else self._move_heard,
                ),
                target.id,
                board=then.board if then is not None else (),
                media=then.media if then is not None else (),
                waits=bool(then is not None and then.asks),
                listens=True,
                max_words=int(TEACH["replyWordsMax"]) + int(TEACH["engageWordsMax"]),
                then=then,
            )
        )

    def _after_aside_beat(
        self, target: TargetV3, text: str, then: Move | None, *, asked: str = "",
        return_to_question: bool = True,
    ) -> Beat:
        """The turn after the learner answered a question about themselves: a reaction to
        what they said, then the open check again (after a feeling) or the next move (after
        an acknowledged answer). Nothing is graded here. With no next move folded on (a chunk
        to teach is a turn of its own), the reaction leads back into the lesson, which goes
        on once it is heard; at the end of the teaching it leads into the wrap-up."""
        if then is None and not return_to_question:
            goes_on = self._targets_left() > 0 and not self.wrap_due()
            return Beat(
                "ack",
                reply_card(target, said=text, asked=asked,
                           closing="lead back into the lesson" if goes_on
                           else "lead into the wrap-up"),
                target.id, listens=True, allows_praise=False,
                max_words=int(TEACH["reactWordsMax"]),
            )
        if then is None:
            return Beat(
                "reask",
                reply_card(
                    target, said=text,
                    pick_up="back to where we were",
                    question=self.pending_question, asked=asked,
                ),
                target.id,
                listens=True,
                waits=True,
                max_words=int(TEACH["reactWordsMax"]) + int(TEACH["engageWordsMax"]),
            )
        cases = self.offered_cases(then)
        return Beat(
            "reply",
            reply_card(target, said=text, asked=asked, then=then),
            target.id,
            board=then.board,
            cases=cases,
            examples=self.offered_examples(then),
            pictures=self.offered_pictures(then),
            waits=then.asks,
            listens=True,
            max_words=self._turn_words(then, int(TEACH["reactWordsMax"])),
            then=then,
        )

    def expected_answer(self) -> str:
        """The document's answer to the open question, else the target's capability."""
        expected = self._pending_expected()
        if expected:
            return expected
        target = self.target
        return target.capability if target is not None else ""

    def _pending_expected(self) -> str:
        """The document's own answer to the open question; "" for a check written live,
        which has none."""
        found = self._questions.get(self.pending_check)
        key = found[1].key if found is not None else None
        return key.expected if key is not None else ""

    def _answer_beat(self, text: str) -> Beat:
        """Their words on the open check. A check written live, a target check or the
        document's keyed question is assessed privately before the turn is rendered
        (``grades``): the card here only holds the place, and ``respond`` puts the selected
        response in its stead. The document's question with no key is acknowledged, and the
        lesson goes on with the policy's move after it."""
        del text
        found = self._where(self.pending_check)
        assert found is not None
        index, kind, check, _chunk = found
        owner = self.targets[index]
        if kind == "check" or question_graded(check):
            return Beat(
                "grade",
                f"TURN CARD — THEIR ANSWER ({title_of(owner)})\nThe learner answered: "
                f'"{self.pending_answer}". The selected response replaces this card once it '
                "is assessed.",
                owner.id,
                grades=True,
                listens=True,
                waits=True,
                question_id=self.pending_check,
                question=self.pending_question,
                max_words=int(TEACH["feedbackWordsMax"]),
            )
        from tutor_agent.lesson.prompts import ack_card

        assessment = Assessment("correct", "demonstrated", intent="answer")
        move = self._policy_move(index, Evidence.answer(check.id, assessment), peek=True)
        self._move = move
        then, goes_on = self._next_after(index, move)
        cases = self.offered_cases(then)
        return Beat(
            "ack",
            ack_card(
                owner, asked=self.pending_question, answer=self.pending_answer, then=then,
                document=True, goes_on=goes_on,
            ),
            owner.id,
            board=then.board if then is not None else (),
            media=then.media if then is not None else (),
            cases=cases,
            examples=self.offered_examples(then),
            pictures=self.offered_pictures(then),
            listens=True,
            waits=True,
            allows_praise=False,
            max_words=self._turn_words(then, int(TEACH["reactWordsMax"])),
            then=then,
            policy=move,
            question_id=check.id,
        )

    def on_silence(self) -> Beat | None:
        """No answer to the open check: the lesson waits. The one thing silence ends is a
        task's preparation window, on the task's own clock."""
        if self.stage == "task" and self.task is not None and self.task_phase == "prepare":
            beat = self.prepare_window_ended(reason="window")
        else:
            beat = None
        self._brain(
            "silence",
            stage=self.stage,
            pending_question=self.pending_question or None,
            responds=beat.kind if beat is not None else "waits",
        )
        return beat

    # -- steering ------------------------------------------------------------------
    #
    # A request to move is the model's reading (INTENT), made by code the moment the
    # INTENT line is read (``steers``) and held until the one sentence of agreement is
    # spoken (``pending_move``). Where to is the model's too, by id from the card's list of
    # parts. The learner's choices for the target on the floor are moves as well: teach it
    # first (no check asked before its teaching), move on (it is put
    # aside, flagged to come back), show the material's own words (they go up, nothing
    # moves).

    def _steer_by_intent(self, intent: str, target: str = "") -> Beat | None:
        was = (self.index, self.stage)
        beat = self._steer(intent, target)
        self._brain(
            "steer",
            intent=intent,
            target=target or None,
            moved=beat.kind if beat is not None else "none",
            to_target=beat.target_id if beat is not None else None,
            from_index=was[0],
            from_stage=was[1],
            index=self.index,
            stage=self.stage,
        )
        return beat

    def _steer(self, intent: str, target: str = "") -> Beat | None:
        """The move the model's INTENT asks for; ``None`` when nothing moves."""
        if self.stage == "done" or self.target is None:
            return None
        if self.stage == "recap":
            return self._steer_from_recap(intent, target)
        if self.stage == "offer":
            if intent == "stop" or intent == "next" and not target.strip():
                return self._recap_beat(
                    preface=STOP_PREFACE if intent == "stop" else ON_AT_THE_END_PREFACE,
                    via="offer",
                )
            if intent in ("quiz", "example"):
                return self._offer_another()
        if intent == "stop":
            return self._recap_beat(preface=STOP_PREFACE, via="learner_stop")
        if intent == "restart":
            return self._restart()
        if intent == "show_source":
            return self._show_source_beat()
        if intent == "teach_first":
            return self._teach_first()
        if intent == "move_on":
            return self._put_aside(preface=agreed_line())
        if intent == "quiz" and self.task_phase in _AFTER_ATTEMPT:
            return self._task_another()
        if intent == "quiz":
            if self.stage == "task" or self._quiz_pending():
                return None
            return self._quiz_here() or self._go_to_practice()
        if intent in ("next", "goto"):
            found = self._destination(target)
            if found is None:
                if intent == "goto":
                    return None
                return self._task_skip() if self.stage == "task" else self._put_aside(
                    preface=agreed_line(),
                )
            if not self._moves_to(found):
                return None
            if found.task is not None:
                return self._go_to_task(found.index, found.task)
            if is_practice(self.targets[found.index]) and self.targets[found.index].tasks:
                return self._go_to_task(found.index, self._task_destination(found.index))
            self._leave()
            self._reopen(found.index)
            return self._enter(found.index, preface=agreed_line())
        return None

    def _reopen(self, index: int) -> None:
        """The learner asked to go back to a target that is done (put aside, skipped or
        finished): it is taught again from its start. Its earlier evidence stays in the
        ledger; its state starts over."""
        target = self.targets[index]
        if self.states[target.id].done:
            self.states[target.id] = TargetState(target.id)
            self._brain("target_reopened", target=target.id)

    def _teach_first(self) -> Beat | None:
        """They want to be taught before they are asked: from now on no check is asked
        before its teaching (no target check at entry, no chunk checked first); the
        document's own questions and tasks are still asked. The target on the floor goes
        on from its teaching."""
        target = self.target
        if target is None or self.stage == "task":
            return None
        self.teach_first = True
        self.pending_check, self.pending_question, self.pending_kind = "", "", ""
        self.floor_open = False
        self._plan = None
        self._brain("teach_first", target=target.id)
        return self._go_on(self.index, Evidence.teach_first(), preface=agreed_line())

    def _put_aside(self, *, preface: str = "") -> Beat:
        """The learner moves on ("move on", "skip this", a bare "next"). With a check of the
        target's open (a chunk's check, the document's question, a task, the target check
        at mastery), that check is skipped: it closes ``skipped``, is never asked again,
        and the target goes on from there (``Evidence.skip``). With nothing open, at entry
        or at retrieval, the target is put aside (``moved_on``) and the lesson goes on to
        the next target; at the last target, the end offer."""
        if self.stage == "task":
            self._leave_task()
        target = self.target
        assert target is not None
        self._plan = None
        self.pending_check, self.pending_question, self.pending_kind = "", "", ""
        self.floor_open = False
        if not self.states[target.id].done:
            move = self._policy_move(self.index, Evidence.skip())
            if not move.closes:
                # Only the check on the floor was skipped: the target goes on.
                self._brain("check_skipped", target=target.id, then=move.action)
                return self._beat_for(self.index, move, preface=preface)
        following = self._next_target()
        if following is None:
            if self.wrap_due():
                return self._recap_beat(preface=self._time_preface())
            return self._end_offer(via="next")
        return self._enter(following, preface=preface)

    def _destination(self, named: str) -> Destination | None:
        """The target or task the model named by its id, checked against the plan."""
        return locate(self.blueprint, named) if named.strip() else None

    def _moves_to(self, found: Destination) -> bool:
        """Whether going to ``found`` is a move: not the target the learner is on, nor the
        task being run. At the end offer every place is a move."""
        if self.stage == "offer":
            return True
        if found.task is None:
            return found.index != self.index
        return not (
            self.stage == "task" and found.index == self.index and found.task == self.task_index
        )

    def _leave(self) -> None:
        """The learner asked to go elsewhere before the target on the floor was done: it is
        put aside, flagged to come back to. A task they were in is left where it stands."""
        if self.stage == "task":
            self._leave_task()
        target = self.target
        if target is not None and not self.states[target.id].done and _engaged(
            self.states[target.id]
        ):
            self._policy_move(self.index, Evidence.move_on())
        self._plan = None

    def steers(self, intent: str, target: str = "") -> bool:
        """Whether a request the model read moves the lesson by code, so the turn is cut to
        its one sentence of agreement. The move is made here, once per learner turn, and
        held until the agreement is spoken (``pending_move``)."""
        reading = (self._readings, intent, target or "")
        if self._steer_read == reading:
            return self._steer_made
        if not self._steering(intent):
            return False
        self._steer_read, self._steer_made = reading, False
        if not self._would_steer(intent, target):
            return False
        moved = self._steer_by_intent(intent, target)
        if moved is None:
            return False
        self._moved, self._steer_made = moved, True
        self._brain(
            "steer_committed", intent=intent, target=target or None, moved=moved.kind,
            to_target=moved.target_id, task=moved.task.id if moved.task is not None else None,
        )
        return True

    def pending_move(self) -> Beat | None:
        """The destination of a move made when its INTENT was read, once."""
        moved, self._moved = self._moved, None
        return moved

    @property
    def move_held(self) -> bool:
        return self._moved is not None

    def _steering(self, intent: str | None) -> bool:
        return intent in STEERING_INTENTS or (intent == "example" and self.stage == "offer")

    def _would_steer(self, intent: str, target: str = "") -> bool:
        """Whether ``intent`` moves the lesson from where it stands, before anything moves."""
        if not self._steering(intent) or self.stage == "done" or self.target is None:
            return False
        if self.stage == "recap":
            if intent == "stop":
                return True
            if self._recap_from is None or intent == "next" and not target.strip():
                return False
            with self._placed(self._recap_from):
                return self._would_steer(intent, target)
        if self.stage == "offer":
            if intent in ("stop", "restart") or intent == "next" and not target.strip():
                return True
            if intent in ("quiz", "example"):
                return self._can_offer_another()
            found = self._destination(target)
            if found is None:
                self._brain("steer_unresolved", intent=intent, target=target or None,
                            moves="nothing")
            return found is not None
        if intent == "show_source":
            return bool(self._cited_blocks())
        if intent == "teach_first":
            return self.stage in ("ask", "teach") and not self.teach_first
        if intent == "move_on":
            return self.stage in ("ask", "teach", "task")
        if intent == "quiz":
            if self.stage == "task":
                return self.task_phase in _AFTER_ATTEMPT
            if self._quiz_pending():
                return False
            return self._quiz_move() is not None or self._practice_ahead() is not None
        if intent in ("next", "goto"):
            found = self._destination(target)
            if found is None and (intent == "goto" or target.strip()):
                self._brain(
                    "steer_unresolved", intent=intent, target=target or None,
                    moves="on" if intent == "next" else "nothing",
                )
            if found is None:
                return intent == "next"
            return self._moves_to(found)
        return True  # stop and restart always move

    def _take_move(self, text: str) -> Beat | None:
        """The learner spoke while a move made at read time was still waiting: the move
        stands, and the destination is the beat that answers them."""
        moved = self.pending_move()
        if moved is None:
            return None
        self._moved_over = self.last_beat
        self._brain("moved_unspoken", kind=moved.kind, target=moved.target_id,
                    heard=text or None)
        if moved.kind == GOODBYE:
            moved = self._closing_reply(text)
        self.moved_unspoken = self._emit(moved)
        return self.moved_unspoken

    def _closing_reply(self, text: str) -> Beat:
        """The learner spoke after the lesson ended: a word back, and the notes. Their
        answer to the recap's question (what they will practise) is met and wished well;
        the goodbye follows once it is heard."""
        practice = self.floor_open
        self.floor_open = False
        return Beat(
            "reply",
            reply_card(None, said=text, closing=(
                "wish them well with that practice" if practice
                else "remind them they can download today's notes"
            )),
            None,
            listens=True,
            max_words=int(TEACH["replyWordsMax"]),
        )

    def _recap_reply_beat(self, text: str) -> Beat:
        """The learner spoke over the recap: answered; after the lesson's own end the turn
        ends on the end offer, after a stop it leads back into the wrap-up."""
        saved = self._recap_from
        if saved is not None and saved.get("via") not in ("learner_stop", "time"):
            task = saved.get("offerTask")
            _kind, offer = self._offer(
                (int(task[0]), int(task[1]), int(task[2]))
                if isinstance(task, list) and len(task) == 3 else None
            )
            return Beat(
                "reply",
                reply_card(None, said=text, offer=offer),
                None,
                waits=True,
                listens=True,
                allows_praise=False,
                max_words=int(TEACH["replyWordsMax"]) + int(TEACH["engageWordsMax"]),
            )
        return Beat(
            "reply",
            reply_card(
                None, said=text,
                closing="lead back into the wrap-up",
            ),
            None,
            listens=True,
            max_words=int(TEACH["replyWordsMax"]),
        )

    # -- practice on request -------------------------------------------------------------

    def _quiz_move(self) -> PolicyMove | None:
        """"Quiz me": the policy's asking for the target on the floor (the check of the
        chunk it is at, asked now; past its chunks, its next asking), None when it has
        nothing to ask there. At the opening it is the first target's. Nothing is
        stored."""
        if self.target is None or self.stage == "done":
            return None
        move = self._policy_move(self.index, Evidence.quiz(), peek=True)
        return move if move.card_inputs.get(QUIZ) else None

    def _quiz_here(self) -> Beat | None:
        """"Quiz me" answered on the target they are on: its asking now, the turn agreeing
        in a few words and asking it; what of the chunk was still to be taught waits for
        the answer. None when there is nothing to ask here: the practice is looked for
        elsewhere."""
        if self._quiz_move() is None:
            return None
        move = self._policy_move(self.index, Evidence.quiz())
        self._plan = None
        beat = self._beat_for(self.index, move, preface=agreed_line())
        return replace(beat, kind="quiz") if beat.kind == "check" else beat

    def _quiz_pending(self) -> bool:
        """An item is already on the floor: "ask me a question" asks for what they have."""
        if self.stage == "task":
            return True
        return self.stage == "ask" and self.floor_open and bool(self.pending_check)

    def _practice_ahead(self) -> int | None:
        """The practice to go to when this target has nothing more to ask: the best-ranked
        practice target with something to ask, ahead first: its tasks not yet run, or its
        askings past the chunks (``_asking_on_request``)."""
        for index in practice_candidates(self.blueprint, self.index):
            if index == self.index:
                continue
            if self._tasks_left(index) or self._asking_on_request(index) is not None:
                return index
        return None

    def _tasks_left(self, index: int) -> bool:
        """Target ``index`` holds a task of the document's not yet run."""
        return any(task.id not in self._tasks_done for task in self.targets[index].tasks)

    def _go_to_practice(self) -> Beat | None:
        index = self._practice_ahead()
        if index is None:
            return None
        target = self.targets[index]
        if target.tasks and practice_rank(target) >= RANK_TASK and self._tasks_left(index):
            return self._go_to_task(index, self._task_destination(index))
        return self._ask_on_request(index)

    def _at_practice(self, index: int) -> TargetState:
        """Target ``index``'s state as a request to be asked something finds it: past
        its chunks, at its practice, with what was asked of it kept. A target the learner
        went past or finished is open again there."""
        state = self.states[self.targets[index].id]
        if state.stage in ("practice", "mastery"):
            return state
        return replace(
            state, stage="practice", status="in_progress", check_id="", chunk_id="",
            pending="", closed_at=-1.0,
            started_at=state.started_at if state.started_at >= 0 else self.elapsed(),
        )

    def _asking_on_request(self, index: int) -> PolicyMove | None:
        """What a request to be asked something puts on target ``index``, past its
        chunks: the policy's quiz move from its practice (the document's practice questions
        and tasks, its mastery questions, then its target check), None when it has nothing
        left to ask. Nothing is stored."""
        move = self._policy_move(index, Evidence.quiz(), peek=True,
                                 state=self._at_practice(index))
        return move if move.card_inputs.get(QUIZ) else None

    def _ask_on_request(self, index: int) -> Beat | None:
        """"Ask me a question" put on target ``index``: its asking past the
        chunks (``_asking_on_request``), now, the turn agreeing in a few words and asking
        it. A jump forward keeps where it came from (``return_to``). None when it has
        nothing left to ask."""
        if self._asking_on_request(index) is None:
            return None
        if index != self.index:
            self._leave()
            if self.return_to is None and index > self.index:
                self.return_to = {"index": self.index}
        self.index = index
        self._plan = None
        move = self._policy_move(index, Evidence.quiz(), state=self._at_practice(index))
        self._brain("practice_requested", target=self.targets[index].id, check=move.check_id,
                    stage=move.stage)
        beat = self._beat_for(index, move, preface=agreed_line())
        return replace(beat, kind="quiz") if beat.kind == "check" else beat

    # -- start again --------------------------------------------------------------

    def _restart(self) -> Beat:
        """The lesson again from its very first move, on a clean board. Everything this run
        taught, asked and wrote starts over; what it recorded of the learner is archived in
        ``earlier_runs`` for the session record. What they told the tutor, the memory, the
        language and the clock stay."""
        archived = len(self.learning_evidence.questions)
        self.earlier_runs.append({
            "endedAtSeconds": round(self.elapsed(), 1),
            "target": self.target.id if self.target is not None else None,
            "stage": self.stage,
            "learningEvidence": self.learning_evidence.snapshot(),
            "targets": TargetStates(dict(self.states)).to_json(),
        })
        self.index = 0
        self.states = fresh(target.id for target in self.targets)
        self._move = None
        self._plan = None
        self.revealed.clear()
        self.learning_evidence = LearningEvidence()
        self._accepted_response = None
        self.claimed.clear()
        self.taught_ahead.clear()
        self._taught_heard.clear()
        self.aside, self._aside_then = False, None
        self.aside_question = ""
        self._aside_returns_to_question = True
        self._followup_beat = None
        self._aside_answer = None
        self.echoes.clear()
        self.pending_answer = ""
        self.pending_check, self.pending_question, self.pending_kind = "", "", ""
        self.pending_document = False
        self.floor_open = False
        self.answer.close()
        self._open_check, self._open_purpose, self._unasked = None, "", None
        self._checks_asked.clear()
        self.credits_log.clear()
        self._instances_shown.clear()
        self._adhoc_texts.clear()
        self._shown.clear()
        self._passage_previews.clear()
        self.questions_written.clear()
        self._question_texts.clear()
        self._question_lines.clear()
        self._board_mark = (0, 0)
        self._clear_task()
        self._task_attempted.clear()
        self._tasks_put.clear()
        self._tasks_done.clear()
        self._task_outcomes.clear()
        self._recap_from, self._recap_heard = None, ""
        self._last_task = self._offer_task = None
        self.return_to = None
        self.board_epoch += 1
        self._brain(
            "restart", board_epoch=self.board_epoch, earlier_runs=len(self.earlier_runs),
            archived_questions=archived,
        )
        beat = self._enter(
            0,
            preface=(
                "The learner asked to start the lesson again from the very beginning, and the "
                "board is clean. Begin this first move as if for the first time, in fresh "
                "words. Do not say you are repeating or mention what was on the board "
                "before. What they told you about themselves still stands."
            ),
        )
        return replace(beat, fresh_board=True)

    # -- tasks (ADR-048) ----------------------------------------------------------
    #
    # A target's tasks are its practice: the policy asks a task (``card_inputs["task"]``)
    # and the task runner below runs it in beats of its own: PRESENT, PREPARE, PERFORM,
    # GRADE (assessed privately like any check; the key and the model
    # written as the tutor says them at the task's reveal moment), REVIEW. When the task is
    # over its outcome goes back to the policy as the task's result.

    @property
    def task(self) -> Task | None:
        """The task being run, when the lesson is in one."""
        target = self.target
        if target is None or not 0 <= self.task_index < len(target.tasks):
            return None
        return target.tasks[self.task_index]

    def task_position(self) -> dict[str, Any] | None:
        """Where the learner is inside a task, for the live session. None outside a task."""
        task = self.task
        if task is None or self.stage != "task" or self.target is None:
            return None
        return {
            "target": self.target.id,
            "task": task.id,
            "kind": task.kind,
            "item": self.task_item,
            "phase": self.task_phase,
            "listenMode": self.listen_mode(),
        }

    def listen_mode(self) -> str:
        """How the live session listens right now (``LIMITS.enums.listenMode``)."""
        task = self.task
        if task is None or self.stage != "task":
            return ""
        if self.task_phase == "prepare":
            return "prepare"
        if self.task_phase in _ATTEMPTING:
            return self._listening(task)
        if self.task_phase == "review":
            return "short"
        return ""

    def prepare_window_ended(self, *, reason: str) -> Beat | None:
        """The preparation window is over: on the clock (``window``), or the learner began
        (``speech``, their words open the attempt)."""
        task = self.task
        if self.stage != "task" or self.task_phase != "prepare" or task is None:
            return None
        self._brain(
            "task_prepare_ended", task=task.id, kind=task.kind, item=self.task_item,
            reason=reason, seconds=task.clock().prepare_seconds,
        )
        if reason == "speech":
            self.task_phase = "perform"
            self.floor_open = True
            self.pending_question = task.instruction
            return None
        return self._emit(self._task_perform_beat(after_prepare=True))

    def on_performance(self, text: str) -> Beat:
        """The learner's whole response to the task, delivered once when its listening
        ended; the beat returned is the feedback turn the response path completes."""
        self._accepted_response = None
        self._readings += 1
        return self._take_move(text) or self._emit(  # type: ignore[return-value]
            self._task_learner(text)
        )

    def on_item_answer(self, text: str, *, item: int) -> Beat | None:
        """One item's answer of a multi-item task. ``None`` for a stale callback."""
        task = self.task
        if task is not None and item != self.task_item:
            self._brain("task_stale_item", task=task.id, item=item, current=self.task_item)
            return None
        self._accepted_response = None
        self._readings += 1
        return self._take_move(text) or self._emit(self._task_learner(text))

    def task_question_id(self, task: Task, item: int) -> str:
        """Stable evidence identity, shared by feedback, help and learner-led retries."""
        assert self.target is not None
        question_id = f"{self.target.id}:task:{task.id}"
        return f"{question_id}:item:{item}" if task.items else question_id

    def task_reveal_ready(self, task: Task, item: int) -> bool:
        """Only submitted answers count toward an after-answers reveal."""
        from tutor_agent.lesson.response import task_revealed

        return task_revealed(task, item, answered_items=self.task_answered_items(task, item))

    def task_answered_items(self, task: Task, item: int) -> set[int]:
        """The items whose answers may be shown: those submitted or attempted, and every
        item of the worked example being demonstrated, which is shown whole."""
        if self._task_modelling and self.demonstrates(task):
            return set(range(max(1, len(task.items))))
        submitted = {item} if self.task_phase == "grade" and self.pending_answer.strip() else set()
        completed = {
            number for number in range(max(1, len(task.items)))
            if f"{task.id}:{number}" in self._task_attempted
        }
        return submitted | completed

    def _task_destination(self, index: int) -> int:
        """The task a request for the practice lands on in target ``index``: its first
        practice task, else its worked example."""
        tasks = self.targets[index].tasks
        for number, task in enumerate(tasks):
            if task.role == "practice":
                return number
        return 0

    def _task_for(self, index: int, task_id: str, *, preface: str = "") -> Beat:
        """The policy asked one of the document's tasks: the task runner runs it. A task
        the learner already ran on their own request is not run again: its outcome is its
        check's now."""
        target = self.targets[index]
        number = next((n for n, task in enumerate(target.tasks) if task.id == task_id), None)
        if number is None:
            raise ValueError(f"the policy asked a task its target does not have: {task_id}")
        if task_id in self._tasks_done:
            result = self._task_result(target, target.tasks[number])
            self._brain("task_reported", target=target.id, task=task_id, result=result,
                        already_done=True)
            return self._go_on(index, Evidence.task(task_id, result), preface=preface)
        self._task_asked = task_id
        return self._task_present(index, number, preface=preface)

    @staticmethod
    def _prepares(task: Task) -> bool:
        return task.clock().prepare_seconds > 0 and task.response_mode != "spoken_items"

    @staticmethod
    def _listening(task: Task) -> str:
        return _LISTENING.get(task.response_mode, "short")

    def _task_media(self, task: Task, item: int) -> tuple[Media, ...]:
        ids = list(task.stimulus.media)
        if 0 <= item < len(task.items):
            ids += task.items[item].media
        return self._media(ids)

    def _task_board(self, task: Task, item: int) -> tuple[BoardItem, ...]:
        """What code writes before a task is put: what the stimulus shows first, then its
        instruction in the question's ink and what the question offers (options, a word
        box, its items), each once. Nothing the document holds back. The material comes
        before the question, as a picture or a recording's play button does (owner, 12 Nov
        2026; TCY #19)."""
        items: list[BoardItem] = []
        stimulus = task.stimulus
        if stimulus.text:
            note = BoardItem(id=f"{task.id}p", kind="note", text=stimulus.text)
            if note.id not in self.revealed:
                items.append(note)
                if stimulus.kind != "situation":
                    self._shown.add(" ".join(stimulus.text.split()).casefold())
        asked = self.question_note(task.instruction, task.board or task.instruction)
        if asked is not None:
            items.append(asked)
        if stimulus.options:
            items.append(BoardItem(
                id=f"{task.id}o", kind="key_points", title="Options", lines=stimulus.options,
            ))
        if stimulus.word_box:
            items.append(BoardItem(
                id=f"{task.id}w", kind="key_points", title="Word box", lines=stimulus.word_box,
            ))
        if task.items and task.response_mode != "spoken_items":
            prompts = [entry.prompt for entry in task.items if entry.prompt]
            if prompts:
                items.append(
                    BoardItem(id=f"{task.id}i", kind="key_points", title="Items", lines=prompts)
                )
        drawn = tuple(entry for entry in items if entry.id not in self.revealed)
        self.revealed.update(entry.id for entry in drawn)
        return drawn

    def _task_present(
        self, index: int, task_no: int, *, item: int = 0, preface: str = ""
    ) -> Beat:
        """The task is put: the position moves into it, the instruction is the question on
        the floor, and the turn hands over to the preparation window or the learner's go.
        The document's worked example is demonstrated instead (``_task_demo_beat``)."""
        target = self.targets[index]
        task = target.tasks[task_no]
        if self.demonstrates(task) and item == 0:
            return self._task_demo_beat(index, task_no, preface=preface)
        running = self.stage == "task" and self.index == index
        state = self.states[target.id]
        crossing = index != self.index or not (_engaged(state) or running)
        fresh_task = not (running and self.task_index == task_no)
        self.index = index
        self.stage = "task"
        self.task_index, self.task_item, self.task_phase = task_no, item, "present"
        self.task_attempt = ""
        self._task_modelling = False
        first = not self._tasks_put
        self._tasks_put.add(task.id)
        self.pending_question, self.pending_kind = task.instruction, "perform"
        self.pending_document = True
        self.pending_answer = ""
        self.floor_open = False
        self.answer.close()
        self.aside, self._aside_then = False, None
        self.aside_question = ""
        listen = "prepare" if self._prepares(task) else self._listening(task)
        waits = listen != "items"
        media = self._task_media(task, item if task.response_mode != "spoken_items" else -1)
        board = self._task_board(task, item)
        if crossing:
            heading = task.heading or title_of(target)
        else:
            heading = task.heading if fresh_task and item == 0 else ""
        self._brain(
            "task_present", task=task.id, kind=task.kind, role=task.role, item=item,
            phase="present", listen_mode=listen, prepare=task.clock().prepare_seconds,
            respond=task.clock().respond_seconds, board=[entry.id for entry in board],
            again=not fresh_task,
        )
        return Beat(
            "task_present",
            task_present_card(
                target, task, number=index + 1, total=len(self.targets), item=item,
                clock=task_clock_line(task), media=media, listen=listen, preface=preface,
                first=first,
            ),
            target.id,
            auto_reveal=board,
            heading=heading,
            waits=waits,
            media=media,
            task=task,
            task_phase="present",
            task_item=item,
            listen_mode=listen,
        )

    def demonstrates(self, task: Task) -> bool:
        """Whether ``task`` is shown, not tried: the document's worked example is a
        demonstration (owner, 12 Nov 2026; TCY #19: a worked example run as a task the
        learner attempted first), tried first only when the document sets it so
        (``tried_first``). One the learner already tried is not shown again as a
        demonstration."""
        return (
            task.role == "worked" and not tried_first(task)
            and task.id not in self._task_attempted
        )

    def _task_demo_beat(
        self, index: int, task_no: int, *, preface: str = "", said: str = "",
    ) -> Beat:
        """The document's worked example, demonstrated: its stimulus up first (the picture
        drawn, the recording's play button offered), its instruction written under it,
        then its model answer up whole, and the tutor says what the task asks and walks
        through the model answer sentence by sentence with why it works. Nothing is
        attempted, graded or praised; once it is heard the task is over and the practice
        follows (``_after_task``). ``said``: the learner spoke over the walk-through; their
        words are met first and the walk-through goes on."""
        target = self.targets[index]
        task = target.tasks[task_no]
        crossing = index != self.index or not _engaged(self.states[target.id])
        self.index = index
        self.stage = "task"
        self.task_index, self.task_item, self.task_phase = task_no, 0, "grade"
        self.task_attempt = ""
        self._task_modelling = True
        self._tasks_put.add(task.id)
        self.pending_question, self.pending_kind = "", ""
        self.pending_document = False
        self.pending_answer = ""
        self.floor_open = False
        if not said:
            self.answer.close()
        self.aside, self._aside_then = False, None
        self.aside_question = ""
        media = self._task_media(task, -1)
        board = self._task_board(task, 0)
        keys, hidden, model, why, shown = self._task_reveal_items(
            task, 0, every=True, demonstrated=True,
        )
        self.revealed.update(entry.id for entry in shown)
        self._brain(
            "task_demo", task=task.id, kind=task.kind, role=task.role,
            board=[entry.id for entry in (*board, *shown)], keys=len(keys),
            model=bool(model), spoken_over=bool(said) or None,
        )
        words = (
            int(TEACH["teachWordsMax"]) + len(model.split()) + len(" ".join(keys).split())
            + (int(TEACH["replyWordsMax"]) if said else 0)
        )
        return Beat(
            "task_model",
            task_demo_card(
                target, task, keys=keys, hidden=hidden, model=model, why=why, media=media,
                preface=preface, said=said,
            ),
            target.id,
            auto_reveal=(*board, *shown),
            show_first=True,
            heading=(task.heading or title_of(target)) if crossing else task.heading,
            listens=bool(said),
            allows_praise=False,
            max_words=words,
            media=media,
            task=task,
            task_phase="grade",
            task_item=0,
        )

    def _go_to_task(self, index: int, task_no: int) -> Beat:
        """The learner asked for the practice, the questions or the worked example: the
        task, put now. A jump forward keeps where it came from (``return_to``), so the
        lesson goes back there once that practice is done."""
        if self.stage == "task":
            self._clear_task()
        elif self.return_to is None and index > self.index:
            self.return_to = {"index": self.index}
            self._brain(
                "practice_jump", from_target=self.targets[self.index].id,
                to_target=self.targets[index].id,
            )
        self._plan = None
        task = self.targets[index].tasks[task_no]
        self.index = index
        # A task run on the learner's request is the policy's own only when the policy had
        # asked it; otherwise its outcome is reported when the policy reaches it.
        state = self.states[self.targets[index].id]
        self._task_asked = task.id if state.check_id == task.id else ""
        return self._task_present(index, task_no, preface=agreed_line())

    def _return_from_practice(self) -> Beat | None:
        """The practice the learner jumped to is done: back to the target they left."""
        back, self.return_to = self.return_to, None
        if back is None:
            return None
        index = int(back.get("index", -1))
        if not 0 <= index < self.index or self.states[self.targets[index].id].done:
            return None
        self._brain("practice_return", to_target=self.targets[index].id)
        return self._enter(index, preface=PRACTICE_RETURN)

    def _task_prepare_beat(self) -> Beat:
        """The preparation window: a silent beat the session listens through."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self.task_phase = "prepare"
        self.floor_open = True
        self._brain(
            "task_prepare", task=task.id, kind=task.kind, item=self.task_item, phase="prepare",
            listen_mode="prepare", seconds=task.clock().prepare_seconds,
        )
        return Beat(
            "task_prepare", "", target.id, waits=True,
            media=self._task_media(task, self.task_item), task=task, task_phase="prepare",
            task_item=self.task_item, listen_mode="prepare",
        )

    def _task_perform_beat(self, *, after_prepare: bool = False) -> Beat:
        """The learner's go, when something must be said first: their preparation time is
        over, or the next item's prompt or recording is put."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        item = self.task_item
        self.task_phase = "perform"
        self.task_attempt = ""
        listen = self._listening(task)
        entry = task.items[item] if 0 <= item < len(task.items) else None
        prompt = entry.prompt if entry is not None and task.response_mode == "spoken_items" else ""
        media = self._task_media(task, item)
        board: tuple[BoardItem, ...] = ()
        if prompt:
            written = self.question_note(prompt, prompt)
            board = (written,) if written is not None else ()
        self.pending_question = prompt or task.instruction
        self.pending_document = True
        self.floor_open = False
        self._brain(
            "task_perform", task=task.id, kind=task.kind, item=item, phase="perform",
            listen_mode=listen, after_prepare=after_prepare, prompt=prompt or None,
        )
        return Beat(
            "task_perform",
            task_perform_card(
                target, task, item=item, listen=listen, prompt=prompt, media=media,
                after_prepare=after_prepare,
            ),
            target.id,
            auto_reveal=board,
            waits=True,
            media=media,
            task=task,
            task_phase="perform",
            task_item=item,
            listen_mode=listen,
        )

    def _task_keys(
        self, task: Task, item: int, *, every: bool, attempted: set[str] | None = None,
    ) -> tuple[str, ...]:
        """The key as the document prints it: this item's, every item's when the whole
        attempt is in, and the task's own."""
        done = self._task_attempted if attempted is None else attempted
        keys: list[str] = []
        if every or not 0 <= item < len(task.items):
            entries = list(enumerate(task.items))
        else:
            entries = [(item, task.items[item])]
        for number, entry in entries:
            if every and f"{task.id}:{number}" not in done:
                continue
            if not entry.key:
                continue
            accepted = f" (also: {', '.join(entry.accepted)})" if entry.accepted else ""
            label = f"{number + 1}. " if len(task.items) > 1 else ""
            keys.append(f"{label}{entry.key}{accepted}")
        all_attempted = all(f"{task.id}:{number}" in done for number in range(len(task.items)))
        if task.key and (not task.items or len(task.items) == 1 or (every and all_attempted)):
            keys.append(task.key)
        return tuple(dict.fromkeys(keys))

    def _task_reveal_items(
        self, task: Task, item: int, *, every: bool, closing_item: int | None = None,
        demonstrated: bool = False,
    ) -> tuple[tuple[str, ...], str, str, str, tuple[BoardItem, ...]]:
        """What the reveal shows: the key lines, the hidden text, the model response and
        why it works, and the notes that carry them, each once. ``demonstrated``: the
        worked example shown with no attempt, all of it."""
        attempted = set(self._task_attempted)
        if closing_item is not None:
            attempted.add(f"{task.id}:{closing_item}")
        if demonstrated:
            attempted |= {f"{task.id}:{number}" for number in range(max(1, len(task.items)))}
        keys = self._task_keys(task, item, every=every, attempted=attempted)
        all_attempted = all(
            f"{task.id}:{number}" in attempted for number in range(len(task.items))
        )
        hidden, model, why = (
            (task.stimulus.hidden_text, task.model_response, task.why_it_works)
            if all_attempted else ("", "", "")
        )
        notes: list[BoardItem] = []
        if keys:
            key_id = f"{task.id}k" if every else f"{task.id}k{item}"
            notes.append(BoardItem(id=key_id, kind="note", text="Key: " + " | ".join(keys)))
        if hidden:
            notes.append(BoardItem(id=f"{task.id}h", kind="note", text=hidden))
        if model:
            notes.append(BoardItem(id=f"{task.id}m", kind="note", text=model))
        board = tuple(note for note in notes if note.id not in self.revealed)
        return keys, hidden, model, why, board

    def _task_attempt(self, text: str, item: int) -> Beat:
        """The attempt is in: the task's grade phase, assessed privately like any item."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self.task_item = item
        self.task_attempt = text
        self.pending_answer = text
        self.pending_question = task.instruction
        self.pending_document = True
        self.task_phase = "grade"
        self._task_modelling = False
        self.floor_open = False
        question_id = self.task_question_id(task, item)
        previous = self.learning_evidence.questions.get(question_id)
        attempt = (previous.attempts if previous is not None else 0) + 1
        assisted = self.learning_evidence.has_assistance(question_id)
        self._brain(
            "task_grade", task=task.id, kind=task.kind, item=item, phase="grade",
            listen_mode=self._listening(task), attempt=attempt,
            revealed=self.task_reveal_ready(task, item), words=len(text.split()),
        )
        card = task_feedback_card(
            target, task, item=item, action="clarify", verdict="uncertain",
            intent="answer", asked=task.instruction, answer=text, attempt=attempt,
        )
        return Beat(
            "task_grade",
            card,
            target.id,
            grades=True,
            listens=True,
            allows_praise=False,
            max_words=int(TEACH["feedbackWordsMax"]) + int(TEACH["teachWordsMax"]),
            question_id=question_id,
            question=task.instruction,
            graded_question=True,
            assisted=assisted,
            task=task,
            task_phase="grade",
            task_item=item,
            listen_mode=self._listening(task),
        )

    def _task_model_beat(
        self, *, decision: TeachingDecision | None = None, said: str = "",
    ) -> Beat:
        """The document's model answer, after the attempt closed: up whole before the
        turn, walked through sentence by sentence. Nothing graded, no praise."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        if self.demonstrates(task):
            # The worked example being demonstrated: spoken over, it goes on.
            return self._task_demo_beat(self.index, self.task_index, said=said)
        item = self.task_item
        every = item + 1 >= len(task.items) or task.reveal == "after_answers"
        keys, hidden, model, why, board = self._task_reveal_items(
            task, item, every=every, closing_item=item,
        )
        self.revealed.update(entry.id for entry in board)
        self._task_modelling = True
        self.task_phase = "grade"
        self.floor_open = False
        self.pending_question = ""
        self._brain(
            "task_model", task=task.id, kind=task.kind, role=task.role, item=item,
            phase="grade", keys=len(keys), hidden=bool(hidden),
            board=[entry.id for entry in board], spoken_over=bool(said) or None,
        )
        words = (
            int(TEACH["teachWordsMax"]) + len(model.split())
            + len(" ".join(keys).split()) + (int(TEACH["replyWordsMax"]) if said else 0)
        )
        return Beat(
            "task_model",
            task_model_card(
                target, task, item=item, keys=keys, hidden=hidden, model=model, why=why,
                choice=self.task_offers_choice(task, item), said=said,
                media=self._task_media(task, item),
            ),
            target.id,
            auto_reveal=board,
            show_first=True,
            listens=bool(said),
            allows_praise=False,
            max_words=words,
            decision=decision,
            question_id=self.task_question_id(task, item),
            task=task,
            task_phase="grade",
            task_item=item,
        )

    def _task_review_beat(self) -> Beat:
        """The document's review question, asked as written: never graded."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self.task_phase = "review"
        self.floor_open = False
        self.pending_question, self.pending_kind = task.reflection, "check_in"
        self.pending_document = True
        self.pending_answer = ""
        self._brain(
            "task_review", task=task.id, kind=task.kind, item=self.task_item, phase="review",
            listen_mode="short", question=task.reflection,
        )
        return Beat(
            "task_review", task_review_card(target, task), target.id, waits=True, task=task,
            task_phase="review", task_item=self.task_item, listen_mode="short",
        )

    def _task_ack_beat(self, text: str) -> Beat:
        """Their answer to the review question is met in a sentence or two."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self.pending_answer = text
        self.floor_open = False
        return Beat(
            "task_ack", task_review_ack_card(target, task, said=text), target.id,
            listens=True, max_words=int(TEACH["reactWordsMax"]) + int(TEACH["engageWordsMax"]),
            task=task, task_phase="review", task_item=self.task_item,
        )

    @staticmethod
    def task_offers_choice(task: Task, item: int) -> bool:
        """Whether the feedback that closes this attempt ends by asking whether they want
        another go at this kind of task or to move on: a practice task's last item, when
        no review question follows; a worked example moves on."""
        return (
            task.role != "worked" and not task.reflection and item + 1 >= len(task.items)
        )

    def _task_choice_beat(self, text: str) -> Beat:
        """Their answer to the choice: the model reads it; code moves by its intent."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self.pending_answer = text
        self.floor_open = False
        return Beat(
            "task_choice", task_choice_card(target, task, said=text), target.id,
            listens=True, max_words=int(TEACH["reactWordsMax"]) + int(TEACH["engageWordsMax"]),
            task=task, task_phase="choice", task_item=self.task_item,
        )

    def _same_kind_ahead(self, task: Task) -> tuple[int, int] | None:
        """The document's next task, from here on, that practises the same skill as
        ``task``, not yet tried: ``(target index, task number)``."""
        for index in range(self.index, len(self.targets)):
            tasks = self.targets[index].tasks
            start = self.task_index + 1 if index == self.index else 0
            for number in range(start, len(tasks)):
                other = tasks[number]
                if other.id in self._task_attempted:
                    continue
                if (
                    other.kind == task.kind
                    and other.response_mode == task.response_mode
                    and other.stimulus.kind == task.stimulus.kind
                ):
                    return index, number
        return None

    def _task_another(self) -> Beat:
        """Another go at this kind of task: the document's next task of the same kind, else
        this task again with a fresh window (a learner-chosen retry, recorded as
        assisted). The document's own material only; no task is invented."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self._brain("task_another", task=task.id, kind=task.kind, item=self.task_item)
        found = self._same_kind_ahead(task)
        if found is not None:
            index, number = found
            if index != self.index:
                return self._go_to_task(index, number)
            other = self.targets[index].tasks[number]
            state = self.states[self.targets[index].id]
            self._task_asked = other.id if state.check_id == other.id else ""
            return self._task_present(
                index, number,
                preface="They asked for another go at this kind of task: agree in a few "
                "words, then this card as written.",
            )
        self.learning_evidence.mark_assisted(self.task_question_id(task, self.task_item))
        return self._task_present(
            self.index, self.task_index, item=0,
            preface="They asked for another go: agree in a few words and give the same task "
            "a fresh preparation and response window. Say explicitly that this is another "
            "attempt at the SAME approved material: the stimulus and questions are unchanged. "
            "Only the attempt window is fresh; do not claim a fresh passage, a new image "
            "or any new material. Keep feedback to the earlier attempt out of this "
            "instruction; do not supply its answer.",
        )

    def _task_closed(
        self, task: Task, item: int, result: TurnResult,
    ) -> tuple[TurnResult, Beat | None]:
        """Where the lesson goes once a closed attempt's feedback (and its model answer)
        has been spoken: the choice of another go, or the next item, review or move."""
        self._task_modelling = False
        if self.task_offers_choice(task, item):
            self.task_phase = "choice"
            self.floor_open = True
            self.pending_question = (
                "whether they want another go at this kind of task or to move on"
            )
            self.pending_kind, self.pending_document = "check_in", False
            self._brain("task_choice", task=task.id, kind=task.kind, item=item)
            return result, None
        return result, self._emit(self._task_after_grade())

    def _task_after_grade(self) -> Beat:
        """What follows the feedback: the next item, the review question, the task's end."""
        task = self.task
        assert task is not None
        if self.wrap_due():
            return self._wrap_beat()
        if self.demonstrates(task):
            # The worked example was shown, not tried: the practice follows.
            return self._task_next()
        remaining = [
            number for number in range(self.task_item, len(task.items))
            if f"{task.id}:{number}" not in self._task_attempted
        ]
        if remaining:
            self.task_item = remaining[0]
            return self._task_perform_beat()
        if task.reflection:
            return self._task_review_beat()
        return self._task_next()

    def _task_next(self, *, asked: bool = False) -> Beat:
        """This task is over. Its outcome goes back to the policy as the task's result
        (``Evidence.task``), and the target goes on with the policy's next move. ``asked``:
        the learner moved on with no attempt, so the target is put aside (flagged to come
        back)."""
        task, target = self.task, self.target
        assert task is not None and target is not None
        self._brain(
            "task_done", task=task.id, kind=task.kind,
            attempted=task.id in self._task_attempted,
        )
        self._last_task = (self.index, self.task_index, self.task_item)
        self._tasks_done.add(task.id)
        asked_by, self._task_asked = self._task_asked, ""
        outcome = self._task_outcomes.get(task.id)
        self._clear_task()
        self.stage = "teach"
        self.pending_question = ""
        self.floor_open = False
        if self.wrap_due():
            return self._wrap_beat()
        state = self.states[target.id]
        if asked_by and state.check_id == asked_by and (outcome is not None or not asked):
            # The task the policy asked is over: its outcome, as its own attempts left it,
            # is its check's (``Evidence.task``); the target goes on from it.
            result = self._task_result(target, task) if outcome is not None else "answered"
            self._brain("task_reported", target=target.id, task=asked_by, result=result)
            return self._go_on(self.index, Evidence.task(asked_by, result), asked=asked)
        if asked and outcome is None:
            return self._put_aside()
        # A practice the learner jumped to and tried is over, whether they moved on from
        # it or it ran out: back to where they left. The policy has its outcome when it
        # reaches that task.
        back = self._return_from_practice()
        if back is not None:
            return back
        if asked:
            return self._put_aside()
        if state.done:
            return self._continue()
        return self._go_on(self.index, None)

    def _task_result(self, target: Any, task: Task) -> str:
        """A finished task's outcome, as its own attempts left it in the ledger: an unaided
        right attempt is independent, a right one after the task's help assisted, a shown
        answer shown, else answered."""
        prefix = f"{target.id}:task:{task.id}"
        results = {
            record.result for qid, record in self.learning_evidence.questions.items()
            if qid == prefix or qid.startswith(prefix + ":")
        }
        return (
            "shown" if "shown" in results else "assisted" if "assisted" in results
            else "independent" if "independent" in results else "answered"
        )

    def _task_skip(self) -> Beat:
        """A move-on read inside a task (INTENT next): the next item, else the task's end
        with nothing graded."""
        task = self.task
        assert task is not None
        self._brain(
            "task_skip", task=task.id, kind=task.kind, item=self.task_item, phase=self.task_phase
        )
        open_attempt = self.task_phase in _ATTEMPTING or self.task_phase == "grade"
        if open_attempt and self.task_item + 1 < len(task.items):
            self.task_item += 1
            return self._task_perform_beat()
        return self._task_next(asked=True)

    def _clear_task(self) -> None:
        self.task_index, self.task_item, self.task_phase = -1, 0, ""
        self.task_attempt = ""
        self._task_modelling = False

    def _leave_task(self) -> None:
        """The lesson leaves the target while a task was running, at the learner's
        request: the task counts as done, so teaching that returns never re-runs it."""
        task = self.task
        if task is not None:
            self._tasks_done.add(task.id)
        self._brain(
            "task_left", task=task.id if task is not None else None, item=self.task_item,
            phase=self.task_phase or None,
        )
        self._task_asked = ""
        self._clear_task()

    def _after_task(
        self, beat: Beat, raw: str, *, interrupted: bool
    ) -> tuple[TurnResult, Beat | None]:
        """A task turn has been spoken (or a silent task beat has passed)."""
        task = self.task
        assert task is not None
        result = TurnResult(speech_of(raw, graded=False), praise_allowed=beat.allows_praise)
        if interrupted:
            if beat.attempt_recorded and beat.task_phase == "grade":
                self.task_phase = "perform"
            self.floor_open = True
            return result, None
        kind = beat.kind
        if kind in ("task_present", "ask"):
            if self._prepares(task):
                return result, self._emit(self._task_prepare_beat())
            if task.response_mode == "spoken_items":
                return result, self._emit(self._task_perform_beat())
            self.task_phase = "perform"
            self.floor_open = True
            return result, None
        if kind in ("task_prepare", "task_perform", "task_review"):
            self.floor_open = True
            return result, None
        if kind == "task_grade":
            decision = beat.decision
            if decision is None or decision.action not in ("advance", "correct"):
                # The attempt stays open: a question was met, or a miss earned one more try.
                if not beat.attempt_recorded:
                    self._record_task(beat)
                self._brain(
                    "task_open", task=task.id, item=self.task_item,
                    action=decision.action if decision is not None else None,
                )
                self.task_phase = "perform"
                self.floor_open = True
                verdict = decision.verdict if decision is not None else None
                return TurnResult(result.speech, verdict, False), None
            self._task_attempted.add(task.id)
            self._task_attempted.add(f"{task.id}:{beat.task_item}")
            if not beat.attempt_recorded:
                self._record_task(beat)
            result = TurnResult(result.speech, decision.verdict, decision.praise_allowed)
            if beat.answer_follows:
                return result, self._emit(self._task_model_beat(decision=decision))
            return self._task_closed(task, beat.task_item, result)
        if kind == "task_model":
            return self._task_closed(task, beat.task_item, result)
        if kind == "task_choice":
            intent = parse_intent(raw)[0]
            if intent in ("question", "feeling", "example"):
                self.floor_open = True
                return result, None
            # Anything else is their answer to the choice, a move on: past the last
            # target, the end offer.
            return result, self._emit(self._task_next(asked=True))
        if kind == "task_ack":
            return result, self._emit(self._task_next())
        return result, None

    def _record_task(self, beat: Beat, *, delivered: bool = True) -> None:
        """A task attempt's accepted assessment goes into the ledger under the task's own
        question id; the latest is the task's outcome the policy is told of."""
        target = self.target
        if target is None or beat.assessment is None or beat.decision is None:
            return
        task = beat.task
        assert task is not None
        if not beat.decision.counts_attempt:
            return
        question_id = self.task_question_id(task, beat.task_item)
        self.learning_evidence.record(
            question_id,
            target.id,
            beat.question,
            beat.assessment,
            replace(beat.decision, result="unassessed")
            if not delivered and beat.decision.result == "shown" else beat.decision,
            assisted=beat.assisted or self.learning_evidence.has_assistance(question_id),
            graded=True,
            provides_assistance=delivered,
        )
        self._task_outcomes[task.id] = beat.assessment

    def _task_learner(self, text: str) -> Beat:
        """The learner spoke inside a task: the choice, the review answer, the attempt."""
        task = self.task
        assert task is not None
        if self.task_phase == "choice":
            return self._task_choice_beat(text)
        if self.task_phase == "review":
            return self._task_ack_beat(text)
        if self.task_phase == "grade" and self._task_modelling:
            return self._task_model_beat(said=text)
        if self.task_phase in _ATTEMPTING:
            return self._task_attempt(text, self.task_item)
        self._brain(
            "task_attempt_joined", task=task.id, item=self.task_item, words=len(text.split())
        )
        return self._task_attempt(f"{self.task_attempt} {text}".strip(), self.task_item)

    def _task_resume(self) -> Beat | None:
        """A restarted worker inside a task: the task put again before the go, the go when
        the learner had not been given it, the feedback from the attempt that was in."""
        if self.task_phase in ("present", "prepare"):
            return self._emit(
                self._task_present(self.index, self.task_index, item=self.task_item)
            )
        if self.task_phase == "perform":
            return None if self.floor_open else self._emit(self._task_perform_beat())
        if self.task_phase == "grade" and self._task_modelling:
            return self._emit(self._task_model_beat())
        if self.task_phase == "grade":
            return self._emit(self._task_attempt(self.task_attempt, self.task_item))
        if self.task_phase == "choice":
            return None if self.floor_open else self._emit(
                self._task_choice_beat(self.pending_answer)
            )
        if self.task_phase == "review":
            return None if self.floor_open else self._emit(self._task_review_beat())
        return None

    # -- chunks, instances and checks written live (REDESIGN 3) --------------------------
    #
    # A target is taught in chunks: each is taught, its instances go up, and its check
    # is asked; the tutor writes the check as it speaks, from the check's intent, criteria,
    # instance and material (``check_block``), and the check opens as the learner heard it.
    # Its answer is judged against the criteria and the material (``assessment_context``),
    # whole: every word said to it since it opened. What the learner shows or claims in any
    # turn credits a criterion (``credit``), which the policy reads.

    def _index(self) -> None:
        """Each check, document question, instance and criterion of the plan by its id. A
        check's practice case is an instance too: it goes up with the check that uses it."""
        for at, target in enumerate(self.targets):
            for chunk in target.chunks:
                for example in chunk.examples:
                    self._examples[example.id] = (at, chunk, example)
                if chunk.check is not None:
                    self._checks[chunk.check.id] = (at, chunk, chunk.check)
                    if chunk.check.case is not None:
                        self._examples[chunk.check.case.id] = (at, chunk, chunk.check.case)
            if target.target_check is not None:
                self._checks[target.target_check.id] = (at, None, target.target_check)
                if target.target_check.case is not None:
                    case = target.target_check.case
                    self._examples[case.id] = (at, None, case)
            for question in target.document_questions:
                self._questions[question.id] = (at, question)
                key = question.key
                if key is not None and question.prompt.strip():
                    answers = [text for text in (key.expected, *key.accept) if text.strip()]
                    self._answer_keys.setdefault(question.prompt, answers)
            for check in target.checks():
                for criterion in check.criteria:
                    self._criteria[criterion.id] = (at, criterion.says)
                if check.uses and check.uses != USES_LEARNER:
                    self._cases.add(check.uses)

    def _quotable_texts(self) -> list[str]:
        """The words the tutor may say again word for word: the document's own (its
        questions, its instances, every example and case in words, and its tasks)."""
        texts: list[str] = []
        for target in self.targets:
            texts += [question.prompt for question in target.document_questions]
            texts += [instance.text for instance in target.instances() if not instance.picture]
            for task in target.tasks:
                texts += [
                    task.instruction, task.reflection, task.model_response, task.why_it_works,
                    task_clock_line(task),
                    task.stimulus.text if task.stimulus.kind == "situation" else "",
                    *(item.prompt for item in task.items),
                ]
        return sorted({" ".join(text.split()).casefold() for text in texts if text.strip()})

    def check_target(self, check_id: str) -> TargetV3 | None:
        """The target that owns the check ``check_id`` (a retrieval check's is an earlier
        target): a check intent's, a document question's or a task's; None for an id the
        plan does not hold."""
        found = self._where(check_id)
        return self.targets[found[0]] if found is not None else None

    def case_of(self, check_id: str) -> Any:
        """The instance the check ``check_id`` works on (its ``uses``), or None: a check on
        the learner's own words, a document question or a task."""
        found = self._checks.get(check_id) if check_id else None
        uses = str(getattr(found[2], "uses", "") or "") if found is not None else ""
        case = self._examples.get(uses) if uses and uses != USES_LEARNER else None
        return case[2] if case is not None else None

    def _where(self, check_id: str) -> tuple[int, str, Any, Any] | None:
        """``(target index, kind, the check, its chunk)`` for an id: a check intent
        (``check``), a document question (``question``) or a task (``task``)."""
        if not check_id:
            return None
        if check_id in self._checks:
            at, chunk, check = self._checks[check_id]
            return at, "check", check, chunk
        if check_id in self._questions:
            at, question = self._questions[check_id]
            chunk = self.targets[at].chunk(question.chunk) if question.chunk else None
            return at, "question", question, chunk
        for at, target in enumerate(self.targets):
            for task in target.tasks:
                if task.id == check_id:
                    return at, "task", task, None
        return None

    def _card_move(
        self, index: int, move: PolicyMove, *, chain: tuple[PolicyMove, ...] = (),
    ) -> Move:
        """``move``, with the moves folded after it in the same turn (``chain``, from
        ``_fold``), as their one card needs them (REDESIGN 5.2): any brief chunks, said in
        passing first (``briefs``); the chunk the turn teaches (points, board, material,
        what they already showed, and its examples, up with it and talked through); the
        instance it puts up; and the check or document question it ends on, with the
        instance that check is built on (its ``case``). An instance an earlier target
        showed, or one never shown, is put in view here. An instance some check works on
        goes up raw (``raw``): what is in it is the learner's to find."""
        target = self.targets[index]
        state = self.states[target.id]
        first = not state.delivered and all(record.attempts == 0 for record in state.checks)
        written = written_aliases(self.all_board_items(), self.revealed)
        points: tuple[Any, ...] = ()
        board: tuple[BoardItem, ...] = ()
        material = lead = chunk_id = ""
        held: tuple[str, ...] = ()
        shown: tuple[tuple[str, str], ...] = ()
        briefs: list[Brief] = []
        examples: list[Any] = []
        materials: list[str] = []
        passing = ""
        instance: Any = None
        case: Any = None
        shows = False
        moves = (move, *chain)
        for delivery in moves:
            inputs = delivery.card_inputs
            if delivery.action == "explain":
                chunk = target.chunk(
                    str(_plain(inputs.get("chunk") or {}).get("id", delivery.ref)),
                )
                if chunk is None:
                    continue
                pending = tuple(
                    item for point in chunk.points for item in point.board
                    if pending_item(item, written)
                )
                for example in chunk.examples:
                    if example.id not in self._cases:
                        examples.append(example)
                    elif instance is None:
                        # An example a check works on goes up with its chunk raw: what is
                        # in it is that check's answer, never talked through.
                        instance, shows = example, True
                if brief(chunk):
                    # Said in passing, a sentence or two: nothing asks on it.
                    briefs.append(Brief(chunk.id, tuple(chunk.points), pending))
                    materials.append(chunk.material.text)
                    continue
                chunk_id, points, lead = chunk.id, tuple(chunk.points), chunk.alt_angle
                material = chunk.material.text
                held = self._held_back(index, chunk.id)
                board = pending
                shown = tuple(
                    (str(entry.get("quote", "")), str(entry.get("says", "")))
                    for entry in _plain(inputs.get("shown") or [])
                    if isinstance(entry, dict) and str(entry.get("quote", "")).strip()
                )
            elif delivery.action == "guide":
                # The guided go on the chunk just taught: its material, no new teaching.
                chunk = target.chunk(str(inputs.get("chunkId", "")))
                if chunk is not None:
                    chunk_id = chunk_id or chunk.id
                    material = material or chunk.material.text
            elif delivery.action == "example":
                found = self._examples.get(
                    str(_plain(inputs.get("example") or {}).get("id", delivery.ref)),
                )
                if found is not None:
                    # A target check's practice case belongs to no chunk.
                    owner = found[1]
                    instance, shows = found[2], True
                    # The chunk the turn teaches names the card; a case shown after it (the
                    # target check's) belongs to no chunk.
                    chunk_id = chunk_id or str(inputs.get("chunkId", "")) or (
                        owner.id if owner else ""
                    )
                    material = material or str(inputs.get("material", "")) or (
                        owner.material.text if owner else ""
                    )
        if briefs:
            board = (*(item for part in briefs for item in part.board), *board)
            # The run said in passing is summed up from its notes: its material is the
            # fidelity guard's, never the card's to elaborate on (``Move.passing``).
            passing = "\n".join(text for text in materials if text.strip())
        asked = next((m for m in moves if m.action == "ask"), None)
        if briefs and not chunk_id and (asked is None or "task" in asked.card_inputs):
            # A turn of brief chunks only is at the first of them.
            chunk_id = briefs[0].chunk_id
        check: dict[str, Any] | None = None
        question = purpose = why = retrieval_of = check_material = check_key = ""
        check_id = check_stage = ask_kind = ""
        document = retry = task_next = False
        media: tuple[Media, ...] = ()
        if asked is not None:
            ask_inputs = asked.card_inputs
            check_id, check_stage = asked.check_id or "", asked.stage
            purpose = str(ask_inputs.get("purpose", ""))
            why = str(ask_inputs.get("why", ""))
            if isinstance(ask_inputs.get("check"), Mapping):
                check = _plain(ask_inputs["check"])
                ask_kind = str(check.get("kind", ""))
                retry = bool(ask_inputs.get("retry"))
                retrieval_of = str(ask_inputs.get("retrieval_of", ""))
                check_material = str(ask_inputs.get("material", ""))
                chunk_id = chunk_id or str(ask_inputs.get("chunkId", ""))
                uses = str(check.get("uses", ""))
                found = self._examples.get(uses) if uses and uses != USES_LEARNER else None
                if found is not None:
                    case = found[2]
                    if instance is None:
                        # The instance the check is built on: this target's goes up first
                        # by the policy; one an earlier target showed (or never showed: its
                        # chunk was credited) is kept in view by the engine (lane C's note).
                        instance, shows = case, uses not in self._instances_shown
                record = asked.state.check(str(check.get("id", "")))
                check_key = f"{CHECK_KEY}{check.get('id')}#{record.asked if record else 1}"
            elif ask_inputs.get("question"):
                question, document = str(ask_inputs["question"]), True
                media = self._media(ask_inputs.get("media") or ())
            task_next = "task" in ask_inputs
        instance_media = self._media(instance.media) if instance is not None else ()
        case_media = self._media(case.media) if case is not None else ()
        example_media = self._media([m for example in examples for m in example.media])
        # The case the check works on stays in view beside the instance the turn shows.
        case_extra = tuple(item for item in case_media if item not in instance_media)
        seen = [*instance_media, *case_extra]
        example_extra = tuple(item for item in example_media if item not in seen)
        seen += example_extra
        media = (
            *example_extra, *instance_media, *case_extra,
            *(item for item in media if item not in seen),
        )
        card = Move(
            target=target,
            number=index + 1,
            total=len(self.targets),
            stage=asked.stage if move.action == "ask" and asked is not None else move.stage,
            point=" ".join(
                point.text for point in (points or tuple(p for b in briefs for p in b.points))
            ),
            check_id=check_id,
            check_stage=check_stage,
            question=question,
            ask_kind=ask_kind,
            board=board,
            lead=lead,
            max_words=self._teach_words(board),
            media=media,
            document=document,
            taught_ahead=first and target.id in self.taught_ahead,
            task_next=task_next,
            written=written,
            need=self.needs.get(target.id, "") if first else "",
            bridge=target.bridge if first else "",
            builds_on=self._builds_on(target) if first else "",
            first=first,
            brisk=target.priority == "optional" and self.short_of_time(),
            retrieval_of=retrieval_of,
            chunk_id=chunk_id,
            points=points,
            material=material,
            shown=shown,
            instance=instance,
            instance_media=instance_media,
            shows=shows,
            raw=instance is not None and instance.id in self._cases,
            case=case,
            case_media=case_media,
            check=check,
            purpose=purpose,
            why=why,
            retry=retry,
            check_material=check_material,
            last_words=self._last_words() if check is not None else "",
            check_key=check_key,
            briefs=tuple(briefs),
            examples=tuple(examples),
            example_media=example_media,
            examples_up=frozenset(
                example.id for example in (*examples, *((instance,) if instance else ()))
                if " ".join(str(example.text).split()).casefold() in self._shown
                or (example.kind == "picture" and example.id in self.revealed)
            ),
            held=held,
            passing=passing,
        )
        self._card_sources = [*self._card_sources[-3:], (card, index, move, tuple(chain))]
        return card

    def _held_back(self, index: int, chunk_id: str) -> tuple[str, ...]:
        """What the later chunks of target ``index`` teach that the slice of ``chunk_id``
        holds too (``ideas_ahead``), each chunk's points as one text: a turn on this chunk
        says none of it, since it is a later part's for the learner to find. A chunk already
        through (credited, passed, shown) is left out."""
        target = self.targets[index]
        state = self.states[target.id]
        return tuple(
            " ".join(point.text for point in later.points)
            for later in ideas_ahead(target.chunks, chunk_id)
            if not (state.chunk(later.id) is not None and state.chunk(later.id).settled)
        )

    def _last_words(self) -> str:
        """The learner's last words, for a check built on them: their end, where an
        answer's content usually lands, bounded like a memory line."""
        words = self._last_heard.split()
        return " ".join(words[-int(MEMORY["maxLineWords"]) :])

    def case_words(self, beat: Beat | None, *, reasks: bool = False) -> tuple[str, ...]:
        """The words of every case the turn of ``beat`` puts up or asks on: the cases it
        offers, the case its next move's check works on, or the open check's when it asks
        that again. A case read aloud inside the asking is the case, never the question
        (``board_speech.asked_text``)."""
        if beat is None:
            return ()
        then = beat.then
        asked = then.case if then is not None and then.asks and not reasks else (
            self.case_of(self.pending_check)
        )
        shown = then.instance if then is not None and then.raw else None
        texts = [item.text for item in beat.cases]
        texts += [str(getattr(case, "text", "") or "") for case in (asked, shown) if case]
        return tuple(dict.fromkeys(text for text in texts if text.strip()))

    def case_points(self, beat: Beat | None, *, reasks: bool = False) -> tuple[str, ...]:
        """The tokens of the cases the turn of ``beat`` puts up or asks on
        (``case_words``'s cases, by id): the card asks for one at the start of the sentence
        that points to its case, and for the question on it after that sentence, so the
        turn's hand-over begins after it (``turns.handover_marked``)."""
        if beat is None:
            return ()
        then = beat.then
        asked = then.case if then is not None and then.asks and not reasks else (
            self.case_of(self.pending_check)
        )
        shown = then.instance if then is not None and then.raw else None
        ids = [item.id for item in beat.cases]
        ids += [str(getattr(case, "id", "") or "") for case in (asked, shown) if case]
        return tuple(dict.fromkeys(i for i in ids if i))

    def _heard_question(self, raw: str, cases: Sequence[str] = (),
                        points: Sequence[str] = ()) -> str:
        """The question a turn handed over on, as the learner heard it: what its last
        ``[[ask]]`` mark asks, to its last question sentence, with a case of ``cases`` it
        read aloud there left out (``asked_text``); else its last question sentence, else
        (the turn ended on an instruction) its last sentence. "" when the learner heard
        nothing of it. A personal question whose receipt was refused (``followup_refused``)
        is not the turn's: the question before it is. A turn the live session settles with
        its transcript, whose marks are stripped, is read from the text the voice said with
        them (``_said_marked``): its question line and its check are one asking (live, 5 Nov
        2026, session c9c94fa7, ledger 18.1: the line held both sentences of "Plan the whole
        speaking route ... Then give me your first sentence ...", and the check its last)."""
        raw = self._said_marked or raw
        found = list(_FOLLOWUP.finditer(raw))
        personal: set[str] = set()
        if found:
            # The personal question ends where its receipt stands: what the turn handed
            # over on was said before it.
            raw = raw[:found[-1].start()]
            personal = _words_of(found[-1].group(1))
        speech = speech_of(raw, graded=False)
        if "<speech>" in speech or "<praise>" in speech:
            from tutor_agent.expression import ExpressionProtocolError, expression_text

            try:
                speech = expression_text(speech, praise_allowed=True, lenient=True)
            except ExpressionProtocolError:
                pass
        asked = asked_text(speech, cases, points) if not personal else ""
        if not asked and not personal:
            # No mark in what was heard: the hand-over after a case's pointer, as code
            # marks it for the board (``turns.handover_marked``).
            sentences = sentences_of(speech)
            start = handover_start(sentences, "", cases, points)
            if start is not None:
                sentences[start] = f"[[{ASK_TOKEN}]] {sentences[start].lstrip()}"
                asked = asked_text("".join(sentences), cases, points)
        if asked:
            return asked
        said = spoken_sentences(speech)
        if personal and said and (
            personal <= _words_of(said[-1]) or _words_of(said[-1]) <= personal
        ):
            said = said[:-1]
        for sentence in reversed(said):
            if sentence.rstrip(" \"'”’)").endswith("?"):
                return sentence
        return said[-1] if said else ""

    def _open_heard(self, move: Move, question: str) -> None:
        """A check is open as the learner heard it: its record keeps the question the tutor
        wrote (a check written live) or the document's own, the board line written for it
        under its key is its line, and the checks asked list it (REDESIGN 3.3)."""
        check_id = move.check_id
        target_id = move.target.id
        self.pending_question = question
        state = self.states[target_id]
        if question and state.check(check_id) is not None:
            self.states[target_id] = state.heard(check_id, question)
        line = ""
        if move.check_key and question:
            line = self._question_lines.get(move.check_key, "")
            if line:
                self._question_lines[question] = line
            if move.check_key in self.questions_written:
                self.questions_written.add(question)
        line = line or self.question_line(question)
        self._open_check = OpenCheck(check_id, question, self.turn_no)
        self._open_purpose = move.purpose
        # The question as heard, which is graded, and the line the board shows for it, which
        # the notes print as its Quick check ("" when no line went up for it).
        self._checks_asked.append({
            "check_id": check_id, "target_id": target_id, "chunk_id": move.chunk_id,
            "question": question, "line": unlabelled(line),
        })
        self._brain(
            "check_opened", target=target_id, check=check_id, question=question or None,
            purpose=move.purpose or None, live=move.check is not None,
        )

    @property
    def open_check(self) -> OpenCheck | None:
        """The check open for the learner's answer, as they heard it; None when the floor
        holds no check (REDESIGN 8.3)."""
        check = self._open_check
        if check is None or self.stage != "ask" or check.check_id != self.pending_check:
            return None
        return check

    def checks_asked(self) -> list[dict[str, Any]]:
        """Every check asked, in order, with its words as heard and the result its target's
        state holds for it now (``snapshot()["checksAsked"]``)."""
        asked = []
        for entry in self._checks_asked:
            state = self.states.get(str(entry["target_id"]))
            record = state.check(str(entry["check_id"])) if state is not None else None
            asked.append({**entry, "result": record.result if record is not None else
                          "unassessed"})
        return asked

    # -- credits ------------------------------------------------------------------------

    @property
    def learner_turn(self) -> int:
        """The learner's turn by its count, as credits read from it are numbered."""
        return self._readings

    @property
    def last_heard(self) -> str:
        """The learner's last words as they were read (an answer's whole, joined)."""
        return self._last_heard

    def open_criteria(self, *, opening: bool = False) -> tuple[Any, ...]:
        """The criteria still open to credit (REDESIGN 3.5): the current target's undecided
        chunks' and target check's, and the next targets' (``credits.lookaheadTargets``);
        every target's for the opening reading."""
        current = self.target.id if self.target is not None else None
        return self.policy.open_criteria(
            self.targets, dict(self.states), current, opening=opening,
        )

    def credit(self, credits: tuple[Credit, ...] | list[Credit], turn_id: int = 0) -> None:
        """Credits read from the learner's own words (REDESIGN 3.5), applied on the turn
        lane: each to the target whose criterion it names. Idempotent; a credit for a
        target already closed is kept as evidence and moves nothing; none makes a target
        mastered."""
        by_index: dict[int, list[Credit]] = {}
        for credit in credits:
            found = self._criteria.get(credit.criterion_id)
            if found is not None:
                by_index.setdefault(found[0], []).append(credit)
        for index, theirs in sorted(by_index.items()):
            target = self.targets[index]
            self.states[target.id] = self.policy.credit(target, self.states[target.id], theirs)
            fresh_ones = [
                credit for credit in theirs
                if not any(
                    kept.criterion_id == credit.criterion_id and kept.kind == credit.kind
                    for kept in self.credits_log
                )
            ]
            self.credits_log += fresh_ones
            self._brain(
                "credited", target=target.id, turn_id=turn_id,
                credits=[f"{c.criterion_id}:{c.kind}" for c in theirs],
                new=len(fresh_ones),
                chunks={
                    key: record.status for key, record in self.states[target.id].chunks.items()
                } or None,
            )

    def _recredit(self, target_id: str) -> None:
        """A state the policy chose before a credit arrived is stored: the credits read for
        that target since are applied again (idempotent), so none is lost."""
        if not self.credits_log:
            return
        index = next((at for at, t in enumerate(self.targets) if t.id == target_id), None)
        if index is None:
            return
        theirs = [
            credit for credit in self.credits_log
            if self._criteria.get(credit.criterion_id, (-1, ""))[0] == index
        ]
        if theirs:
            self.states[target_id] = self.policy.credit(
                self.targets[index], self.states[target_id], theirs,
            )

    def note_evidence_words(self, turn_id: int, words: str, open_ids: frozenset[str]) -> None:
        """The words an evidence reading of learner turn ``turn_id`` reads, and the criteria
        it may credit, kept until its credits come back (``response.accept_credits``)."""
        self._evidence_words[int(turn_id)] = (words, open_ids)
        while len(self._evidence_words) > int(MEMORY["maxExchanges"]):
            self._evidence_words.pop(next(iter(self._evidence_words)))

    def evidence_words(self, turn_id: int) -> tuple[str, frozenset[str]]:
        """The words and open criteria an evidence reading was asked about; once."""
        return self._evidence_words.pop(int(turn_id), ("", frozenset()))

    def _keep_learner_words(self, text: str) -> None:
        """What the learner said, for the fidelity guard (a number they said is theirs)."""
        if not text.strip():
            return
        self._learner_words.append(" ".join(text.split()))
        limit = int(MEMORY["maxRecordChars"])
        while sum(len(words) for words in self._learner_words) > limit and len(
            self._learner_words
        ) > 1:
            self._learner_words.pop(0)

    def fidelity_inputs(self, beat: Beat | None = None) -> FidelityInputs:
        """What the real-time fidelity guard reads for ``beat`` (REDESIGN 4.1, 8.3), as
        ``fidelity.FidelityInputs``: the plan's numbers and sequences, the material the move
        rests on, the learner's words this session, the document's texts a quote may come
        from and its whole text, and whether the turn's hand-over or help is a check's (the
        quote guard's sentences): a turn that hands over on a check, gives help, or puts
        the open question again (an ask beat)."""
        beat = beat if beat is not None else self.last_beat
        fidelity = self.blueprint.fidelity
        then = beat.then if beat is not None else None
        taught = beat.taught if beat is not None else None
        material = "\n".join(
            text for text in dict.fromkeys((
                taught.material if taught is not None else "",
                then.passing if then is not None else "",
                then.material if then is not None else "",
                then.check_material if then is not None else "",
            )) if text
        )
        if not material and self.target is not None:
            chunk = self.target.chunk(self.states[self.target.id].chunk_id or "")
            material = chunk.material.text if chunk is not None else target_material(
                self.target,
            )
        decision = beat.decision if beat is not None else None
        helps = decision is not None and decision.action in (*_HELP_ACTIONS,
                                                              *_SUPPORT_ACTIONS)
        # An ask beat (the ask repair, a question put again) hands the open check over.
        asks = beat is not None and beat.kind in ("ask", "reask")
        return FidelityInputs(
            numbers=tuple(fidelity.numbers) if fidelity is not None else (),
            sequences=tuple(fidelity.sequences) if fidelity is not None else (),
            material=material,
            learner_words=tuple(self._learner_words),
            quotable=tuple(self._document_texts),
            check_or_hint=bool(then is not None and then.asks) or helps or asks,
            document=self.document_text(),
        )

    def document_text(self) -> str:
        """The document's own text, which a quote may come from (the fidelity guard's
        ``document``): the lesson's source, or, for a session given none, the slices of it
        the plan's chunks keep. Read once."""
        if self._document_text is None:
            text = self.source.text() if self.source is not None else ""
            if not text.strip():
                text = "\n".join(
                    chunk.material.text for target in self.targets
                    for chunk in getattr(target, "chunks", ())
                )
            self._document_text = text
        return self._document_text

    # -- the opening, read privately -------------------------------------------------------

    def place_reading(self) -> str:
        """The private card that reads the opening answer: every target's criteria and
        the parts a whole claim may name."""
        words = int(MEMORY["maxLineWords"])
        parts = [
            {"id": target.id, "title": " ".join(title_of(target).split()[:words]),
             "capability": target.capability}
            for target in self.targets
        ]
        opened = self.open_criteria(opening=True)
        self._brain(
            "assess_request", beat="place", criteria=len(opened),
            answer=self._opening_answer or None,
        )
        return place_reading_card(
            asked=self.pending_question, said=self._opening_answer, greeting=self.greeting,
            parts=parts, claimed=list(self.claimed),
            open_criteria=[
                {"id": entry.criterion_id, "says": entry.says, "part": entry.target_id}
                for entry in opened
            ],
        )

    def read_opening(self, raw: str) -> None:
        """The private reading of the opening answer is in: the whole parts they say they
        know (``claimed``, checked first when the lesson reaches each) and the credits
        their words carry, each a quote of their own words. An unreadable reading claims
        and credits nothing."""
        deviations: list[str] = []
        try:
            value = json.loads(raw) if raw.strip() else {}
        except ValueError:
            value, deviations = {}, ["not json"]
        if not isinstance(value, dict):
            value, deviations = {}, ["not an object"]
        named = value.get("claims", None)
        if isinstance(named, list):
            listed = {str(name).strip() for name in named if isinstance(name, str)}
            self.claimed = [target.id for target in self.targets if target.id in listed]
        elif named is not None:
            deviations.append("claims not a list")
        opened = {entry.criterion_id for entry in self.open_criteria(opening=True)}
        credits = read_credits(
            value.get("credits"), open_ids=opened, words=self._opening_answer,
            turn_id=self.learner_turn, deviations=deviations,
        )
        self._brain("claims", claimed=self.claimed or None, via="reading")
        self._brain(
            "opening_read", credits=[f"{c.criterion_id}:{c.kind}" for c in credits] or None,
            deviations=deviations or None,
        )
        self.credit(credits, self.learner_turn)

    def place_beat(self) -> Beat:
        """The turn that meets their opening answer, once it was read: the gist and the
        first move the policy makes with what they claimed and showed (REDESIGN 5.2)."""
        text = self._opening_answer
        move = self._policy_move(0, None, peek=True)
        chain: tuple[PolicyMove, ...] = ()
        ends = "" if move.action in _TEACHING else "ask"
        if not ends:
            chain, ends = self._fold(0, move, taught=self._teaches(0, move))
        # A first target said wholly in passing leads into the next target's first case
        # and its question, in this same turn.
        lead = None if ends else self._lead_on(0, (move, *chain), taught=False)
        owner = self.targets[0]
        if lead is not None:
            following, opens, folded, closing = lead
            self._plan = _Plan(following, (move, *chain, closing, opens, *folded))
            first, _passing = self._lead_on_card(0, (move, *chain), following, opens, folded)
        else:
            self._plan = _Plan(
                0, (move, *chain),
                delivered="" if ends in ("ask", "task") else (move, *chain)[-1].ref,
            )
            first = self._card_move(0, move, chain=chain)
            owner = first.target
            if ends == "guide":
                first = self._tries(first)
        cases = self.offered_cases(first)
        card = place_card(
            asked=self.pending_question, said=text, first=first,
            claimed=[title_of(t) for t in self.targets if t.id in self.claimed],
            gist=self.blueprint.gist if not self.gist_said else "",
            parts=[title_of(t) for t in self.targets],
        )
        if self.greeting and GREETING_MARK not in card:
            card += "\n" + greeting_line(self.greeting)
        return Beat(
            "place",
            card,
            owner.id,
            board=first.board,
            cases=cases,
            # Offered only in case (b): the first move's examples, each by its own token.
            examples=self.offered_examples(first),
            pictures=self.offered_pictures(first),
            # The turn starts on the first target's notes, said in passing when it leads on.
            heading=title_of(owner),
            waits=first.asks or first.tries,
            listens=True,
            max_words=self._turn_words(first, int(TEACH["reactWordsMax"])),
            then=first,
            media=first.media,
            policy=move,
            # Their experience earns no correctness judgement, so nothing in it is praised
            # (``PLACE_NO_PRAISE``; live, 5 Nov 2026, session c1011c5e, ledger 2.1).
            allows_praise=False,
        )

    # -- answers to a check -----------------------------------------------------------------

    def _open_cites(self) -> list[str]:
        """The blocks the check on the floor rests on: its chunk's material, a document
        question's block and its key's cites."""
        found = self._where(self.pending_check)
        if found is None:
            return []
        _at, kind, check, chunk = found
        if kind == "question":
            key = check.key
            return [check.block_id, *(key.cites if key is not None else [])]
        if chunk is not None:
            return list(chunk.material.block_ids)
        return [cite for criterion in getattr(check, "criteria", ()) for cite in criterion.cites]

    def _blocks_text(self, ids: list[str], fallback: str) -> str:
        if self.source is None:
            return fallback
        paragraphs = self.source.by_id()
        texts = [
            paragraphs[block].text for block in dict.fromkeys(ids)
            if block in paragraphs and paragraphs[block].text.strip()
        ]
        return "\n".join(texts) or fallback

    def _instance_text(self, uses: str) -> str:
        """The case a check is built on, as the tutor knows it: what a picture shows (its
        description), or an example's own words. "" for the learner's own words."""
        found = self._examples.get(uses) if uses and uses != USES_LEARNER else None
        if found is None:
            return ""
        example = found[2]
        if example.kind == "picture":
            return " ".join(m.about.strip() for m in self._media(example.media) if m.about)
        return example.text

    def _restore_checks(self, saved: dict[str, Any]) -> None:
        """What a checkpoint holds of the checks: those asked as heard, the credits, the
        check open, the instances put up and the learner's words."""
        self._checks_asked = [
            {key: str(entry.get(key, "")) for key in ("check_id", "target_id", "chunk_id",
                                                     "question", "line")}
            for entry in saved.get("checksAsked", []) if isinstance(entry, dict)
        ]
        self.credits_log = [
            credit for credit in (Credit.from_json(value) for value in saved.get("credits", []))
            if credit is not None
        ]
        opened = saved.get("openCheck")
        self._open_check = OpenCheck(
            str(opened["check_id"]), str(opened["question"]), int(opened["turn_id"]),
        ) if isinstance(opened, dict) and {"check_id", "question", "turn_id"} <= set(
            opened,
        ) else None
        self._open_purpose = str(saved.get("openPurpose", ""))
        self._instances_shown = {
            str(value) for value in saved.get("instancesShown", []) if isinstance(value, str)
        }
        words = saved.get("learnerWords", [])
        self._learner_words = [
            value for value in words if isinstance(value, str)
        ] if isinstance(words, list) else []

    # -- checkpoint --------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """Everything a restarted worker needs to carry on from this exact point: the
        position, every target's state, the ledger, what is on the board and what was
        asked."""
        return {
            "schemaVersion": int(LESSON["blueprintSchemaVersion"]),
            "index": self.index,
            "stage": self.stage,
            "targets": TargetStates(dict(self.states)).to_json(),
            "move": _move_json(self._move),
            "plan": self._plan.to_json() if self._plan is not None else None,
            "claimed": list(self.claimed),
            "teachFirst": self.teach_first,
            "gistSaid": self.gist_said,
            "openingHeard": self._opening_heard,
            "revealed": sorted(self.revealed),
            "learningEvidence": self.learning_evidence.snapshot(),
            "acceptedResponse": self._accepted_response,
            "echoes": [asdict(e) for e in self.echoes],
            "pendingAnswer": self.pending_answer,
            "pendingCheck": self.pending_check,
            "pendingQuestion": self.pending_question,
            "pendingKind": self.pending_kind,
            "pendingDocument": self.pending_document,
            "openAnswer": self.answer.snapshot(),
            "aside": self.aside,
            "asideQuestion": self.aside_question,
            "asideReturnsToQuestion": self._aside_returns_to_question,
            "asideThen": {
                "index": self._aside_src[0], "move": _move_json(self._aside_src[1]),
                "chain": [_move_json(move) for move in self._aside_src[2]],
            } if self._aside_src is not None and self.aside else None,
            "greeting": self.greeting,
            "learnerTold": list(self.learner_told),
            "needs": dict(self.needs),
            "taughtAhead": sorted(self.taught_ahead),
            "namesUsed": self.names_used,
            "floorOpen": self.floor_open,
            "adhocTexts": list(self._adhoc_texts),
            "boardMark": list(self._board_mark),
            "lastSaid": self._bounded_last_said(self._last_said),
            "questionsWritten": sorted(self.questions_written),
            "questionTexts": list(self._question_texts),
            "questionLines": dict(self._question_lines),
            "shown": sorted(self._shown),
            "passagePreviews": dict(self._passage_previews),
            "locale": self.locale,
            "taskIndex": self.task_index,
            "taskItem": self.task_item,
            "taskPhase": self.task_phase,
            "taskAttempt": self.task_attempt,
            "taskModelling": self._task_modelling,
            "taskAttempted": sorted(self._task_attempted),
            "tasksPut": sorted(self._tasks_put),
            "tasksDone": sorted(self._tasks_done),
            "taskAsked": self._task_asked,
            "taskOutcomes": {key: asdict(value) for key, value in self._task_outcomes.items()},
            "lastTurnSpeech": self.last_turn_speech,
            "boardEpoch": self.board_epoch,
            "earlierRuns": list(self.earlier_runs),
            "recapFrom": dict(self._recap_from) if self._recap_from is not None else None,
            "offerTask": list(self._offer_task) if self._offer_task is not None else None,
            "returnTo": dict(self.return_to) if self.return_to is not None else None,
            "elapsedSeconds": self.clock() - self.started_at,
            # REDESIGN 3.8: the checks asked as heard, the credits read, the
            # check open, the instances put up and the learner's words.
            "checksAsked": self.checks_asked(),
            "credits": [credit.to_json() for credit in self.credits_log],
            "openCheck": asdict(self._open_check) if self._open_check is not None else None,
            "openPurpose": self._open_purpose,
            "instancesShown": sorted(self._instances_shown),
            "learnerWords": list(self._learner_words),
        }

    def restore(self, saved: dict[str, Any]) -> None:
        """Carry on from a checkpoint; where the lesson stands afterwards is logged. A
        checkpoint of another plan shape (a v1 or v2 lesson's) is refused: the plan it was
        taught from is planned again, and nothing of it carries into this one.

        All or nothing: the checkpoint is restored into a copy of this engine, swapped in
        only when the whole of it is restored. A refused one (``ValueError``, also for one
        malformed past reading) leaves this engine exactly as it was, so the lesson that
        starts afresh starts from a fresh engine, never a half-restored one."""
        trial = copy.copy(self)
        # The one part restored in place rather than replaced.
        trial.learning_evidence = copy.deepcopy(self.learning_evidence)
        try:
            trial._restore(saved)
        except (KeyError, TypeError, AttributeError, IndexError) as error:
            raise ValueError(f"saved lesson cannot be read: {type(error).__name__}") from error
        self.__dict__.update(trial.__dict__)
        state = self.state
        self._brain(
            "restored",
            index=self.index,
            stage=self.stage,
            target_stage=state.stage if state is not None else None,
            check=self.pending_check or None,
            floor_open=self.floor_open,
            pending_question=self.pending_question or None,
            task=self.task.id if self.task is not None else None,
            phase=self.task_phase or None,
        )

    def _restore(self, saved: dict[str, Any]) -> None:
        if saved.get("schemaVersion") != int(LESSON["blueprintSchemaVersion"]):
            raise ValueError("saved lesson was taught from another plan shape")
        index = int(saved["index"])
        if not 0 <= index < len(self.targets):
            raise ValueError("saved lesson position is not in this lesson")
        if saved["stage"] not in _STAGES:
            raise ValueError("invalid saved lesson stage")
        targets = saved.get("targets")
        entries = targets.get("targets") if isinstance(targets, dict) else None
        restored = TargetStates.from_json(targets).states
        if not isinstance(entries, list) or len(restored) != len(entries):
            # A state that cannot be restored (another policyVersion, an invalid one) would
            # leave the lesson's cursor on a check its target no longer has open: every
            # answer would then fail. Refused, the lesson starts afresh, as a checkpoint of
            # another plan shape does.
            raise ValueError("saved target states cannot all be restored under this policy")
        if saved["stage"] != "opening" and self.targets[index].id not in restored:
            raise ValueError("the saved state of the target the lesson was on is missing")
        self.states = {
            **fresh(target.id for target in self.targets),
            **{key: value for key, value in restored.items() if key in self.states},
        }
        self.index, self.stage = index, saved["stage"]
        self._move = _move_from_json(saved.get("move"), self.states)
        self._plan = _Plan.from_json(saved.get("plan"), self.states)
        self.claimed = [str(t) for t in saved.get("claimed", []) if isinstance(t, str)]
        self.teach_first = bool(saved.get("teachFirst", False))
        self.gist_said = bool(saved.get("gistSaid", False))
        self._opening_heard = str(saved.get("openingHeard", "") or "")
        self.revealed = set(saved["revealed"])
        self.learning_evidence.restore(saved.get("learningEvidence"))
        accepted = saved.get("acceptedResponse")
        self._accepted_response = accepted if isinstance(accepted, dict) else None
        self.echoes = [Echo(str(e["title"]), str(e["said"]), bool(e["right"]),
                            str(e.get("asked") or ""))
                       for e in saved["echoes"]]
        self.pending_answer = str(saved["pendingAnswer"])
        check = _saved_check(saved)
        self.pending_check = check if self.check_target(check) is not None else ""
        self.pending_question = str(saved["pendingQuestion"])
        self.pending_kind = str(saved["pendingKind"])
        self.pending_document = bool(saved.get("pendingDocument", False))
        self.aside = bool(saved.get("aside", False))
        self.aside_question = str(saved.get("asideQuestion", ""))
        self._aside_returns_to_question = bool(saved.get("asideReturnsToQuestion", True))
        self.greeting = str(saved.get("greeting", ""))
        told = saved.get("learnerTold", [])
        self.learner_told = [
            str(line) for line in told if isinstance(line, str) and line.strip()
        ][-2:] if isinstance(told, list) else []
        needs = saved.get("needs", {})
        self.needs = {
            str(key): str(value) for key, value in needs.items()
            if isinstance(value, str) and value.strip()
        } if isinstance(needs, dict) else {}
        self.taught_ahead = set(saved.get("taughtAhead", []))
        self.names_used = int(saved.get("namesUsed", 0))
        self.floor_open = bool(saved["floorOpen"])
        self.answer = OpenAnswer.restore(saved.get("openAnswer"))
        self._adhoc_texts = list(saved.get("adhocTexts", []))
        mark = saved.get("boardMark", [0, 0])
        self._board_mark = (int(mark[0]), int(mark[1])) if isinstance(mark, list) and len(
            mark
        ) == 2 else (0, 0)
        self._last_said = self._bounded_last_said(saved.get("lastSaid", []))
        self.questions_written = set(saved.get("questionsWritten", []))
        texts = saved.get("questionTexts", [])
        self._question_texts = [t for t in texts if isinstance(t, str)] if isinstance(
            texts, list
        ) else []
        lines = saved.get("questionLines", {})
        self._question_lines = {
            str(question): line
            for question, line in (lines.items() if isinstance(lines, dict) else ())
            if isinstance(line, str)
        }
        self._shown = set(saved.get("shown", []))
        previews = saved.get("passagePreviews", {})
        self._passage_previews = {
            key: value for key, value in previews.items()
            if isinstance(key, str) and isinstance(value, str)
        } if isinstance(previews, dict) else {}
        if saved.get("locale") in ENUMS["locale"]:
            self.locale = saved["locale"]
        self._tasks_done = set(saved.get("tasksDone", []))
        self.last_turn_speech = str(saved.get("lastTurnSpeech", ""))
        self.board_epoch = int(saved.get("boardEpoch", 0))
        runs = saved.get("earlierRuns", [])
        self.earlier_runs = [run for run in runs if isinstance(run, dict)] if isinstance(
            runs, list
        ) else []
        self._task_attempted = set(saved.get("taskAttempted", []))
        self._tasks_put = set(saved.get("tasksPut", []))
        self._task_asked = str(saved.get("taskAsked", ""))
        outcomes = saved.get("taskOutcomes", {})
        self._task_outcomes = {}
        for key, value in (outcomes.items() if isinstance(outcomes, dict) else ()):
            try:
                value = dict(value)
                for field_name in ("met_criteria", "missing_criteria"):
                    value[field_name] = tuple(value.get(field_name, ()))
                self._task_outcomes[str(key)] = Assessment(**value)
            except (TypeError, ValueError):
                continue
        self._recap_from = self._saved_position(saved.get("recapFrom"))
        self._offer_task = self._saved_task(saved.get("offerTask"))
        self._restore_checks(saved)
        back = saved.get("returnTo")
        self.return_to = {"index": int(back.get("index", 0))} if isinstance(back, dict) else None
        self._clear_task()
        if self.stage == "task":
            tasks = self.targets[index].tasks
            task_index = int(saved.get("taskIndex", -1))
            if not 0 <= task_index < len(tasks):
                raise ValueError("saved task position is not in this lesson")
            task_item = int(saved.get("taskItem", 0))
            if not 0 <= task_item < max(1, len(tasks[task_index].items)):
                raise ValueError("saved task position is not in this lesson")
            phase = str(saved.get("taskPhase", ""))
            if phase not in ENUMS["taskPhase"]:
                raise ValueError("invalid saved task phase")
            self.task_index, self.task_item, self.task_phase = task_index, task_item, phase
            self.task_attempt = str(saved.get("taskAttempt", ""))
            self._task_modelling = phase == "grade" and bool(saved.get("taskModelling", False))
        self.started_at = self.clock() - float(saved.get("elapsedSeconds", 0.0))
        self._aside_then, self._aside_src = None, None
        destination = saved.get("asideThen")
        if self.aside and isinstance(destination, dict) and isinstance(
            destination.get("index"), int,
        ) and 0 <= destination["index"] < len(self.targets):
            move = _move_from_json(destination.get("move"), self.states)
            saved_chain = destination.get("chain")
            if not isinstance(saved_chain, list):
                # A checkpoint from before chains: the one asking it folded.
                saved_chain = [destination.get("ask")] if destination.get("ask") else []
            chain = tuple(
                found for found in (_move_from_json(entry, self.states) for entry in saved_chain)
                if found is not None
            )
            if move is not None:
                self._aside_src = (destination["index"], move, chain)
                self._aside_then = self._card_move(destination["index"], move, chain=chain)

    def _saved_task(self, value: Any) -> tuple[int, int, int] | None:
        """A checkpointed ``(target, task, item)``, when it is one of this lesson's tasks."""
        if not (isinstance(value, list) and len(value) == 3):
            return None
        if not all(isinstance(entry, int) for entry in value):
            return None
        index, task_no, item = value
        if not 0 <= index < len(self.targets):
            return None
        return (index, task_no, item) if 0 <= task_no < len(self.targets[index].tasks) else None

    def _saved_position(self, value: Any) -> dict[str, Any] | None:
        """A checkpointed recap position, when it is a place in this lesson."""
        if not isinstance(value, dict):
            return None
        try:
            index = int(value["index"])
            stage, via = str(value["stage"]), str(value.get("via", ""))
        except (KeyError, TypeError, ValueError):
            return None
        if not 0 <= index < len(self.targets) or via not in RECAP_VIA:
            return None
        if stage not in _STAGES or stage in ("recap", "done"):
            return None
        if stage == "task":
            task_no = value.get("taskIndex")
            if not isinstance(task_no, int) or not 0 <= task_no < len(self.targets[index].tasks):
                return None
            if value.get("taskPhase") not in ENUMS["taskPhase"]:
                return None
        saved = dict(value)
        saved["offerTask"] = list(self._saved_task(value.get("offerTask")) or ()) or None
        return saved

    @staticmethod
    def _bounded_last_said(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        words = int(MEMORY["maxLineWords"])
        return [
            " ".join(line.split()[:words])
            for line in value[-int(TEACH["lastSaidSentences"]) :]
            if isinstance(line, str) and line.strip()
        ]

    def evidence_summary(self) -> str:
        """The learning evidence for the session record: each target's status, this run's
        question evidence, then each run the learner restarted."""
        statuses = "\n".join(
            f"- [{t.id}] {title_of(t)}: {self.states[t.id].status}"
            + (f" ({', '.join(self.states[t.id].flags)})" if self.states[t.id].flags else "")
            for t in self.targets
        )
        parts = [f"TARGETS:\n{statuses}", self.learning_evidence.summary()]
        for number, run in enumerate(self.earlier_runs, start=1):
            earlier = LearningEvidence()
            earlier.restore(run.get("learningEvidence"))
            summary = earlier.summary()
            if summary:
                parts.append(f"Before they asked to start again (run {number}):\n{summary}")
        return "\n".join(part for part in parts if part)[: int(MEMORY["maxRecordChars"])]

    def lesson_summary(self) -> dict[str, str]:
        """Each target the lesson has reached, as the memory reads it once its turns have
        left the window: what was taught (its chunks' points, whole), the examples shown,
        what the learner showed or said of it, each check as it was asked and how it went in
        their own words, and where the target stands."""
        summaries: dict[str, str] = {}
        for target in self.targets:
            state = self.states[target.id]
            if not _engaged(state):
                continue
            points = [
                point.text for chunk in target.chunks if chunk.id in state.delivered
                for point in chunk.points
            ]
            shown = sum(1 for ref in state.delivered if ref in self._examples)
            asked = []
            for record in state.checks:
                found = self._where(record.check_id)
                words = record.question_as_heard or (
                    found[2].prompt if found is not None and found[1] == "question"
                    else record.check_id
                )
                evidence = self.learning_evidence.questions.get(record.check_id)
                said = (
                    f' They said: "{evidence.evidence}".'
                    if evidence is not None and evidence.evidence else ""
                )
                asked.append(f'Asked: "{words}": {record.result}, {record.attempts} go(es).{said}')
            lines = [f'- "{title_of(target)}" ({state.status}).']
            if points:
                lines.append("  Taught: " + " ".join(points))
            if shown:
                lines.append(f"  Examples shown: {shown}.")
            credited = [c for c in state.credits] + [
                c for record in state.chunks.values() for c in record.credits
            ]
            if credited:
                lines.append(
                    "  They showed or said: "
                    + "; ".join(f'"{c.quote}" ({c.kind})' for c in credited)
                )
            lines += [f"  {line}" for line in asked]
            summaries[target.id] = "\n".join(lines)
        return summaries

    def learner_record(self) -> dict[str, Any]:
        """What the learner record keeps of this lesson for the next one: each target's
        state (status, stage, evidence per item, flags) and the learner's preferences."""
        return {
            # Target ids are the plan's own: the states are kept under the plan they were
            # taught from, and a re-planned lesson carries none of them in.
            "targets": {**TargetStates(dict(self.states)).to_json(), "planId": self.plan_id},
            "preferences": {"teachFirst": self.teach_first, "locale": self.locale},
        }

    @property
    def plan_id(self) -> str:
        """The identity of the compiled plan this lesson is taught from (its digest)."""
        from tutor_agent.checkpoint import lesson_digest

        return lesson_digest(self.blueprint)

    def carry_in(self, saved: dict[str, Any]) -> list[str]:
        """Start from the learner record's target states for this lesson (``TargetStates``
        JSON). Only a target of this plan that the last lesson left unfinished comes in:
        not done, and unseen, in progress or carried over. A state comes in as it was saved
        but for the previous session's clock (its start and end times); every other field
        of the engine is left as it is. States kept under another plan (``planId``: the
        lesson was planned again, and its target ids mean other targets now) come in not at
        all. Returns the ids carried in."""
        if saved.get("planId") != self.plan_id:
            self._brain("carried_in", targets=[], why="another plan")
            return []
        restored = TargetStates.from_json(saved).states
        carried: list[str] = []
        for target in self.targets:
            state = restored.get(target.id)
            if state is None or state.done:
                continue
            if state.status not in ("unseen", "in_progress") and not state.flagged(
                "carried_over"
            ):
                continue
            self.states[target.id] = replace(state, started_at=-1.0, closed_at=-1.0)
            carried.append(target.id)
        self._brain("carried_in", targets=carried)
        return carried

    def resume_beat(self) -> Beat | None:
        """The turn a restarted worker speaks next. ``None`` when the learner has the floor
        or the lesson is done; otherwise the move the lesson was on, or the recap."""
        if self.finished:
            return None
        if (self.aside and self.aside_question) or self.stage == "opening":
            return self._emit(Beat(
                "ask", welcome_back_card(self.listening_question),
                self.target.id if self.target is not None else None,
                waits=True, allows_praise=False, max_words=int(TEACH["engageWordsMax"]),
            ))
        if self._accepted_response is not None and self.target is not None:
            # Re-express the accepted decision; recovery never assesses or spends the
            # same submission twice, and a correction nobody heard is still owed.
            from tutor_agent.lesson.response import accept_assessment

            beat = (
                self._task_attempt(self.pending_answer, self.task_item)
                if self.stage == "task" and self.task is not None else
                self._answer_beat(self.pending_answer)
            )
            return accept_assessment(self, beat, "")
        if self.stage == "recap":
            return self._emit(self._recap_beat())
        if self.stage == "offer" and not (self.floor_open and self.pending_question):
            return self._emit(self._end_offer_beat())
        if self.stage == "task" and self.task is not None:
            return self._task_resume()
        if self.floor_open and self.pending_question:
            return None
        if self.state is not None and self.state.done:
            return self._emit(self._continue())
        self._plan = None
        return self._emit(self._go_on(self.index, None))

    def resume_question(self) -> Beat | None:
        """Put the open question again without spending an attempt. A check whose question
        was cut before it was heard (``_hand_over``) is put on its own: its card restates
        the check (what it must do, the case it names, what a good answer shows, its
        material), and it opens as heard when that turn is."""
        if self._accepted_response is not None:
            return self.resume_beat()
        if self.aside and self.aside_question:
            return self.resume_beat()
        if self._unasked is not None and self.stage != "ask":
            return self._check_again(self._unasked)
        if self.stage != "ask" or not self.pending_question:
            return self.resume_beat()
        return self._emit(Beat(
            "ask",
            ask_card(self.pending_question, document=self.pending_document),
            self.target.id if self.target else None,
            waits=True,
            max_words=int(TEACH["engageWordsMax"]),
        ))

    def _check_again(self, move: Move) -> Beat | None:
        """The ask repair of a check nobody heard asked: the check alone, nothing of the
        idea taught or shown again (its instance is up already)."""
        ask = replace(
            move, points=(), board=(), shows=False, lead="", shown=(), need="", bridge="",
            builds_on="", taught_ahead=False, task_next=False, brisk=False,
            material="", check_material=move.check_material or move.material, media=(),
            briefs=(), examples=(), example_media=(),
        )
        return self._emit(Beat(
            "ask",
            check_card(ask),
            ask.target.id,
            waits=True,
            then=ask,
            max_words=int(TEACH["checkWordsMax"]),
        ))


def _plain(value: Any) -> Any:
    """A policy move's card inputs as plain JSON values."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(by_alias=True)
    return value


def _saved_check(saved: Mapping[str, Any]) -> str:
    """The open check a checkpoint or a kept position names: ``pendingCheck``, or
    ``pendingItem`` in one written before the check took that name."""
    return str(saved.get("pendingCheck", saved.get("pendingItem", "")))


def _move_json(move: PolicyMove | None) -> dict[str, Any] | None:
    if move is None:
        return None
    return {
        "targetId": move.state.target_id, "stage": move.stage, "checkId": move.check_id,
        "action": move.action, "ref": move.ref, "cardInputs": _plain(move.card_inputs),
        "state": move.state.to_json(), "rung": move.rung,
    }


def _move_from_json(value: Any, states: Mapping[str, TargetState]) -> PolicyMove | None:
    """A checkpointed policy move. Its state is its own when it was saved (a move not yet
    heard), else the target's stored one."""
    if not isinstance(value, Mapping):
        return None
    try:
        state = TargetState.from_json(value.get("state")) or states[str(value["targetId"])]
        return PolicyMove(
            stage=str(value["stage"]), check_id=value.get("checkId"),
            action=str(value["action"]), card_inputs=dict(value.get("cardInputs") or {}),
            state=state, ref=str(value.get("ref", "")), rung=int(value.get("rung", 0)),
        )
    except (KeyError, TypeError, ValueError):
        return None


_WORD = re.compile(r"[a-z0-9']+")


def _words_of(text: str) -> set[str]:
    """The words of ``text``, lower case: what tells one spoken sentence from another."""
    return set(_WORD.findall(text.casefold().replace("’", "'")))


@dataclass(frozen=True, slots=True)
class _Plan:
    """What a turn says after its own move, stored once the turn is heard: the target the
    moves belong to, the policy's moves for it in order (looked at, not yet stored), and a
    delivery the turn teaches whose receipt goes to the policy once heard."""

    index: int
    moves: tuple[PolicyMove, ...] = ()
    delivered: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "moves": [_move_json(move) for move in self.moves],
            "delivered": self.delivered,
        }

    @classmethod
    def from_json(cls, value: Any, states: Mapping[str, TargetState]) -> _Plan | None:
        if not isinstance(value, Mapping) or not isinstance(value.get("index"), int):
            return None
        moves = tuple(
            move for move in (_move_from_json(entry, states) for entry in value.get("moves", []))
            if move is not None
        )
        return cls(int(value["index"]), moves, str(value.get("delivered", "")))
