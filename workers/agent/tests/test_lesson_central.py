"""A lesson is prepared once and every learner is taught from the stored result."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from compile_support import (
    ScriptedCompiler,
    author,
    case,
    chunk,
    intent,
    note,
    plan_entry,
    plan_reply,
    point,
    recording_compiler,
)
from support import AUDIO, SENTENCE, Understands, sources
from tutor_agent.lesson import central, prepare
from tutor_agent.lesson.blueprint import SCHEMA_VERSION
from tutor_agent.lesson.central import LessonRef, central_lesson, prepare_job
from tutor_agent.lesson.compiler import CompileError
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.source import from_sources, with_document
from tutor_agent.limits import LESSON, LIMITS

REF = LessonRef("tcy", "pte-repeat-sentence", "a" * 64)


class Store:
    """The web app's lesson routes, in memory: one lesson and its lease."""

    def __init__(self, *, holder: str | None = None, hold_for: int = 0) -> None:
        self.lesson: dict[str, Any] = {
            "lessonId": REF.lesson_id,
            "version": REF.version,
            "title": "Repeat Sentence",
            "locale": "en",
            "sources": sources(),
            "blueprint": None,
        }
        self.status = "preparing"
        self.error = ""
        self.holder = holder
        self.hold_for = hold_for
        self.claims: list[str] = []
        self.assets: list[str] = []

    async def claim(self, ref: LessonRef, owner: str) -> dict[str, Any]:
        self.claims.append(owner)
        if self.status == "ready":
            return {"state": "ready", "lesson": self.lesson}
        if self.status == "failed":
            return {"state": "failed", "error": self.error}
        if self.holder not in (None, owner):
            if self.hold_for:
                self.hold_for -= 1
                return {"state": "held"}
            self.holder = None
        self.holder = owner
        return {"state": "claimed", "lesson": self.lesson}

    async def complete(self, ref: LessonRef, owner: str, **result: Any) -> bool:
        if self.holder != owner or self.status != "preparing":
            return False
        self.status = result["status"]
        self.error = result.get("error", "")
        if result.get("blueprint") is not None:
            self.lesson = {**self.lesson, "blueprint": result["blueprint"],
                           "sources": result["sources"]}
        self.holder = None
        return True

    async def asset(self, ref: LessonRef, asset_id: str) -> tuple[str, bytes]:
        self.assets.append(asset_id)
        return ("audio/mpeg", b"mp3") if asset_id == AUDIO else ("image/png", b"png")


def _model():
    return recording_compiler(from_sources(sources(), title="Repeat Sentence", locale="en"))


def _open(store: Store, owner: str, understanding: Understands | None = None):
    return central_lesson(
        REF, store=store, owner=owner, understanding=understanding or Understands(),
        model_factory=_model,
    )


def test_the_first_to_open_a_lesson_prepares_it_and_the_next_is_taught_from_the_result() -> None:
    async def run() -> None:
        store = Store()
        first_hears = Understands()
        first = await _open(store, "session-1", first_hears)
        assert first.prepared_here and store.status == "ready"
        assert first.blueprint.media_by_id()["A1"].about == SENTENCE
        assert len(store.assets) == 2
        # What was learned about each file is stored with the lesson.
        assert store.lesson["sources"][0]["media"][0]["about"] == SENTENCE
        assert json.dumps(store.lesson["blueprint"])  # plain JSON, as the route stores it

        second_hears = Understands()
        second = await _open(store, "session-2", second_hears)
        assert not second.prepared_here
        assert second.blueprint == first.blueprint
        assert second_hears.calls == [] and len(store.assets) == 2

    asyncio.run(run())


def test_a_worker_waits_while_another_prepares_the_lesson(monkeypatch) -> None:
    monkeypatch.setattr(central, "_poll_seconds", lambda: 0.0)

    async def run() -> None:
        store = Store(holder="session-1", hold_for=2)
        lesson = await _open(store, "session-2")
        # Held twice, then the lease was free and this worker prepared it.
        assert store.claims == ["session-2", "session-2", "session-2"]
        assert lesson.prepared_here

    asyncio.run(run())


class _PollAtOnce:
    """``asyncio`` as ``central`` uses it, where a status poll's sleep of ``poll`` seconds
    returns at once; every other sleep (the lease's renewal) is real."""

    def __init__(self, poll: float) -> None:
        self.poll = poll

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(0 if seconds == self.poll else seconds)


def test_a_worker_waits_as_long_as_a_preparation_can_take(monkeypatch) -> None:
    # A compile on the most capable model runs past two leases: the session that finds it
    # held keeps waiting, rather than telling its learner the lesson could not be prepared.
    lease = float(LESSON["prepare"]["leaseSeconds"])
    poll = lease / 2
    monkeypatch.setattr(central, "_poll_seconds", lambda: poll)
    monkeypatch.setattr(central, "asyncio", _PollAtOnce(poll))
    held = int(2 * lease / poll) + 2

    async def run() -> None:
        store = Store(holder="prepare-job", hold_for=held)
        lesson = await _open(store, "session-2")
        # Held past two leases, then the lease was free and this worker prepared it.
        assert len(store.claims) == held + 1
        assert lesson.prepared_here

    asyncio.run(run())


def test_a_worker_stops_waiting_once_no_preparation_could_still_be_running(monkeypatch) -> None:
    poll = float(LESSON["prepare"]["leaseSeconds"]) / 2
    monkeypatch.setattr(central, "_poll_seconds", lambda: poll)
    monkeypatch.setattr(central, "asyncio", _PollAtOnce(poll))
    longest = float(LIMITS["livekit"]["prepareRoomEmptyTimeoutSeconds"])

    async def run() -> None:
        store = Store(holder="prepare-job", hold_for=10**6)
        with pytest.raises(CompileError, match="still being prepared"):
            await _open(store, "session-2")
        waited = (len(store.claims) - 1) * poll
        assert longest <= waited < longest + poll

    asyncio.run(run())


def test_a_lesson_that_failed_to_prepare_is_never_taught_around() -> None:
    async def run() -> None:
        store = Store()
        store.status, store.error = "failed", "the document has no readable text to teach"
        with pytest.raises(CompileError, match="no readable text"):
            await _open(store, "session-1")

        broken = Store()
        broken.lesson["sources"] = [{"id": "page-1", "title": "Page 1", "text": "   "}]
        with pytest.raises(CompileError):
            await _open(broken, "session-1")
        assert broken.status == "failed" and broken.error

    asyncio.run(run())


#: A plan as the release before the teaching redesign stored it (Blueprint v2): explain
#: points and pre-written items, under schemaVersion 2.
V2_PLAN: dict[str, Any] = {
    "schemaVersion": 2, "compilerVersion": "2026-11-03.5",
    "pedagogyVersion": "tcy.tutor.pedagogy.v2", "sourceDigest": "earlier",
    "title": "Repeat Sentence", "goal": "Repeat a sentence", "locale": "en",
    "sections": [{"blockIds": ["P1", "P2"], "heading": "Repeat Sentence",
                  "treatment": "in_depth", "reason": "The task.", "targetIds": ["t1"]}],
    "targets": [{
        "id": "t1", "kind": "perform", "capability": "Repeat a sentence heard once",
        "evidence": "Repeats it", "sources": [{"blockId": "P2", "role": "teach"}],
        "explain": [{"id": "t1e1", "point": "Hear it once, repeat it.", "cites": ["P2"]}],
        "items": [{"id": "t1i1", "stage": "mastery", "origin": "source", "kind": "perform",
                   "prompt": "Repeat the sentence.",
                   "key": {"expected": SENTENCE, "cites": ["P2"]}}],
    }],
}


class ReplanningStore(Store):
    """The web's claim as ``claimLesson`` answers it: a version whose stored plan has
    another shape is planned again first (``replanLesson``), so the claimant takes the
    lease and prepares it instead of being handed the old plan."""

    async def claim(self, ref: LessonRef, owner: str) -> dict[str, Any]:
        stored = self.lesson.get("blueprint") or {}
        if self.status == "ready" and stored.get("schemaVersion") != SCHEMA_VERSION:
            self.status = "preparing"
        return await super().claim(ref, owner)


def test_a_plan_of_an_earlier_shape_handed_out_as_ready_is_refused_and_never_taught() -> None:
    """A web of the earlier release, mid-deploy, may hand a v2 plan out as ready: it is
    refused before any model reads it, with one plain reason, and nothing is compiled."""
    compiles: list[str] = []

    def model() -> Any:
        compiles.append("compile")
        return _model()

    async def run() -> None:
        store = Store()
        store.status, store.lesson["blueprint"] = "ready", V2_PLAN
        with pytest.raises(CompileError) as raised:
            await central_lesson(REF, store=store, owner="session-1",
                                 understanding=Understands(), model_factory=model)
        assert str(raised.value) == central.OUTDATED_PLAN
        assert "validation" not in str(raised.value)
        assert compiles == [] and store.status == "ready"

    asyncio.run(run())


def test_a_version_whose_plan_has_an_earlier_shape_is_planned_again_through_the_claim() -> None:
    """The deploy's case: the stored plan is v2. The claim plans the version again and
    hands this worker the lease; it prepares a v3 plan, which is stored and taught."""

    async def run() -> None:
        store = ReplanningStore()
        store.status, store.lesson["blueprint"] = "ready", V2_PLAN
        lesson = await _open(store, "session-1")
        assert lesson.prepared_here and lesson.blueprint.schema_version == SCHEMA_VERSION
        assert store.status == "ready"
        assert store.lesson["blueprint"]["schemaVersion"] == SCHEMA_VERSION
        # The next learner is taught the v3 plan from the store, compiling nothing.
        again = await _open(store, "session-2")
        assert not again.prepared_here and again.blueprint == lesson.blueprint

    asyncio.run(run())


def test_a_dispatch_says_whether_it_is_a_prepare_job() -> None:
    job = {"kind": LESSON["prepare"]["jobKind"], "tenantId": "tcy", "lessonId": "l1",
           "version": "b" * 64}
    assert prepare_job(json.dumps(job)) == LessonRef("tcy", "l1", "b" * 64)
    assert prepare_job(json.dumps({"contractVersion": "x", "sessionId": "s"})) is None
    assert prepare_job("") is None and prepare_job("not json") is None


# -- the session reads the lesson as the compile read it --------------------------------

CHUNKING = (
    "Possible chunking: Many students are offered part-time teaching jobs / during their "
    "studies."
)
SCORING = "The scoring table lists content, pronunciation and oral fluency."
#: The recording page as the web reader read it (the claim's ``ir``). Its first two lines
#: are two blocks where the page's text reads one paragraph, and so are the chunking and
#: the scoring line: from P3 on, one ``P<n>`` names other words in the two readings.
DOCUMENT: dict[str, Any] = {
    "irVersion": "tutor.document-ir.v1",
    "blocks": [
        {"id": "b1-1", "page": 1, "order": 0, "type": "heading", "level": 1,
         "text": "Repeat Sentence"},
        {"id": "b1-2", "page": 1, "order": 1, "type": "paragraph",
         "text": "You hear one sentence once and repeat it into the microphone."},
        {"id": "b1-3", "page": 1, "order": 2, "type": "paragraph",
         "text": "Hold the sentence in meaning groups and start promptly."},
        {"id": "b1-4", "page": 1, "order": 3, "type": "heading", "level": 2,
         "text": "Worked example"},
        {"id": "b1-5", "page": 1, "order": 4, "type": "paragraph", "text": SENTENCE,
         "media": ["A1"]},
        {"id": "b1-6", "page": 1, "order": 5, "type": "paragraph", "text": CHUNKING},
        {"id": "b1-7", "page": 1, "order": 6, "type": "figure", "text": "", "media": ["I1"]},
        {"id": "b1-8", "page": 1, "order": 7, "type": "paragraph", "text": SCORING},
    ],
    "media": [{"id": "A1", "kind": "audio", "page": 1, "label": "Audio 1"},
              {"id": "I1", "kind": "picture", "page": 1, "label": "Scoring table"}],
}


def _blocks_model() -> ScriptedCompiler:
    """A compile of the recording page as the reader read it: the plan cites that
    reading's ids (the meaning groups are P3, the scoring line P7)."""
    lesson = from_sources(
        with_document(sources(), DOCUMENT), title="Repeat Sentence", locale="en"
    )
    plan = plan_reply(
        [("P1", "P1", "skip", []), ("P2", "P7", "in_depth", ["t1"])],
        [plan_entry("t1", ["P2-P7"], kind="perform", focus="performance",
                    capability="Repeat a sentence heard once")],
        title="Repeat Sentence", goal="Repeat a sentence in meaning groups.",
    )
    reply = author(
        [chunk("c1", [point("Hold the sentence in meaning groups and start promptly.",
                            ["P3"], note("Meaning groups"))],
               alt="Chunk it, then start at once."),
         chunk("c2", [point(SCORING, ["P7"], note("Content, pronunciation, fluency"))])],
        target_check=intent(
            "They repeat the sentence in the case in its meaning groups.", "perform",
            [("Says the sentence's words in their order", ["P3"])],
            case=case("made", "The students handed in their projects before the end of the "
                      "week.", ["P3"]),
        ),
    )
    return ScriptedCompiler(lesson, plan=plan, authors={"t1": reply})


def _compiled(monkeypatch) -> list[Any]:
    """Every source the compiler is handed, as the compile saw it."""
    seen: list[Any] = []
    compile_lesson = prepare.compile_lesson

    async def spy(source: Any, **kwargs: Any) -> Any:
        seen.append(source)
        return await compile_lesson(source, **kwargs)

    monkeypatch.setattr(prepare, "compile_lesson", spy)
    return seen


def _open_with(store: Store, owner: str, model_factory: Any):
    return central_lesson(
        REF, store=store, owner=owner, understanding=Understands(), model_factory=model_factory
    )


def _same(session: Any, compiled: Any) -> None:
    assert [(p.id, p.text) for p in session.paragraphs] == [
        (p.id, p.text) for p in compiled.paragraphs
    ]
    assert session.paragraphs == compiled.paragraphs and session.media == compiled.media
    assert session.digest == compiled.digest


def test_the_session_reads_a_lesson_from_its_document_as_the_compile_did(monkeypatch) -> None:
    """Prepared here (``claimed``) and taught from the stored result (``ready``), the
    session's paragraphs are the ones the plan was compiled over: each id the plan cites
    holds the same words, and the source's digest is the plan's."""
    seen = _compiled(monkeypatch)

    async def run() -> None:
        store = Store()
        store.lesson["ir"] = DOCUMENT
        first = await _open_with(store, "session-1", _blocks_model)
        (compiled,) = seen
        # The two readings of this page differ: its text alone numbers it otherwise.
        text = from_sources(first.sources, title=first.title, locale="en")
        assert [p.text for p in text.paragraphs] != [p.text for p in compiled.paragraphs]
        assert compiled.by_id()["P3"].text.startswith("Hold the sentence")
        assert compiled.by_id()["P7"].text == SCORING

        assert first.prepared_here and first.document == DOCUMENT
        prepared = first.source(locale="en")
        _same(prepared, compiled)
        assert prepared.digest == first.blueprint.source_digest

        second = await _open_with(store, "session-2", _blocks_model)
        assert not second.prepared_here and second.document == DOCUMENT
        ready = second.source(locale="en")
        _same(ready, compiled)
        assert ready.digest == second.blueprint.source_digest
        assert len(seen) == 1  # the second learner is taught from the stored compile

    asyncio.run(run())


def test_a_lesson_with_no_document_is_read_from_its_text(monkeypatch) -> None:
    """A lesson read before documents were kept (``ir`` null) is compiled and taught from
    its pages' text."""
    seen = _compiled(monkeypatch)

    async def run() -> None:
        store = Store()
        store.lesson["ir"] = None
        first = await _open(store, "session-1")
        second = await _open(store, "session-2")
        (compiled,) = seen
        for lesson in (first, second):
            assert lesson.document is None
            session = lesson.source(locale="en")
            _same(session, compiled)
            _same(session, from_sources(lesson.sources, title=lesson.title, locale="en"))
            assert session.digest == lesson.blueprint.source_digest

    asyncio.run(run())


def test_a_plan_compiled_from_the_pages_text_is_taught_from_that_text(monkeypatch) -> None:
    """A plan compiled over the pages' text cites the text's ids, whatever document the
    lesson keeps beside them: the plan's digest names that reading, and the session reads
    it."""
    seen = _compiled(monkeypatch)

    async def run() -> None:
        store = Store()
        store.lesson["ir"] = None
        await _open(store, "session-1")
        (compiled,) = seen
        store.lesson = {**store.lesson, "ir": DOCUMENT}
        later = await _open(store, "session-2")
        assert later.document == DOCUMENT
        _same(later.source(locale="en"), compiled)

    asyncio.run(run())


def test_the_documents_words_for_what_is_on_the_floor_are_the_cited_blocks(
    monkeypatch,
) -> None:
    """``_cited_blocks`` (what show-source draws, the document's own words for the turn)
    gives each cited block's own text for a plan compiled from blocks."""
    seen = _compiled(monkeypatch)

    async def run() -> None:
        store = Store()
        store.lesson["ir"] = DOCUMENT
        await _open_with(store, "session-1", _blocks_model)
        lesson = await _open_with(store, "session-2", _blocks_model)
        (compiled,) = seen
        words = compiled.by_id()
        engine = LessonEngine(lesson.blueprint, source=lesson.source(locale="en"))
        cited = engine._cited_blocks()
        assert cited and all(text == words[block].text for block, text in cited)
        assert ("P7", SCORING) in engine.document_blocks()
        # The page's text read alone gives those ids other words, or none.
        text = from_sources(lesson.sources, title=lesson.title, locale="en")
        stale = LessonEngine(lesson.blueprint, source=text)
        assert stale._cited_blocks() != engine._cited_blocks()

    asyncio.run(run())
