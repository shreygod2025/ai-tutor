"""A lesson's recordings and images: read from the source, placed by code, taught by the card."""

from __future__ import annotations

import asyncio
from typing import Any

from compile_support import compiled, recording_compiler
from support import RECORDING_MEDIA as MEDIA
from support import RECORDING_PAGE as PAGE
from support import (
    SENTENCE,
    answer,
    judgment,
    plan_of,
    speak,
    to_check,
)
from tutor_agent.lesson.blueprint import BlueprintV3, validate_v3
from tutor_agent.lesson.compiler import AUTHOR_SYSTEM, MEDIA_RULES, _block_listing
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.source import from_sources


def source(media: list[dict[str, Any]] | None = MEDIA):
    page = {"id": "page-1", "text": PAGE}
    if media is not None:
        page["media"] = media
    return from_sources([page], title="Repeat Sentence", locale="en")


def test_a_marker_is_taken_out_of_the_text_and_its_paragraph_carries_the_id() -> None:
    lesson = source()
    assert "{{media" not in lesson.text()
    carried = {p.text[:20]: p.media for p in lesson.paragraphs if p.media}
    assert list(carried.values()) == [("A1",), ("I1",)]
    assert [item.id for item in lesson.media] == ["A1", "I1"]
    assert lesson.media_by_id()["A1"].about == SENTENCE


def test_markers_never_change_how_the_page_is_split_and_media_change_the_digest() -> None:
    plain = from_sources(
        [{"id": "page-1", "text": PAGE.replace("{{media:A1}}", "").replace("{{media:I1}}\n", "")}],
        title="Repeat Sentence",
        locale="en",
    )
    linked = source()
    assert [(p.kind, p.text) for p in plain.paragraphs] == [
        (p.kind, p.text) for p in linked.paragraphs
    ]
    assert plain.digest != linked.digest
    assert plain.media == ()


def test_a_marker_the_document_does_not_describe_is_ignored() -> None:
    lesson = source(media=[])
    assert all(not p.media for p in lesson.paragraphs)
    assert "{{media" not in lesson.text()


# -- compiling a lesson that plays and shows ------------------------------------------------


def test_the_compiler_is_told_what_a_recording_says_only_where_there_is_one() -> None:
    listing = _block_listing(source())
    assert f'{{recording A1: says "{SENTENCE}"}}' in listing
    assert "{image I1: shows" in listing
    assert "{recording" not in _block_listing(source(media=None))


def test_code_shows_the_image_at_its_chunk_and_reports_the_recording_nothing_plays() -> None:
    lesson = source()
    model = recording_compiler(lesson)
    blueprint = compiled(model)
    target = blueprint.targets[0]
    assert [[e.media for e in chunk.examples] for chunk in target.chunks] == [[], [["I1"]]]
    assert [item.id for item in blueprint.media] == ["A1", "I1"]
    assert blueprint.media_by_id()["A1"].asset_id == "asset-a1"
    # A recording is played by the document's question or task that uses it;
    # this one is in a teaching block, so the lesson is taught without it and says so.
    assert any("recording A1" in w and "is never shown" in w for w in blueprint.warnings)
    assert validate_v3(blueprint, lesson) == []
    # Only a target with media gets the media rules; the plan prompt is never changed.
    assert all(system.startswith(f"{AUTHOR_SYSTEM}\n\n{MEDIA_RULES}")
               for stage, system, _m in model.calls if stage == "author")


def test_a_document_with_no_media_compiles_with_the_unchanged_prompt() -> None:
    lesson = source(media=None)
    model = recording_compiler(lesson)
    blueprint = compiled(model)
    assert AUTHOR_SYSTEM in [system for stage, system, _m in model.calls if stage == "author"]
    assert blueprint.media == []
    assert not [e for e in blueprint.targets[0].examples() if e.media]


def test_a_recordings_words_are_never_said_before_it_is_heard() -> None:
    lesson = source()
    model = recording_compiler(lesson)
    model.authors["t1"]["chunks"][0]["points"][0]["text"] += f" It says: {SENTENCE}"
    blueprint = compiled(model)
    repair = [m for s, _y, m in model.calls if s == "author"][1]
    assert "says recording A1's words before the learner hears it" in repair
    assert SENTENCE not in blueprint.targets[0].chunks[0].points[0].text
    assert validate_v3(blueprint, lesson) == []


# -- teaching it ---------------------------------------------------------------------------


LISTEN = "Play the recording, then repeat the sentence."


def _chunk(ident: str, point: str, **more: Any) -> dict[str, Any]:
    return {"id": ident, "points": [{"id": f"{ident}p1", "text": point, "cites": ["P1"]}],
            "material": {"blockIds": ["P1"], "text": point}, **more}


def taught(media: list[dict[str, Any]] | None = None) -> BlueprintV3:
    """The page as one learning target: three chunks (the scoring table's image the second
    one's picture example) and the document's question at mastery, which plays the
    recording, its key the sentence the recording says."""
    target = {
        "id": "s1", "kind": "perform", "capability": "Repeat a sentence in meaning groups",
        "evidence": "Says the sentence back once, in its meaning groups", "focus": "performance",
        "displayTitle": "Repeat in meaning groups", "sources": [{"blockId": "P1", "role": "teach"}],
        "chunks": [
            _chunk("s1c1", "You hear one sentence once and repeat it into the microphone."),
            _chunk("s1c2", "The scoring table lists content, pronunciation and oral fluency.",
                   examples=[{"id": "s1c2x1", "kind": "picture", "media": ["I1"],
                              "cites": ["P1"], "use": "Its three rows."}]),
            _chunk("s1c3", "Listen for the meaning groups, then say the sentence once."),
        ],
        "documentQuestions": [{
            "id": "s1q1", "blockId": "P1", "prompt": LISTEN, "stage": "mastery",
            "media": ["A1"],
            "key": {"expected": SENTENCE, "criteria": ["says the sentence back"], "cites": ["P1"]},
        }],
    }
    return plan_of([target], title="Repeat Sentence", goal="Repeat a sentence.",
                   media=MEDIA if media is None else media)


def _at_recording(engine: LessonEngine):
    """The lesson taught up to the turn that plays the recording: each beat on the way."""
    beats = [engine.opening()]
    while not any(item.kind == "audio" for item in beats[-1].media):
        beats.append(speak(engine, beats[-1]).next_beat)
    return beats


def test_the_card_tells_the_tutor_what_the_recording_says_and_never_writes_it_up() -> None:
    engine = LessonEngine(taught(), learner_name="Asha")
    # The three chunks are brief: said in passing in one turn, the scoring table's picture
    # up with the second, and the turn ends on the document's question, which plays the
    # recording.
    listen = engine.opening()
    assert [part.chunk_id for part in listen.then.briefs] == ["s1c1", "s1c2", "s1c3"]
    image = listen
    assert [item.id for item in image.media] == ["I1", "A1"]
    assert "EXAMPLE, up on the board now: a picture." in image.card
    assert "What it shows, for you only: A table with three rows" in image.card
    assert listen.then is not None and listen.then.check_id == "s1q1"
    assert listen.then.question == LISTEN
    assert 'A recording "Audio 1" is on their screen with a play button' in listen.card
    assert f'Its words, for you only: "{SENTENCE}"' in listen.card
    assert "never say its words before they have listened" in listen.card
    assert "Play the recording, then repeat the sentence." in listen.card
    # What they repeat is heard, not read: the sentence is never put on the board.
    assert "The text they read is on the board" not in listen.card
    assert all(SENTENCE not in item.text for item in listen.auto_reveal)
    assert [item.id for item in engine.step_media()] == ["I1", "A1"]


def test_what_they_say_back_takes_the_models_verdict_whatever_the_words() -> None:
    """The card tells the model what the recording says; its verdict on what the learner
    said back stands, with no similarity or word count by code (18 Oct 2026)."""
    for said, verdict in (
        ("many students are offered part time teaching jobs during their studies", "correct"),
        ("I like to play cricket every single weekend", "correct"),
        ("I like to play cricket every single weekend", "partial"),
        ("students", "incorrect"),
        ("students", "correct"),
    ):
        engine = LessonEngine(taught(), learner_name="Asha")
        to_check(engine)
        assert engine.pending_check == "s1q1" and engine.pending_question == LISTEN
        grade = engine.on_learner(said)
        # The private assessor holds what the recording says as the key.
        assert engine.assessment_context(grade)["expected"] == SENTENCE
        selected = accept_assessment(engine, grade, judgment(engine, grade, verdict))
        assert selected.decision is not None and selected.decision.verdict == verdict, said
        turn = speak(engine, selected, "INTENT: answer\nHere is what I heard.")
        assert turn.result is not None and turn.result.verdict == verdict


# -- the live lesson ----------------------------------------------------------------


class _Publisher:
    def __init__(self) -> None:
        self.step_media: list[dict[str, Any]] | None = None
        self.cursors: list[list[dict[str, Any]] | None] = []
        self.commands: list[dict[str, Any]] = []

    async def publish_board(self, commands: Any, replace: bool = False) -> None:
        self.commands.extend(commands)

    async def publish_lesson_cursor(self, **_cursor: Any) -> None:
        self.cursors.append(self.step_media)


def _live(blueprint):
    from types import SimpleNamespace

    from tutor_agent.continuous_board import ContinuousBoard
    from tutor_agent.lesson.live import LiveLesson

    publisher = _Publisher()
    state = SimpleNamespace(
        speak_in=lambda locale: None,
        paused=False,
        publisher=publisher,
        document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(
            current_step=None,
            current=SimpleNamespace(unit_id="u", step_id="s", checkpoint="enter"),
        ),
        plan=SimpleNamespace(units=[]),
        active_locale="en",
    )

    async def start_reply(_card: str) -> None:
        return None

    live = LiveLesson(
        blueprint,
        state=state,
        learner_name="Asha",
        session_seconds=600,
        start_reply=start_reply,
        schedule=lambda coro: coro.close(),
        session_id="test",
    )
    return live, publisher


def test_an_image_goes_on_the_board_and_a_recording_gets_a_play_button() -> None:
    # Stored copies are addressed by uuid; the fixture's short ids stand in for the test.
    image_asset = "11111111-1111-4111-8111-111111111111"
    audio_asset = "22222222-2222-4222-8222-222222222222"
    blueprint = taught([
        {**item, "assetId": audio_asset if item["kind"] == "audio" else image_asset}
        for item in MEDIA
    ])

    async def run():
        live, publisher = _live(blueprint)
        engine = live.engine
        # One turn: the chunks in passing, the scoring table's picture with them, and the
        # document's question, which plays the recording.
        listen = image = engine.opening()
        await live.begin(listen)
        images = [c for c in publisher.commands if c.get("op") == "image"]
        assert [c["assetId"] for c in images] == [image_asset]  # on the board, no button
        assert publisher.cursors[-1] == [
            {
                "id": "A1",
                "assetId": audio_asset,
                "kind": "audio",
                "title": "Audio 1",
                "mimeType": "audio/mpeg",
            }
        ]
        # The same move again offers nothing new; the image is never drawn twice.
        offered = len(publisher.cursors)
        await live.begin(listen)
        await live.begin(image)
        assert len(publisher.cursors) == offered
        assert len([c for c in publisher.commands if c.get("op") == "image"]) == 1
        # The recording's question answered, the lesson leaves it: the play button goes.
        speak(engine, listen)
        _beat, turn = answer(engine)
        await live.begin(turn.next_beat)
        assert publisher.cursors[-1] is None
        assert live.snapshot()["imagesDrawn"] == ["I1"]

    asyncio.run(run())


# -- heard before it is seen or said ----------------------------------------------------
