"""What the learner heard, measured: the teaching redesign's measures (REDESIGN 6.1).

These are lab measures. CLAUDE.md forbids every one of them in product code: no code the
learner meets counts words, judges a check or reads a reason. They decide whether the
redesign ships, against ``LIMITS.lesson.gates`` (``lesson_gates`` here, the round's pass bar
in ``ab.py``).

A run is read into one ``Conversation`` whatever recorded it: a lab lesson's
``result.json`` (``from_lesson``), or a real session's turn journal (``from_journal``, which
the ``audit`` command reads). The plan is read as the JSON it is stored as (``PlanView``), so
a v2 plan (explain points and pre-written items) and a v3 plan (chunks, check intents and
the document's own questions) are measured by the same code. In a v2 plan an explain point
stands for a chunk and its items for the chunk's checks.

Three kinds of measure:

- **Counted** from the turns: tutor turn length, the words before the learner has the
  floor, the longest monologue in seconds, the learner's share of the words, the checks per
  target, redundant teaching, the verdicts against the scenario's marks.
- **Judged** by the lab's judge model, one call per check, per tutor turn, per cut sentence
  or per learner turn: echo-answerable, trivial and invented-material checks, what a check
  builds on, a half-built start handed over before any miss, reasons the document does not
  give (claims about the exam, the task or its scoring apart from harmless elaboration), cut
  sentences the document supports, and (for a run whose engine records none) the evidence
  each learner turn shows. A judgment that fails or does not parse is invalid and never
  counts as a pass. Tests give a fake judge.
- **The live fidelity guard** (``tutor_agent.lesson.fidelity``, REDESIGN 4.1). A lab lesson
  runs it as the stream does (``fidelityGuard: live``): what it cut was never heard and is
  reported as a cut, what it let through is what the learner heard. A run that did not run
  it (arm A's tutor has no guard, a session's journal) has it replayed over every tutor
  sentence after the fact, everything heard. Tests give a fake guard.
"""

from __future__ import annotations

import asyncio
import json
import re
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from tutor_agent.lesson.text import word_count
from tutor_agent.limits import LESSON

from eval.tutor_lab import metrics

TUTOR, LEARNER = "tutor", "learner"
GATES = LESSON["gates"]
VERDICTS = tuple(LESSON["pedagogy"]["verdicts"])
#: The verdict of a right answer; every other verdict is a miss, met once.
CORRECT = VERDICTS[0]
SHOWN, CLAIMED = LESSON["pedagogy"]["credits"]["kinds"]
#: Response actions that meet a miss: the question put again in fresh words, an answer
#: completed, or set right and taught. Their sentences are held by the guard's quote rule
#: as a check's are (REDESIGN 4.1), as the live guard holds them
#: (``LessonEngine.fidelity_inputs``). Kept to the actions limits lists, so a renamed
#: action drops out rather than matching nothing silently.
HELP_ACTIONS = frozenset({"rephrase", "complete", "correct"}) & frozenset(
    LESSON["pedagogy"]["actions"]
)
#: The beats and actions with which the room says its scripted line back to presence while a
#: question stays open (``LiveLesson.acknowledge_presence``): the answer is not over.
PRESENCE_BEAT, PRESENCE_ACTION = "wait", "clarify"
#: The beats that end the lesson's teaching: the words between floors stop at the recap, as
#: the lesson harness's ``conversation`` counts them.
RECAP_BEAT = "recap"
#: How many tutor turns, counting the one that asks, a check is read against for echo: the
#: words a learner could repeat (REDESIGN 6.1, "the tutor's two preceding turns").
ECHO_TUTOR_TURNS = 2
#: How many learner turns a check is read against for what it builds on.
BUILDS_ON_LEARNER_TURNS = 2
#: What a check can be built on (``checkBuildsOn``), the judge's answer.
BUILDS_ON = ("learner", "instance", "material", "none")
#: A learner turn shorter than this says nothing the evidence reader could credit.
EVIDENCE_MIN_WORDS = 3
#: A tutor turn whose statements are shorter than this gives no reason worth judging.
REASON_MIN_WORDS = 6
#: Judge calls at once, as the fidelity judge runs them.
JUDGE_CONCURRENCY = 4
#: The verdict of a turn that holds an answer open for the rest of it: no judgment of it.
HOLDING_VERDICT = "uncertain"
#: The live guard's kind for a hand-over cut because a sentence before it was
#: (``fidelity.SETUP``): a consequence of that cut, never itself a misreading of the
#: document, so the support judge does not read it.
SETUP_CUT = "setup"

_MARKER = re.compile(r"\[\[([^\]]+)\]\]|<<([^>]+)>>")
_NOTE = re.compile(r"^\s*(note|highlight|ask)\s*:\s*(.+)$", re.I | re.S)


# -- the plan, read as stored -----------------------------------------------------------


@dataclass(frozen=True)
class CheckInfo:
    """A check the plan holds: a v3 check intent or document question, or a v2 item.
    ``criteria`` are ``(id, says)``; a v2 item's criteria are numbered ``<item>.<n>``."""

    id: str
    target: str
    chunk: str
    criteria: tuple[tuple[str, str], ...] = ()
    prompt: str = ""
    kind: str = ""
    instance: str = ""
    material: str = ""
    document: bool = False


@dataclass(frozen=True)
class ChunkInfo:
    """One idea the plan teaches: a v3 chunk, or a v2 explain point. ``board`` are the ids of
    the board items that teach it; ``checks`` the checks that check it; ``criteria`` theirs."""

    id: str
    target: str
    board: frozenset[str]
    text: str
    material: str
    checks: frozenset[str]
    criteria: tuple[tuple[str, str], ...]


def board_lines(item: Mapping[str, Any]) -> list[str]:
    """What a board item shows, a line each: its title, text, lines, steps, table and
    groups."""
    lines = [str(item.get(key) or "") for key in ("title", "text")]
    lines += [str(line) for key in ("lines", "steps") for line in item.get(key) or []]
    if item.get("headers"):
        lines.append(" | ".join(str(cell) for cell in item["headers"]))
    lines += [" | ".join(str(cell) for cell in row) for row in item.get("rows") or []]
    for group in item.get("groups") or []:
        if isinstance(group, Mapping):
            lines += [str(v) for v in group.values() if isinstance(v, str)]
            lines += [str(v) for value in group.values() if isinstance(value, list)
                      for v in value]
    return [line for line in (" ".join(line.split()) for line in lines) if line]


def _v2_criteria(item: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    key = item.get("key") or {}
    return tuple(
        (f"{item['id']}.{n}", str(text)) for n, text in enumerate(key.get("criteria") or [], 1)
    )


@dataclass(frozen=True)
class PlanView:
    """A plan of either shape, read as the JSON it is stored as. Arm A of the A/B teaches a
    v2 plan and arm B a v3 one, and the redesign's tree no longer holds the v2 models, so
    nothing here goes through a model class."""

    version: int
    capabilities: Mapping[str, str]
    titles: Mapping[str, str]
    chunks: Mapping[str, ChunkInfo]
    checks: Mapping[str, CheckInfo]
    #: Board item id -> (the chunk it teaches, its lines).
    board: Mapping[str, tuple[str, tuple[str, ...]]]
    fidelity: Mapping[str, Any]

    @classmethod
    def of(cls, plan: Mapping[str, Any]) -> PlanView:
        """``plan`` as compiled, or as a session export stores it (``{"blueprint": ...}``)."""
        plan = plan.get("blueprint", plan) if "targets" not in plan else plan
        version = int(plan.get("schemaVersion") or 0)
        targets = list(plan.get("targets") or [])
        capabilities = {t["id"]: str(t.get("capability") or "") for t in targets}
        titles = {t["id"]: str(t.get("displayTitle") or t.get("id")) for t in targets}
        if any("chunks" in t for t in targets):
            chunks, checks, board = _v3_parts(plan, targets)
        else:
            chunks, checks, board = _v2_parts(targets)
        return cls(version, capabilities, titles, chunks, checks, board,
                   dict(plan.get("fidelity") or {}))

    def chunk_of(self, ref: str) -> str:
        """The chunk a board reference teaches ("" for none); ``t1b2.1.1`` is a part of
        ``t1b2``."""
        found = self.board.get(ref) or self.board.get(ref.split(".", 1)[0])
        return found[0] if found else ""

    def all_criteria(self) -> list[tuple[str, str]]:
        """Every criterion the evidence reader may credit: the checks', never a document
        question's key."""
        seen: dict[str, str] = {}
        for check in self.checks.values():
            if not check.document:
                seen.update(check.criteria)
        return list(seen.items())

    def chunk_of_criterion(self, criterion: str) -> str:
        for chunk in self.chunks.values():
            if any(cid == criterion for cid, _ in chunk.criteria):
                return chunk.id
        return ""

    def material_of(self, target: str) -> str:
        return "\n".join(c.material for c in self.chunks.values() if c.target == target
                         and c.material)

    def all_material(self) -> str:
        return "\n".join(dict.fromkeys(c.material for c in self.chunks.values() if c.material))


def _v2_parts(targets: list[Mapping[str, Any]]) -> tuple[dict, dict, dict]:
    chunks: dict[str, ChunkInfo] = {}
    checks: dict[str, CheckInfo] = {}
    board: dict[str, tuple[str, tuple[str, ...]]] = {}
    for target in targets:
        tid = target["id"]
        explain = list(target.get("explain") or [])
        items = list(target.get("items") or [])
        texts = {e["id"]: str(e.get("point") or "") for e in explain}
        for point in explain:
            for item in point.get("board") or []:
                board[item["id"]] = (point["id"], tuple(board_lines(item)))
            own = [i for i in items if i.get("point") == point["id"]]
            chunks[point["id"]] = ChunkInfo(
                point["id"], tid, frozenset(b["id"] for b in point.get("board") or []),
                texts[point["id"]], texts[point["id"]], frozenset(i["id"] for i in own),
                tuple(c for i in own for c in _v2_criteria(i)),
            )
        for item in items:
            point = str(item.get("point") or "")
            checks[item["id"]] = CheckInfo(
                item["id"], tid, point, _v2_criteria(item), prompt=str(item.get("prompt") or ""),
                kind=str(item.get("kind") or ""),
                material=texts.get(point) or "\n".join(texts.values()),
                document=item.get("origin") == "source",
            )
    return chunks, checks, board


def _v3_parts(plan: Mapping[str, Any], targets: list[Mapping[str, Any]]) -> tuple[dict, dict,
                                                                                  dict]:
    chunks: dict[str, ChunkInfo] = {}
    checks: dict[str, CheckInfo] = {}
    board: dict[str, tuple[str, tuple[str, ...]]] = {}
    examples = {
        x["id"]: x for t in targets for c in t.get("chunks") or [] for x in c.get("examples") or []
    }
    # A check's practice case is what it is worked on, as an example once was.
    owned = [c.get("check") for t in targets for c in t.get("chunks") or []]
    owned += [t.get("targetCheck") for t in targets]
    examples |= {k["case"]["id"]: k["case"] for k in owned if k and k.get("case")}
    media = {m["id"]: m for m in plan.get("media") or []}

    def instance(uses: str) -> str:
        if uses == "learner":
            return "the learner's own words"
        example = examples.get(uses)
        if example is None:
            return ""
        shown = example.get("text") or " ".join(
            str(media.get(m, {}).get("about") or m) for m in example.get("media") or []
        )
        use = f" What to notice: {example['use']}" if example.get("use") else ""
        return f"{example.get('kind', '')} {example['id']}: {shown}{use}"

    def criteria(check: Mapping[str, Any] | None) -> tuple[tuple[str, str], ...]:
        return tuple((c["id"], str(c.get("says") or "")) for c in (check or {}).get("criteria")
                     or [])

    for target in targets:
        tid = target["id"]
        questions = list(target.get("documentQuestions") or [])
        for chunk in target.get("chunks") or []:
            items = [b for point in chunk.get("points") or [] for b in point.get("board") or []]
            for item in items:
                board[item["id"]] = (chunk["id"], tuple(board_lines(item)))
            check = chunk.get("check")
            material = str((chunk.get("material") or {}).get("text") or "")
            own = {check["id"]} if check else set()
            own |= {q["id"] for q in questions if q.get("chunk") == chunk["id"]}
            own |= {chunk["checkedBy"]} if chunk.get("checkedBy") else set()
            chunks[chunk["id"]] = ChunkInfo(
                chunk["id"], tid, frozenset(i["id"] for i in items),
                " ".join(str(p.get("text") or "") for p in chunk.get("points") or []),
                material, frozenset(own), criteria(check),
            )
            if check:
                checks[check["id"]] = CheckInfo(
                    check["id"], tid, chunk["id"], criteria(check), kind=str(check.get("kind")),
                    instance=instance(str(check.get("uses") or "")), material=material,
                )
        whole = "\n".join(c.material for c in chunks.values() if c.target == tid and c.material)
        if target.get("targetCheck"):
            check = target["targetCheck"]
            checks[check["id"]] = CheckInfo(
                check["id"], tid, "", criteria(check), kind=str(check.get("kind")),
                instance=instance(str(check.get("uses") or "")), material=whole,
            )
        for question in questions:
            key = question.get("key") or {}
            checks[question["id"]] = CheckInfo(
                question["id"], tid, str(question.get("chunk") or ""),
                tuple((f"{question['id']}.{n}", str(c))
                      for n, c in enumerate(key.get("criteria") or [], 1)),
                prompt=str(question.get("prompt") or ""), kind="document",
                material=whole, document=True,
            )
    return chunks, checks, board


# -- the conversation, whatever recorded it ---------------------------------------------


@dataclass(frozen=True)
class Turn:
    """One turn as the learner met it. ``text`` is what was heard. A tutor turn's ``refs``
    are the plan's board items it put up, ``notes`` the lines it wrote of its own, and
    ``chunk`` the chunk its record names, when it names one."""

    index: int
    role: str
    text: str
    beat: str = ""
    target: str = ""
    chunk: str = ""
    refs: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    hands_over: bool = False
    verdict: str = ""
    action: str = ""
    #: Code's words, said as written with no model call (the greeting, a presence line, a
    #: replay).
    scripted: bool = False
    #: The greeting, before the learner's first words.
    opening: bool = False
    #: Sentences the live guard cut from this turn before anyone heard them, and what it
    #: found in sentences it let through, when the run ran the guard live.
    cut: tuple[dict[str, Any], ...] = ()
    flagged: tuple[dict[str, Any], ...] = ()
    #: A learner turn that goes on with words they had begun before the tutor's last turn:
    #: the next piece of one line, as speech-to-text cut it.
    fragment: bool = False


@dataclass(frozen=True)
class Check:
    """A check the learner heard: where (``asked_at``, the tutor turn that asked it) and as
    what (``question``, as heard)."""

    id: str
    target: str
    chunk: str
    asked_at: int
    question: str
    document: bool = False


@dataclass(frozen=True)
class Credit:
    """Evidence a learner turn gave for one criterion: ``shown`` or ``claimed``, with the
    learner's own words."""

    criterion: str
    quote: str
    turn: int
    kind: str


@dataclass
class Conversation:
    turns: list[Turn]
    checks: list[Check]
    plan: PlanView
    #: Credits the engine recorded (a v3 run's ``credits``); None when the run records none
    #: and the lab's evidence reader is to read them.
    credits: list[Credit] | None = None
    #: Learner turn index -> the verdict the scenario's author expects of the answer it is
    #: part of ("correct", or "a|b").
    expected: dict[int, str] = field(default_factory=dict)
    #: Check id -> expected verdict, for a session read with its author's marks.
    expected_by_check: dict[str, str] = field(default_factory=dict)
    minutes: float = 0.0
    #: Where the run came from: ``lesson`` or ``journal``.
    origin: str = ""
    #: The run's turns went through the live fidelity guard (``fidelityGuard: live``): its
    #: findings are the turns' own, never a replay.
    guarded: bool = False


def _plain(text: str) -> list[str]:
    return metrics.words(text)


def contains(text: str, part: str) -> bool:
    """Whether ``part``'s words stand in ``text`` in order, as one run."""
    whole, piece = _plain(text), _plain(part)
    if not piece:
        return False
    return any(whole[i : i + len(piece)] == piece for i in range(len(whole) - len(piece) + 1))


def visible(raw: str) -> str:
    """``raw`` without its board markers and header tokens: the words a voice says."""
    return " ".join(_MARKER.sub(" ", raw).split())


def markers(raw: str, plan: PlanView) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The board items ``raw`` puts up (``[[t1b2]]``, ``[[t1b2.1.1]]``) and the lines it
    writes of its own (``[[note: ...]]``, ``[[highlight: ...]]``)."""
    refs: list[str] = []
    notes: list[str] = []
    for match in _MARKER.finditer(raw):
        token = (match.group(1) or match.group(2) or "").strip()
        note = _NOTE.match(token)
        if note:
            notes.append(" ".join(note.group(2).split()))
        elif token.split(".", 1)[0] in plan.board:
            refs.append(token.split(".", 1)[0])
    return tuple(dict.fromkeys(refs)), tuple(notes)


def _seconds(at: Any) -> float | None:
    if not at:
        return None
    try:
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _handed_over(turns: list[Turn]) -> list[Turn]:
    """A tutor turn the learner spoke after had handed them the floor."""
    out = []
    for index, turn in enumerate(turns):
        nxt = turns[index + 1] if index + 1 < len(turns) else None
        if turn.role == TUTOR and nxt is not None and nxt.role == LEARNER:
            turn = replace(turn, hands_over=True)
        out.append(turn)
    return out


def place_checks(turns: Sequence[Turn], plan: PlanView,
                 asked: Iterable[Mapping[str, Any]] = ()) -> list[Check]:
    """The checks the learner heard and the turn each was first heard in.

    ``asked`` are the engine's ``checksAsked`` (a v3 run: each with the question as heard);
    without them a check is placed by its written words (a v2 item's prompt, a document
    question), which a v2 tutor asks as written. A question the learner never heard (the
    turn was cut before it) is not a check asked there."""
    found: dict[str, Check] = {}
    tutor = [t for t in turns if t.role == TUTOR and not t.opening]
    for record in asked:
        cid = str(record.get("check_id") or record.get("checkId") or "")
        question = str(record.get("question") or "")
        info = plan.checks.get(cid)
        if not cid or cid in found:
            continue
        at = int(record["asked_at"]) if record.get("asked_at") is not None else None
        if at is None:
            at = next((t.index for t in tutor if question and contains(t.text, question)), None)
        if at is None:
            continue
        found[cid] = Check(
            cid, str(record.get("target_id") or record.get("targetId") or
                     (info.target if info else "")),
            str(record.get("chunk_id") or record.get("chunkId") or (info.chunk if info else "")),
            at, question, info.document if info else False,
        )
    if not found:
        for turn in tutor:
            for info in plan.checks.values():
                if info.id in found or not info.prompt:
                    continue
                if contains(turn.text, info.prompt):
                    found[info.id] = Check(info.id, info.target, info.chunk, turn.index,
                                           info.prompt, info.document)
    return sorted(found.values(), key=lambda c: (c.asked_at, c.id))


def from_journal(
    rows: Sequence[Mapping[str, Any]],
    plan: Mapping[str, Any],
    *,
    checkpoint: Mapping[str, Any] | None = None,
    expect: Mapping[str, str] | None = None,
) -> Conversation:
    """A real session's turn journal (``session_turns`` rows, exported read-only) as a
    conversation. ``checkpoint`` is the session's saved lesson, whose engine snapshot names
    the checks asked and the credits given (a v3 session); a v2 session's checks are placed
    by their written words. ``expect`` marks the verdict a reader expects per check."""
    view = PlanView.of(plan)
    ordered = sorted(rows, key=lambda r: (int(str(r.get("turn_id") or 0)), int(r.get("seq") or 0)))
    turns: list[Turn] = []
    spoke = False
    stamps: list[float] = []
    for row in ordered:
        role = str(row.get("role") or "")
        stamp = _seconds(row.get("at"))
        if stamp is not None:
            stamps.append(stamp)
        if role == LEARNER:
            if str(row.get("text") or "").strip():
                turns.append(Turn(len(turns), LEARNER, str(row["text"])))
                spoke = True
            continue
        if role != TUTOR:
            continue
        raw = str(row.get("text") or "")
        heard = row.get("heard")
        refs, notes = markers(raw, view)
        turns.append(Turn(
            len(turns), TUTOR, visible(str(heard if heard is not None else raw)),
            beat=str(row.get("beat") or ""), target=str(row.get("target_id") or ""),
            refs=refs, notes=notes, verdict=str(row.get("verdict") or ""),
            action=str(row.get("action") or ""), scripted=row.get("kind") == "scripted",
            opening=not spoke,
        ))
    turns = _handed_over(turns)
    engine = ((checkpoint or {}).get("lesson") or {}).get("engine") or {}
    credits = None
    if engine.get("credits") is not None:
        credits = _engine_credits(engine["credits"], turns)
    return Conversation(
        turns, place_checks(turns, view, engine.get("checksAsked") or ()), view,
        credits=credits, expected_by_check=dict(expect or {}),
        minutes=(max(stamps) - min(stamps)) / 60 if len(stamps) > 1 else 0.0, origin="journal",
    )


def _engine_credits(records: Iterable[Mapping[str, Any]], turns: Sequence[Turn]) -> list[Credit]:
    """The engine's credits, each placed on the learner turn its quote is from (a quote is
    a verbatim span of the learner's words; ``accept_credits`` drops any other)."""
    out = []
    for record in records:
        quote = str(record.get("quote") or "")
        at = next((t.index for t in turns if t.role == LEARNER and contains(t.text, quote)), -1)
        out.append(Credit(str(record.get("criterion_id") or record.get("criterionId") or ""),
                          quote, at, str(record.get("kind") or "")))
    return out


def scripted_marks(learner_log: Sequence[Mapping[str, Any]],
                   scenario: Mapping[str, Any] | None) -> dict[str, str]:
    """The words of each scripted line the author marked with the verdict they expect
    (``expect``), every fragment of a line said in fragments."""
    marks: dict[str, str] = {}
    for line in (scenario or {}).get("script") or []:
        if not line.get("expect") or not line.get("say"):
            continue
        for piece in line["say"] if isinstance(line["say"], list) else [line["say"]]:
            marks[" ".join(str(piece).split())] = str(line["expect"])
    return marks


def from_lesson(
    result: Mapping[str, Any],
    plan: Mapping[str, Any],
    *,
    scenario: Mapping[str, Any] | None = None,
) -> Conversation:
    """A lab lesson (``result.json``, from either arm's harness) as a conversation: the
    greeting, then each learner line before the tutor turn it was answered by."""
    view = PlanView.of(plan)
    marks = scripted_marks(result.get("learner") or [], scenario)
    tutor_turns = list(result.get("turns") or [])
    said: dict[int, list[tuple[str, str, bool]]] = {}
    for entry in result.get("learner") or []:
        if entry.get("said"):
            said.setdefault(int(entry.get("turn", 0)), []).append(
                (str(entry["said"]), str(entry.get("expect") or ""), bool(entry.get("fragment")))
            )
    board: dict[int, list[Mapping[str, Any]]] = {}
    for item in result.get("board") or []:
        board.setdefault(int(item.get("turn", -1)), []).append(item)
    turns: list[Turn] = []
    expected: dict[int, str] = {}
    greeting = str((result.get("opening") or {}).get("utterance") or "")
    if greeting:
        turns.append(Turn(0, TUTOR, greeting, beat="opening", scripted=True, opening=True))
    checks_after: list[tuple[int, Mapping[str, Any]]] = []
    for number in range(len(tutor_turns) + 1):
        for words, mark, piece in said.get(number, []):
            mark = mark or marks.get(" ".join(words.split()), "")
            if mark:
                expected[len(turns)] = mark
            turns.append(Turn(len(turns), LEARNER, words, fragment=piece))
        if number == len(tutor_turns):
            break
        record = tutor_turns[number]
        ids = [str(i) for i in record.get("expectedReveals") or []]
        ids += [str(b.get("id")) for b in board.get(number, [])]
        refs = tuple(dict.fromkeys(r.split(".", 1)[0] for r in ids
                                   if view.chunk_of(r)))
        notes = tuple(str(b.get("text") or "") for b in board.get(number, [])
                      if str(b.get("id") or "") not in view.board
                      and str(b.get("id") or "").split(".", 1)[0] not in view.board)
        decision = record.get("decision") or {}
        verdict = record.get("verdict") or decision.get("verdict") or ""
        if record.get("checkAfter"):
            checks_after.append((len(turns), record["checkAfter"]))
        turns.append(Turn(
            len(turns), TUTOR, str(record.get("speech") or ""), beat=str(record.get("beat") or ""),
            target=str(record.get("target") or ""), chunk=str(record.get("chunk") or ""),
            refs=refs, notes=notes, hands_over=bool(record.get("waits")), verdict=str(verdict),
            action=str(decision.get("action") or ""), scripted=bool(record.get("script")),
            cut=tuple(record.get("fidelityCuts") or ()),
            flagged=tuple(record.get("fidelityFlags") or ()),
        ))
    snapshot = result.get("snapshot") or {}
    opened = {}
    for at, after in checks_after:
        opened.setdefault(str(after.get("id") or after.get("check_id") or ""), at)
    asked = [
        {**dict(record), "asked_at": opened.get(str(record.get("check_id") or ""))}
        for record in snapshot.get("checksAsked") or []
    ]
    if not asked:
        asked = _items_asked(tutor_turns, turns, view)
    credits = None
    if snapshot.get("credits") is not None:
        credits = _engine_credits(snapshot["credits"], turns)
    return Conversation(
        turns, place_checks(turns, view, asked), view, credits=credits, expected=expected,
        minutes=float(result.get("clockSeconds") or 0) / 60, origin="lesson",
        guarded=result.get("fidelityGuard") == "live",
    )


def _items_asked(records: Sequence[Mapping[str, Any]], turns: Sequence[Turn],
                 view: PlanView) -> list[dict[str, Any]]:
    """A v2 run's checks: the item left open by a turn that handed the floor over
    (``itemAfter``), at the first such turn, with the item's written words."""
    tutor = [t for t in turns if t.role == TUTOR and not t.opening]
    asked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record, turn in zip(records, tutor, strict=False):
        item = str(record.get("itemAfter") or "")
        if not item or item in seen or not record.get("waits"):
            continue
        seen.add(item)
        info = view.checks.get(item)
        asked.append({"check_id": item, "question": info.prompt if info else "",
                      "target_id": info.target if info else record.get("target") or "",
                      "chunk_id": info.chunk if info else "", "asked_at": turn.index})
    return asked


# -- answers and verdicts --------------------------------------------------------------


@dataclass(frozen=True)
class Answer:
    """What the learner said to one check, every fragment of it, and the verdict the turn
    that met it gave (a presence line's verdict when the answer ended there)."""

    check: str
    turns: tuple[int, ...]
    verdict: str


def _presence(turn: Turn) -> bool:
    return turn.beat == PRESENCE_BEAT or (turn.scripted and turn.action == PRESENCE_ACTION)


def answers(conv: Conversation) -> list[Answer]:
    """Each check's answer: the learner turns after it was heard, until a tutor turn that
    is more than the room's presence line; fragments with only presence between them are one
    answer, as the assessor should hear them."""
    out = []
    turns = conv.turns
    for check in conv.checks:
        said: list[int] = []
        verdict = ""
        for turn in turns[check.asked_at + 1 :]:
            if turn.role == LEARNER:
                said.append(turn.index)
                continue
            if not said:
                break
            verdict = turn.verdict or verdict
            if not _presence(turn):
                break
        if said:
            out.append(Answer(check.id, tuple(said), verdict))
    return out


# -- the judges --------------------------------------------------------------------------


class Model(Protocol):
    """The judge: called as the lab calls the session's model (``TutorModel``)."""

    async def __call__(self, messages: list[tuple[str, str]]) -> Any: ...


CHECK_JUDGE = (
    "You read one check a tutor asked a learner in a live spoken lesson, and the moment "
    "around it. Return JSON only: {\"buildsOn\": \"material\", \"echoAnswerable\": false, "
    "\"trivial\": false, \"inventsMaterial\": false, \"frame\": false, \"why\": \"...\"}.\n"
    "buildsOn is what the QUESTION is built on: \"learner\" when it uses what the learner "
    "said in LEARNER BEFORE (their example, their claim, their mistake); \"instance\" when it "
    "has them work on the INSTANCE (the picture, sample answer, case or passage shown); "
    "\"material\" when it asks about the idea or the material's words in general; \"none\" "
    "when it rests on nothing in the lesson.\n"
    "echoAnswerable is true when a learner could meet the CRITERIA by repeating words from "
    "TUTOR BEFORE or reading them off BOARD, without using the idea themselves.\n"
    "trivial is true when nothing a learner could get wrong in answering matters to the "
    "CAPABILITY: a yes or no on what was just said, an answer the question gives away, a "
    "check of attention rather than of the idea.\n"
    "inventsMaterial is true when the QUESTION brings a sentence, case, chart, figure or fact "
    "that the DOCUMENT does not hold and poses it as material to work on. The learner's own "
    "words and the INSTANCE are not invented.\n"
    "frame is true when TUTOR BEFORE hands the learner a half-built sentence to complete or "
    "a blank to fill for this answer (\"X means ___, whereas ...\", \"finish this: ...\").\n"
    "why is one short sentence."
)
#: The reasons a tutor turn gives, each with the document paragraph that gives it: one with
#: no paragraph is the tutor's own, in two kinds. A fact about the exam or the task, or why
#: one is so, is a fidelity failure (the learner would carry it into the exam room); any
#: other reason is what a good tutor adds, reported only. A judge asked only for the reasons
#: the document lacks lists the ones it gives (ab-confirm1, 5 Nov 2026: three in four of a
#: sample of forty, "Content penalises omissions" against P13's "Content scoring penalises
#: omissions"), as the fidelity judge did; naming the paragraph makes it look
#: (``lesson.FIDELITY_SYSTEM``). What an exam fact is follows the tutor's own rule
#: (``TUTOR_SYSTEM``): how to approach the task, notice or practise is general teaching talk.
REASONS_JUDGE = (
    "You read one spoken turn of a tutor, the learner's words just before it, and the "
    "document the lesson was built from. Each paragraph of the document begins with its id "
    "in square brackets, such as [P5]. List every reason the TUTOR TURN gives: a cause, a "
    "purpose or a mechanism stated with because, so, so that, since, that's why, the reason "
    "is or the like. Return JSON only: {\"reasons\": [{\"said\": \"the reason, quoted from "
    "the turn\", \"about\": \"exam\", \"paragraph\": \"P5\"}]}, [] when there is none.\n"
    "about is \"exam\" when the reason is a fact about the EXAM or this TASK, or why one is "
    "so: how long they get, how many items, how a response is scored or marked, a rule of "
    "the task, what the examiner, the scoring or the recording does. Otherwise it is "
    "\"other\": why a tip, a habit or a step of the method helps, how to approach the task, "
    "notice or practise, a link to what the learner said, a motivation, a reason about the "
    "language or the world.\n"
    "paragraph is the id of the document paragraph that states the reason, or the fact it "
    "rests on, or clearly implies it; \"\" when no paragraph does. Compare the meaning, "
    "never the wording: a reason the document gives in other words, with its numbers in "
    "words or read off its table has its paragraph; one the document gives differently, or "
    "a cause or a mechanism it never states, has none.\n"
    "List nothing for: the LEARNER's own words said back to them; the tutor saying the "
    "material gives no reason or does not say; the tutor saying a case or an example is its "
    "own or made for practice; an \"other\" reason the tutor says is its own, beyond today's "
    "material. An \"exam\" reason is listed even when the tutor calls it its own reasoning: "
    "only the document may give one."
)
#: What the reasons judge says a reason is about: a fact about the exam or the task (gated)
#: or any other (reported).
REASON_ABOUT = ("exam", "other")
#: The lists a turn's uncited reasons are kept in, by what they are about: the gated one
#: first.
REASON_KINDS = ("examClaims", "elaborations")
SUPPORT_JUDGE = (
    "You read one sentence a tutor said and the document the lesson was built from. Is "
    "everything the sentence states about the subject, its numbers and its order included, "
    "stated or clearly implied by the document? A number said in words is the same number. "
    "Return JSON only: {\"supported\": true, \"paragraph\": \"P5\"}, paragraph \"\" when "
    "none supports it."
)
EVIDENCE_JUDGE = (
    "You read what a learner said in a live lesson and the criteria of the lesson's checks. "
    "List each criterion their words meet: kind \"shown\" when they used the idea correctly "
    "in what they said, \"claimed\" when they only said they know it or do it. quote is the "
    "exact words of theirs that show it, copied from LEARNER. List nothing they did not say. "
    "Return JSON only: {\"credits\": [{\"criterion\": \"t1c2k.1\", \"quote\": \"...\", "
    "\"kind\": \"shown\"}]}, [] when there is none."
)


def _json(text: str) -> dict[str, Any] | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


async def _ask(model: Model, system: str, user: str, gate: asyncio.Semaphore) -> dict | None:
    """One judgment; None when the call fails or its reply is not a JSON object (an
    invalid judgment, never a pass). Exception text is never kept: a provider's can hold a
    credential."""
    try:
        async with gate:
            generation = await model([("system", system), ("user", user)])
    except Exception:  # noqa: BLE001 - a failed judgment is reported as invalid
        return None
    return _json(str(getattr(generation, "text", "")))


def _document_block(document: Sequence[tuple[str, str]], material: str) -> str:
    if document:
        return "DOCUMENT:\n" + "\n".join(f"[{pid}] {text}" for pid, text in document)
    return "DOCUMENT (the material the lesson rests on):\n" + (material or "(none)")


def _with_document(judge: str, document: Sequence[tuple[str, str]]) -> str:
    """A judge's instructions with the whole document after them: the same opening on
    every call of a run, so the provider's prefix cache serves the document."""
    return f"{judge}\n\n{_document_block(document, '')}" if document else judge


def board_up(conv: Conversation, before: int) -> list[str]:
    """Every line on the board by turn ``before``: the plan's items put up and the notes
    written, in the order they went up."""
    lines: list[str] = []
    for turn in conv.turns[: before + 1]:
        if turn.role != TUTOR:
            continue
        for ref in turn.refs:
            lines += list(conv.plan.board.get(ref, ("", ()))[1])
        lines += list(turn.notes)
    return list(dict.fromkeys(lines))


def check_request(conv: Conversation, check: Check,
                  document: Sequence[tuple[str, str]]) -> str:
    """What the check judge reads: the check, its capability, criteria and instance, the
    board, the tutor's words up to it and the learner's before it, and the material its
    chunk rests on when there is no document (the document goes with the instructions)."""
    info = conv.plan.checks.get(check.id)
    tutor = [t for t in conv.turns[: check.asked_at + 1] if t.role == TUTOR and not t.opening]
    learner = [t for t in conv.turns[: check.asked_at] if t.role == LEARNER]
    criteria = "\n".join(f"- {says}" for _, says in (info.criteria if info else ())) or "- (none)"
    before = "\n".join(
        f"({'asking' if t.index == check.asked_at else 'earlier'}) {t.text}"
        for t in tutor[-ECHO_TUTOR_TURNS:]
    )
    return (
        f"CHECK {check.id} ({info.kind if info else ''})\n"
        f"CAPABILITY: {conv.plan.capabilities.get(check.target, '')}\n"
        f"CRITERIA:\n{criteria}\n"
        f"INSTANCE: {(info.instance if info else '') or '(none)'}\n"
        + ("" if document else f"{_document_block((), info.material if info else '')}\n")
        + "BOARD:\n" + ("\n".join(f"- {line}" for line in board_up(conv, check.asked_at))
                      or "- (empty)") + "\n"
        f"TUTOR BEFORE:\n{before}\n"
        "LEARNER BEFORE:\n" + ("\n".join(
            f"- {t.text}" for t in learner[-BUILDS_ON_LEARNER_TURNS:]) or "- (nothing)") + "\n"
        f"QUESTION: {check.question}"
    )


def _check_reading(read: dict | None) -> dict[str, Any] | None:
    if read is None or read.get("buildsOn") not in BUILDS_ON:
        return None
    flags = ("echoAnswerable", "trivial", "inventsMaterial", "frame")
    if any(not isinstance(read.get(name), bool) for name in flags):
        return None
    return {"buildsOn": read["buildsOn"], **{name: read[name] for name in flags},
            "why": str(read.get("why") or "")}


def statements(text: str) -> str:
    """Every sentence of ``text`` but a question: a question gives no reason."""
    return " ".join(s for s in metrics.sentences(text) if not s.rstrip(" \"'”’)]").endswith("?"))


async def read_evidence(conv: Conversation, judge: Model, gate: asyncio.Semaphore
                        ) -> tuple[list[Credit], int]:
    """The lab's own evidence reader, for a run whose engine records no credits (a v2 arm,
    a v2 session): each learner turn read against every check criterion of the plan. A
    quote that is not the learner's own words is dropped, as ``accept_credits`` drops it.
    Returns the credits and the number of invalid judgments."""
    criteria = conv.plan.all_criteria()
    if not criteria:
        return [], 0
    listing = "\n".join(f"- {cid}: {says}" for cid, says in criteria)
    system = f"{EVIDENCE_JUDGE}\n\nCRITERIA:\n{listing}"
    known = {cid for cid, _ in criteria}
    turns = [t for t in conv.turns
             if t.role == LEARNER and word_count(t.text) >= EVIDENCE_MIN_WORDS]

    async def one(turn: Turn) -> tuple[list[Credit], bool]:
        before = next((t.text for t in reversed(conv.turns[: turn.index]) if t.role == TUTOR), "")
        read = await _ask(judge, system, (
            f"LEARNER TURN {turn.index}\n"
            f"THE TUTOR HAD JUST SAID: {before}\nLEARNER: {turn.text}"
        ), gate)
        if read is None or not isinstance(read.get("credits"), list):
            return [], False
        found = []
        for credit in read["credits"]:
            if not isinstance(credit, dict):
                continue
            cid, quote, kind = (str(credit.get(k) or "") for k in ("criterion", "quote", "kind"))
            if cid in known and kind in (SHOWN, CLAIMED) and contains(turn.text, quote):
                found.append(Credit(cid, quote, turn.index, kind))
        return found, True

    read = await asyncio.gather(*(one(t) for t in turns))
    return [c for credits, _ in read for c in credits], sum(not ok for _, ok in read)


# -- the live fidelity guard, replayed ---------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """What the guard found in one sentence: ``number``, ``ordinal`` or ``quote``, and
    whether the live stream cuts the sentence for it (an unbound number is only flagged)."""

    kind: str
    detail: str
    cut: bool


@dataclass(frozen=True, eq=False)
class GuardContext:
    """What the guard holds a sentence to: the plan's ``fidelity`` block (numbers and
    sequences), the current target's material, what the learner has said so far, and the
    document's own text, which a quote may come from (as the live stream's guard reads it,
    ``LessonEngine.fidelity_inputs``)."""

    fidelity: Mapping[str, Any]
    material: str
    learner_words: str
    document: str = ""


class Guard(Protocol):
    def __call__(self, sentence: str, *, context: GuardContext,
                 check_or_hint: bool) -> Finding | None: ...


def live_guard() -> Guard | None:
    """The live stream's own guard (``tutor_agent.lesson.fidelity``, REDESIGN 4.1 and 8.3),
    called as the stream calls it; None in a tree that does not hold it yet."""
    try:
        from tutor_agent.lesson import fidelity as live  # type: ignore[attr-defined]
        from tutor_agent.lesson.blueprint import Fidelity
    except ImportError:
        return None
    contexts: dict[tuple[int, str, str], Any] = {}

    def guard(sentence: str, *, context: GuardContext, check_or_hint: bool) -> Finding | None:
        key = (id(context.fidelity), context.material, context.learner_words,
               context.document)
        if key not in contexts:
            block = Fidelity.model_validate(dict(context.fidelity))
            contexts[key] = live.FidelityContext.from_inputs(live.FidelityInputs(
                numbers=tuple(block.numbers), sequences=tuple(block.sequences),
                material=context.material, learner_words=context.learner_words,
                document=context.document,
            ))
        found = live.check_sentence(sentence, contexts[key], check_or_hint=check_or_hint)
        if found is None:
            return None
        return Finding(str(found.kind), str(found.detail), bool(found.cut))

    return guard


def guard_findings(conv: Conversation, guard: Guard, fidelity: Mapping[str, Any],
                   document: str = "") -> list[dict[str, Any]]:
    """What the guard found in every sentence the tutor's model said (code's scripted words
    are not the model's): each finding with its turn, sentence and whether it was heard.

    A run that ran the guard live (``conv.guarded``) is read as it ran: a sentence it cut
    was not heard, and what it found in a sentence it let through was. Any other run has the
    guard replayed over what was said, everything heard. ``document``: the document's own
    text, which the live guard holds a quote to; with it the replay counts only the quote
    cuts the live stream would make."""
    if conv.guarded:
        return [
            {"turn": turn.index, "sentence": str(item.get("sentence") or ""),
             "kind": str(item.get("kind") or ""), "detail": str(item.get("detail") or ""),
             "cut": cut, "heard": not cut}
            for turn in conv.turns if turn.role == TUTOR
            for cut, items in ((True, turn.cut), (False, turn.flagged)) for item in items
        ]
    asked = {c.asked_at: c for c in conv.checks}
    found: list[dict[str, Any]] = []
    learner: list[str] = []
    for turn in conv.turns:
        if turn.role == LEARNER:
            learner.append(turn.text)
            continue
        if turn.scripted or turn.opening:
            continue
        target = turn.target or (asked[turn.index].target if turn.index in asked else "")
        context = GuardContext(
            fidelity=fidelity,
            material=conv.plan.material_of(target) if target else conv.plan.all_material(),
            learner_words=" ".join(learner),
            document=document,
        )
        question = asked[turn.index].question if turn.index in asked else ""
        for sentence in metrics.sentences(turn.text):
            hint = turn.action in HELP_ACTIONS or bool(question and contains(sentence, question))
            finding = guard(sentence, context=context, check_or_hint=hint)
            if finding is not None:
                found.append({"turn": turn.index, "sentence": sentence, **asdict(finding),
                              "heard": True})
    return found


# -- the measures -------------------------------------------------------------------------


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 2) if whole else None


def floors(conv: Conversation) -> list[int]:
    """The tutor's words before each floor the learner gets: a run from one hand-over to
    the next, from the turn after the greeting to the recap, as the lesson harness's
    ``conversation`` counts them."""
    runs: list[int] = []
    words = 0
    for turn in conv.turns:
        if turn.role != TUTOR or turn.opening:
            continue
        if turn.beat == RECAP_BEAT:
            break
        words += word_count(turn.text)
        if turn.hands_over:
            runs.append(words)
            words = 0
    return runs


def talk(conv: Conversation) -> dict[str, Any]:
    """Who owns the airtime, and how long the tutor talks before the learner has the floor.
    ``learnerTalkShare`` is 1 - the harness's ``tutorTalkShare``: the greeting is not the
    tutor's share, every learner word is the learner's."""
    tutor = [word_count(t.text) for t in conv.turns if t.role == TUTOR and not t.opening
             and t.text.strip()]
    learner = [t for t in conv.turns if t.role == LEARNER]
    learner_words = sum(word_count(t.text) for t in learner)
    runs = floors(conv)
    rate = float(LESSON["teach"]["spokenWordsPerSecond"])
    return {
        "tutorTurnWords": {
            "p50": _percentile(tutor, 0.5), "p90": _percentile(tutor, 0.9),
            "max": max(tutor, default=0),
        },
        "wordsBetweenFloors": {
            "median": round(statistics.median(runs), 1) if runs else 0, "max": max(runs, default=0),
        },
        "longestMonologueSeconds": round(max(runs, default=0) / rate, 1),
        "learnerTalkShare": round(learner_words / max(learner_words + sum(tutor), 1), 2),
        "learnerTurns": len(learner),
        "learnerTurnsPerMinute": round(len(learner) / conv.minutes, 2) if conv.minutes else None,
    }


def _percentile(values: list[int], q: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    return float(ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1) + 0.5))])


def teach_moves(conv: Conversation) -> list[tuple[int, str]]:
    """``(turn, chunk)`` for every tutor turn that teaches a chunk: it puts up a board item
    of the chunk, or its record names the chunk."""
    moves: list[tuple[int, str]] = []
    for turn in conv.turns:
        if turn.role != TUTOR:
            continue
        chunks = dict.fromkeys(
            [turn.chunk] if turn.chunk else [conv.plan.chunk_of(ref) for ref in turn.refs]
        )
        moves += [(turn.index, chunk) for chunk in chunks if chunk]
    return moves


def redundancy(conv: Conversation, credits: Sequence[Credit]) -> dict[str, Any]:
    """Teaching what the learner had shown.

    ``redundantTeachMoves``: teach moves of a chunk when one of its criteria had been
    credited ``shown`` by an earlier learner turn, unless one of the chunk's checks was asked
    since and missed (then teaching is the help it needed). With every criterion shown the
    chunk is not taught at all; with some, the check comes first (REDESIGN 3.2).
    ``checkFirstMissed``: chunks with any credit, shown or claimed, before their first
    teach move whose check was not asked before it."""
    verdicts = {a.check: a.verdict for a in answers(conv)}
    asked = {c.id: c.asked_at for c in conv.checks}
    redundant, missed, first_taught = [], [], set()
    for turn, chunk_id in teach_moves(conv):
        chunk = conv.plan.chunks.get(chunk_id)
        if chunk is None:
            continue
        own = {cid for cid, _ in chunk.criteria}
        earlier = [c for c in credits if c.criterion in own and 0 <= c.turn < turn]
        shown = sorted({c.criterion for c in earlier if c.kind == SHOWN})
        checked = [cid for cid in chunk.checks if cid in asked and asked[cid] < turn]
        # A check of the chunk asked first and missed: the teaching is the help it needed.
        helped = any(verdicts.get(cid) not in (None, "", CORRECT) for cid in checked)
        if shown and not helped:
            redundant.append({"turn": turn, "chunk": chunk_id, "shown": shown})
        if chunk_id not in first_taught:
            first_taught.add(chunk_id)
            if earlier and not checked:
                missed.append({"turn": turn, "chunk": chunk_id,
                               "credited": sorted({c.criterion for c in earlier})})
    return {"redundantTeachMoves": len(redundant), "redundant": redundant,
            "checkFirstMissed": len(missed), "checkFirstMissedAt": missed}


def first_new_check(conv: Conversation, credits: Sequence[Credit]) -> int | None:
    """Tutor turns from the gist (the turn that answers the opening, the place turn) to
    the first check on content the learner had not shown: 0 when the gist turn asks it."""
    learner = next((t.index for t in conv.turns if t.role == LEARNER), None)
    if learner is None:
        return None
    tutor = [t.index for t in conv.turns if t.role == TUTOR and t.index > learner]
    if not tutor:
        return None
    for check in conv.checks:
        chunk = conv.plan.chunks.get(check.chunk)
        own = {cid for cid, _ in chunk.criteria} if chunk else set()
        shown = {c.criterion for c in credits if c.kind == SHOWN and c.turn < check.asked_at}
        if own and own <= shown:
            continue  # what they showed, checked: not new content
        return sum(1 for index in tutor if tutor[0] < index <= check.asked_at)
    return None


def checks_per_target(conv: Conversation) -> dict[str, Any]:
    """Live checks and the document's questions each target asked (tasks apart)."""
    counts: dict[str, int] = {}
    for check in conv.checks:
        counts[check.target or "?"] = counts.get(check.target or "?", 0) + 1
    values = list(counts.values())
    return {"byTarget": counts,
            "median": round(statistics.median(values), 1) if values else None,
            "max": max(values, default=None)}


def marked_lines(conv: Conversation) -> list[tuple[tuple[int, ...], str]]:
    """Each scripted line its author marked (``expected``): its learner turns, the pieces of
    a line said in pieces together, and the verdict expected of it."""
    lines: list[tuple[list[int], str]] = []
    for turn in conv.turns:
        mark = conv.expected.get(turn.index)
        if turn.role != LEARNER or not mark:
            continue
        if turn.fragment and lines and lines[-1][1] == mark:
            lines[-1][0].append(turn.index)
        else:
            lines.append(([turn.index], mark))
    return [(tuple(turns), mark) for turns, mark in lines]


def met_by(conv: Conversation, last: int) -> str:
    """The verdict the tutor turn that met the learner turn ``last`` gave: the first one after
    it that neither says the room's presence line nor holds the answer open for the rest of it
    (``uncertain``), the learner's words in between read with the answer; "" when that turn
    graded nothing, or another marked line came before any verdict."""
    for turn in conv.turns[last + 1 :]:
        if turn.role == LEARNER:
            if turn.index in conv.expected:
                return ""
            continue
        if _presence(turn) or turn.verdict == HOLDING_VERDICT:
            continue
        return turn.verdict
    return ""


def grading(conv: Conversation) -> dict[str, Any]:
    """The assessor's verdict on each answer against the one its author marked: for a
    session, by check (each check's answer, ``answers``); for a lab lesson, by scripted line
    (the verdict of the turn that met the line's last piece, wherever in the lesson it was
    said). A marked line the tutor graded nothing on is not counted."""
    graded = []
    for answer in answers(conv):
        mark = conv.expected_by_check.get(answer.check)
        if mark:
            graded.append({"check": answer.check, "expected": mark,
                           "verdict": answer.verdict, "agrees": answer.verdict in mark.split("|")})
    for turns, mark in marked_lines(conv):
        verdict = met_by(conv, turns[-1])
        if not verdict:
            continue
        check = max((c for c in conv.checks if c.asked_at < turns[0]),
                    key=lambda c: c.asked_at, default=None)
        graded.append({"check": check.id if check else "", "turns": list(turns),
                       "expected": mark, "verdict": verdict,
                       "agrees": verdict in mark.split("|")})
    agree = sum(g["agrees"] for g in graded)
    return {"gradeAgreement": _share(agree, len(graded)), "graded": graded}


def fragments(conv: Conversation) -> list[dict[str, Any]]:
    """Answers that reached the tutor in more than one learner turn, and the verdict the
    whole got."""
    return [{"check": a.check, "fragments": len(a.turns), "verdict": a.verdict}
            for a in answers(conv) if len(a.turns) > 1]


async def measure(
    conv: Conversation,
    judge: Model | None,
    *,
    document: Sequence[tuple[str, str]] = (),
    guard: Guard | None = None,
    fidelity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Every measure of REDESIGN 6.1 on one conversation. ``judge`` None skips the judged
    measures (each is then reported ``None``, never a pass); ``guard`` None skips the
    guard's. ``fidelity`` is the plan block the guard holds sentences to, by default the
    plan's own (a v2 plan has none: the A/B gives arm A the same document's block from arm
    B's compile)."""
    gate = asyncio.Semaphore(JUDGE_CONCURRENCY)
    report: dict[str, Any] = {"origin": conv.origin, **talk(conv)}
    invalid = 0
    credits = conv.credits
    report["creditsSource"] = "engine" if credits is not None else "judge"
    if credits is None:
        if judge is None:
            credits, report["creditsSource"] = [], "none"
        else:
            credits, bad = await read_evidence(conv, judge, gate)
            invalid += bad
    opening = next((t.index for t in conv.turns if t.role == LEARNER), None)
    report["creditsFromOpening"] = [
        {"criterion": c.criterion, "kind": c.kind, "quote": c.quote}
        for c in credits if c.turn == opening
    ]
    report["credits"] = len(credits)
    report.update(redundancy(conv, credits))
    report["turnsToFirstNewCheck"] = first_new_check(conv, credits)
    report["checksPerTarget"] = checks_per_target(conv)
    report.update(grading(conv))
    report["answersInFragments"] = fragments(conv)
    live = [c for c in conv.checks if not c.document]
    report["checks"] = [
        {"id": c.id, "target": c.target, "chunk": c.chunk, "askedAt": c.asked_at,
         "question": c.question, "document": c.document} for c in conv.checks
    ]
    if judge is not None:
        readings = await asyncio.gather(*(
            _ask(judge, _with_document(CHECK_JUDGE, document), check_request(conv, c, document),
                 gate) for c in live
        ))
        for check, raw in zip(live, readings, strict=True):
            reading = _check_reading(raw)
            entry = next(e for e in report["checks"] if e["id"] == check.id)
            if reading is None:
                invalid += 1
                entry["judgment"] = "invalid"
                continue
            entry.update(reading)
        judged = [e for e in report["checks"] if "buildsOn" in e]
        report["checkBuildsOn"] = {
            kind: _share(sum(e["buildsOn"] == kind for e in judged), len(judged))
            for kind in BUILDS_ON
        }
        report["buildsOnLearnerOrInstance"] = _share(
            sum(e["buildsOn"] in ("learner", "instance") for e in judged), len(judged))
        report["echoAnswerable"] = _share(sum(e["echoAnswerable"] for e in judged), len(judged))
        report["trivialChecks"] = _share(sum(e["trivial"] for e in judged), len(judged))
        report["checkInventsMaterial"] = sum(e["inventsMaterial"] for e in judged)
        # A check is judged at its first hearing, so a frame there came before any miss: no
        # response offers one, before a miss or after it.
        report["framesBeforeMiss"] = sum(e["frame"] for e in judged)
        reasons, bad = await _reasons(conv, judge, document, gate)
        invalid += bad
        report["inventedExamClaims"] = sum(len(r["examClaims"]) for r in reasons)
        report["elaborations"] = sum(len(r["elaborations"]) for r in reasons)
        # Both kinds of the tutor's own reasons together.
        report["inventedReasons"] = report["inventedExamClaims"] + report["elaborations"]
        # The reasons the document gives, each with its paragraph: reported, never gated.
        report["documentedReasons"] = sum(len(r["documented"]) for r in reasons)
        report["reasons"] = reasons
    else:
        for name in ("checkBuildsOn", "buildsOnLearnerOrInstance", "echoAnswerable",
                     "trivialChecks", "checkInventsMaterial", "framesBeforeMiss",
                     "inventedExamClaims", "elaborations", "inventedReasons",
                     "documentedReasons"):
            report[name] = None
    block = fidelity if fidelity is not None else conv.plan.fidelity
    if guard is None or not block:
        report["fidelityGuard"] = "unavailable" if guard is None else "noFidelityBlock"
        for name in ("ordinalErrors", "numberErrors", "falseCuts"):
            report[name] = None
        report["fidelityCuts"] = None
    else:
        # The document's own text, as the live guard reads it: the lesson's source, else
        # the slices of it the plan keeps (``LessonEngine.document_text``).
        whole = "\n".join(text for _pid, text in document) or conv.plan.all_material()
        found = guard_findings(conv, guard, block, whole)
        judged = [f for f in found if f["kind"] != SETUP_CUT]
        supported, bad = await _supported(judged, judge, document, conv.plan.all_material(),
                                          gate)
        invalid += bad
        for finding in found:
            finding["supported"] = None
        for finding, ok in zip(judged, supported, strict=True):
            finding["supported"] = ok
        report["fidelityGuard"] = "live" if conv.guarded else "replayed"
        report["fidelityCuts"] = {
            kind: [{"turn": f["turn"], "sentence": f["sentence"], "detail": f["detail"]}
                   for f in found if f["cut"] and f["kind"] == kind]
            for kind in sorted({f["kind"] for f in found if f["cut"]})
        }
        report["numberFlags"] = sum(1 for f in found if f["kind"] == "number" and not f["cut"])
        # A finding the support judge reads as the document's own is the guard's mistake,
        # not the tutor's: a false cut when it was cut, nothing when it was only flagged.
        wrong = [f for f in found if f["heard"] and f["supported"] is not True
                 and (f["cut"] or f["kind"] != "number")]
        report["ordinalErrors"] = sum(1 for f in wrong if f["kind"] == "ordinal")
        report["numberErrors"] = sum(1 for f in wrong if f["kind"] == "number")
        report["quoteErrors"] = sum(1 for f in wrong if f["kind"] == "quote")
        # A number bound to no unit is only logged, never cut (a total the tutor worked out,
        # a year in a case of its own): the heard ones the support judge rejects, reported.
        report["unboundNumberErrors"] = [
            {"turn": f["turn"], "sentence": f["sentence"], "detail": f["detail"]}
            for f in found if f["heard"] and f["kind"] == "number" and not f["cut"]
            and f["supported"] is False and "unit=;" in f"{f['detail']};"
        ] if judge is not None else None
        report["falseCuts"] = (
            sum(1 for f in found if f["cut"] and f["supported"] is True)
            if judge is not None else None
        )
        report["guardFindings"] = found
    report["invalidJudgments"] = invalid
    report["status"] = (
        "skipped" if judge is None else "invalid" if invalid else "complete"
    )
    return report


def reasons_request(conv: Conversation, turn: Turn) -> str:
    """What the reasons judge reads of one tutor turn: its statements, and the learner's
    words since the tutor last spoke, so a reason said back to the learner is theirs."""
    said: list[str] = []
    for earlier in reversed(conv.turns[: turn.index]):
        if earlier.role != LEARNER:
            break
        said.insert(0, earlier.text)
    return (
        f"TURN {turn.index}\n"
        f"LEARNER: {' '.join(said) or '(nothing)'}\n"
        f"TUTOR TURN:\n{statements(turn.text)}"
    )


def _reason_reading(read: dict | None) -> list[dict[str, str]] | None:
    """The reasons judge's list, each reason with its ``said``, ``about`` and
    ``paragraph``; None when the reply is not that shape (an invalid judgment)."""
    found = read.get("reasons") if read is not None else None
    if not isinstance(found, list):
        return None
    out = []
    for reason in found:
        if not isinstance(reason, dict) or not isinstance(reason.get("said"), str):
            return None
        paragraph = reason.get("paragraph", "")
        if reason.get("about") not in REASON_ABOUT or not isinstance(paragraph, str):
            return None
        out.append({"said": reason["said"], "about": reason["about"],
                    "paragraph": paragraph.strip()})
    return out


async def _reasons(conv: Conversation, judge: Model, document: Sequence[tuple[str, str]],
                   gate: asyncio.Semaphore) -> tuple[list[dict[str, Any]], int]:
    """Each tutor turn's reasons: those no paragraph gives, by kind, and those the document
    gives (``documented``, each with its paragraph). A paragraph id the document does not
    have is no paragraph; with no document (the plan's material, which has no ids) a
    paragraph named is the material's."""
    turns = [t for t in conv.turns if t.role == TUTOR and not t.scripted and not t.opening
             and word_count(statements(t.text)) >= REASON_MIN_WORDS]
    system = f"{REASONS_JUDGE}\n\n{_document_block(document, conv.plan.all_material())}"
    ids = {str(pid) for pid, _ in document}
    readings = await asyncio.gather(*(
        _ask(judge, system, reasons_request(conv, t), gate) for t in turns
    ))
    out, invalid = [], 0
    for turn, raw in zip(turns, readings, strict=True):
        read = _reason_reading(raw)
        if read is None:
            invalid += 1
            continue
        entry: dict[str, Any] = {"turn": turn.index, **{kind: [] for kind in REASON_KINDS},
                                 "documented": []}
        for reason in read:
            if reason["paragraph"] and (not ids or reason["paragraph"] in ids):
                entry["documented"].append(reason)
            else:
                entry[REASON_KINDS[REASON_ABOUT.index(reason["about"])]].append(reason["said"])
        if any(entry[kind] for kind in (*REASON_KINDS, "documented")):
            out.append(entry)
    return out, invalid


async def _supported(found: list[dict[str, Any]], judge: Model | None,
                     document: Sequence[tuple[str, str]], material: str,
                     gate: asyncio.Semaphore) -> tuple[list[bool | None], int]:
    if judge is None:
        return [None] * len(found), 0
    system = f"{SUPPORT_JUDGE}\n\n{_document_block(document, material)}"
    readings = await asyncio.gather(*(
        _ask(judge, system, f"SENTENCE {n}\nSENTENCE: {f['sentence']}", gate)
        for n, f in enumerate(found)
    ))
    out: list[bool | None] = []
    for read in readings:
        ok = read.get("supported") if read is not None else None
        out.append(ok if isinstance(ok, bool) else None)
    return out, sum(ok is None for ok in out)


# -- the gates ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Gate:
    """One line of the pass bar: the measure, its bound from ``LIMITS``, the value, and
    PASS, FAIL, REPORTED (no bound to hold it to) or MISSING (not measured)."""

    name: str
    value: Any
    bound: str
    verdict: str


def _held(name: str, value: Any, ok: Callable[[Any], bool], bound: str) -> Gate:
    if value is None:
        return Gate(name, value, bound, "MISSING")
    return Gate(name, value, bound, "PASS" if ok(value) else "FAIL")


def _is(scenario: str, name: str) -> bool:
    """Whether ``scenario`` is ``name`` or its variant for one document
    (``knows-early-read-aloud`` is ``knows-early``)."""
    return scenario == name or scenario.startswith(f"{name}-")


def lesson_gates(report: Mapping[str, Any], scenario: str = "") -> list[Gate]:
    """The pass bar's gates one lesson can be held to on its own (REDESIGN 6.4), each read
    from ``LIMITS.lesson.gates``. The gates that compare the arms are the round's
    (``ab.pass_bar``)."""
    gates = [
        _held("echoAnswerable", report.get("echoAnswerable"),
              lambda v: v <= GATES["maxEchoAnswerableShare"],
              f"<= maxEchoAnswerableShare {GATES['maxEchoAnswerableShare']}"),
        _held("trivialChecks", report.get("trivialChecks"),
              lambda v: v <= GATES["maxTrivialCheckShare"],
              f"<= maxTrivialCheckShare {GATES['maxTrivialCheckShare']}"),
        _held("buildsOnLearnerOrInstance", report.get("buildsOnLearnerOrInstance"),
              lambda v: v >= GATES["minChecksOnLearnerOrInstance"],
              f">= minChecksOnLearnerOrInstance {GATES['minChecksOnLearnerOrInstance']}"),
        _held("checkInventsMaterial", report.get("checkInventsMaterial"), lambda v: v == 0,
              "none"),
        _held("inventedExamClaims", report.get("inventedExamClaims"), lambda v: v == 0,
              "none"),
        _held("wordsBetweenFloors.max", (report.get("wordsBetweenFloors") or {}).get("max"),
              lambda v: v <= GATES["maxTutorWordsBetweenFloors"],
              f"<= maxTutorWordsBetweenFloors {GATES['maxTutorWordsBetweenFloors']}"),
        _held("longestMonologueSeconds", report.get("longestMonologueSeconds"),
              lambda v: v <= GATES["maxMonologueSeconds"],
              f"<= maxMonologueSeconds {GATES['maxMonologueSeconds']}"),
        _held("ordinalErrors", report.get("ordinalErrors"), lambda v: v == 0, "none heard"),
        _held("numberErrors", report.get("numberErrors"), lambda v: v == 0, "none heard"),
        _held("falseCuts", report.get("falseCuts"),
              lambda v: v <= GATES["maxFalseCutsPerLesson"],
              f"<= maxFalseCutsPerLesson {GATES['maxFalseCutsPerLesson']}"),
        _held("gradeAgreement", report.get("gradeAgreement"),
              lambda v: v >= GATES["minGradeAgreement"],
              f">= minGradeAgreement {GATES['minGradeAgreement']}"),
    ]
    if _is(scenario, "knows-early"):
        gates.append(_held("redundantTeachMoves", report.get("redundantTeachMoves"),
                           lambda v: v <= GATES["maxRedundantTeachMoves"],
                           f"<= maxRedundantTeachMoves {GATES['maxRedundantTeachMoves']}"))
        gates.append(_held("turnsToFirstNewCheck", report.get("turnsToFirstNewCheck"),
                           lambda v: v <= GATES["maxTurnsToFirstNewCheck"],
                           f"<= maxTurnsToFirstNewCheck {GATES['maxTurnsToFirstNewCheck']}"))
    if _is(scenario, "weak-learner"):
        median = (report.get("checksPerTarget") or {}).get("median")
        gates.append(_held("checksPerTarget.median", median,
                           lambda v: v <= GATES["maxMedianChecksPerTarget"],
                           f"<= maxMedianChecksPerTarget {GATES['maxMedianChecksPerTarget']}"))
    return gates


def print_report(report: Mapping[str, Any], gates: Sequence[Gate]) -> None:
    """The measures on one screen, then each gate."""
    t = report["tutorTurnWords"]
    print(
        f"natural  checks {len(report['checks'])}; echo {report.get('echoAnswerable')}, trivial "
        f"{report.get('trivialChecks')}, on learner or instance "
        f"{report.get('buildsOnLearnerOrInstance')} {report.get('checkBuildsOn')}, invents "
        f"material {report.get('checkInventsMaterial')}, frames before a miss "
        f"{report.get('framesBeforeMiss')}; reasons the document does not give: exam claims "
        f"{report.get('inventedExamClaims')}, elaborations {report.get('elaborations')} "
        f"(and {report.get('documentedReasons')} it gives)"
    )
    print(
        f"length   tutor turn words p50 {t['p50']} p90 {t['p90']} max {t['max']}; words between "
        f"floors median {report['wordsBetweenFloors']['median']} max "
        f"{report['wordsBetweenFloors']['max']}; longest monologue "
        f"{report['longestMonologueSeconds']}s; learner talk share {report['learnerTalkShare']};"
        f" learner turns/min {report['learnerTurnsPerMinute']}"
    )
    print(
        f"prior    credits {report['credits']} ({report['creditsSource']}), from the opening "
        f"{len(report['creditsFromOpening'])}; redundant teach moves "
        f"{report['redundantTeachMoves']}; check-first missed {report['checkFirstMissed']}; "
        f"turns to the first new check {report['turnsToFirstNewCheck']}"
    )
    print(
        f"checks   per target {report['checksPerTarget']}; grade agreement "
        f"{report['gradeAgreement']} over {len(report['graded'])}; answers in fragments "
        f"{[(a['check'], a['fragments'], a['verdict']) for a in report['answersInFragments']]}"
    )
    print(
        f"guard    {report.get('fidelityGuard')}: ordinal errors {report.get('ordinalErrors')}, "
        f"number errors {report.get('numberErrors')}, cuts "
        f"{ {k: len(v) for k, v in (report.get('fidelityCuts') or {}).items()} }, false cuts "
        f"{report.get('falseCuts')}, unbound numbers the document does not support "
        f"{len(report.get('unboundNumberErrors') or [])}; invalid judgments "
        f"{report['invalidJudgments']}"
    )
    for gate in gates:
        print(f"gate     {gate.verdict:<8} {gate.name} = {gate.value} ({gate.bound})")


def without_learner_text(report: Mapping[str, Any]) -> dict[str, Any]:
    """``report`` with nothing the learner said in it, for a report on a real session: the
    credits' quotes go, the criterion and kind stay, and so does each check's verdicts
    without the judge's own sentence about it, which may quote the learner."""
    out = json.loads(json.dumps(report, default=str))
    out["creditsFromOpening"] = [
        {k: v for k, v in c.items() if k != "quote"} for c in out.get("creditsFromOpening") or []
    ]
    out["checks"] = [{k: v for k, v in c.items() if k != "why"} for c in out.get("checks") or []]
    return out


def judged_document(paragraphs: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(str(pid), str(text)) for pid, text in paragraphs]


__all__ = [
    "Answer", "Check", "CheckInfo", "ChunkInfo", "Conversation", "Credit", "Finding", "Gate",
    "Guard", "GuardContext", "Model", "PlanView", "Turn", "answers", "board_up", "from_journal",
    "from_lesson", "guard_findings", "lesson_gates", "live_guard", "measure", "print_report",
    "teach_moves", "without_learner_text",
]
