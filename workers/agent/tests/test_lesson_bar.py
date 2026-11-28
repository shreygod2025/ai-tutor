"""The bar a prepared lesson is held to, and what preparing it takes.

A lesson whose file cannot be read from storage is refused; a compiled plan still under
the bar is refused with the reason; a recording nobody could transcribe is never guessed
at; recordings are understood side by side; and a worker takes only so many prepare jobs
at once.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from compile_support import compiled, recording_compiler, request_compiler
from tutor_agent import main
from tutor_agent.lesson import compiler as compiler_module
from tutor_agent.lesson.blueprint import validate_v3
from tutor_agent.lesson.compiler import CompileError
from tutor_agent.lesson.prepare import prepare_lesson, understand_media
from tutor_agent.lesson.source import from_sources
from tutor_agent.limits import LESSON

PREPARE = LESSON["prepare"]

PAGE = """PTE Read Aloud
The core idea: Read Aloud is not a race. A strong response combines accurate words
and a smooth flow.
Fluency: Keep the Sentence Moving
Fluency does not mean speaking fast. It means maintaining continuity at a natural pace.
"""


def source(page: str = PAGE):
    return from_sources([{"id": "page-1", "text": page}], title="Read Aloud", locale="en")


def test_a_lesson_whose_file_cannot_be_read_from_storage_is_refused():
    async def missing(asset_id: str):
        raise OSError("HTTP Error 404: Not Found")

    class Never:
        async def transcribe(self, data, mime_type):
            raise AssertionError("not reached")

        async def describe(self, data, mime_type):
            raise AssertionError("not reached")

    page = {
        "id": "page-1",
        "text": PAGE + "Example: the scoring chart {{media:M1}}\n",
        "media": [{"id": "M1", "kind": "image", "assetId": "gone", "about": ""}],
    }
    with pytest.raises(CompileError, match="image M1 could not be read from storage"):
        asyncio.run(
            prepare_lesson(
                [page],
                title="Read Aloud",
                locale="en",
                load_asset=missing,
                understanding=Never(),
                model=None,
            )
        )


def test_a_lesson_still_under_the_bar_is_refused_with_the_reason(monkeypatch):
    model = request_compiler()
    monkeypatch.setattr(
        compiler_module, "validate_v3", lambda b, s: ["target t1: needs a capability"]
    )
    with pytest.raises(CompileError, match="failed 1 check.*needs a capability"):
        asyncio.run(
            prepare_lesson(
                [{"id": "page-1", "text": "Polite Requests\nUse could to turn a command "
                  "into a polite request."}],
                title="Polite Requests",
                locale="en",
                load_asset=None,
                understanding=None,
                model=model,
            )
        )


def test_recordings_and_images_are_understood_side_by_side():
    in_flight = {"now": 0, "most": 0}

    class Slow:
        async def transcribe(self, data: bytes, mime_type: str) -> str:
            return await self._work("words")

        async def describe(self, data: bytes, mime_type: str) -> str:
            return await self._work("a chart")

        async def _work(self, answer: str) -> str:
            in_flight["now"] += 1
            in_flight["most"] = max(in_flight["most"], in_flight["now"])
            await asyncio.sleep(0.01)
            in_flight["now"] -= 1
            return answer

    async def load_asset(asset_id: str) -> tuple[str, bytes]:
        return ("audio/mpeg", b"x") if asset_id.startswith("a") else ("image/png", b"y")

    media = [
        {"id": "A1", "kind": "audio", "assetId": "a1", "about": ""},
        {"id": "A2", "kind": "audio", "assetId": "a2", "about": ""},
        {"id": "I1", "kind": "image", "assetId": "i1", "about": ""},
    ]
    enriched, warnings = asyncio.run(
        understand_media(
            [{"id": "p", "text": "x", "media": media}], load_asset=load_asset, understanding=Slow()
        )
    )
    assert warnings == []
    assert in_flight["most"] >= 2
    assert [m["about"] for m in enriched[0]["media"]] == ["words", "words", "a chart"]


def test_a_worker_takes_only_so_many_prepare_jobs_at_once():
    admission = main.PrepareAdmission(cap=2, ttl=100.0)
    prepare = json.dumps(
        {"kind": PREPARE["jobKind"], "tenantId": "t", "lessonId": "l", "version": "v"}
    )
    assert admission.admit("lesson-1", "", now=0.0)  # a lesson is always taught
    assert admission.admit("p1", prepare, now=0.0)
    assert admission.admit("p2", prepare, now=1.0)
    assert not admission.admit("p3", prepare, now=2.0)  # the cap holds
    admission.finished("p1")
    assert admission.admit("p3", prepare, now=3.0)  # a finished job frees its slot
    assert not admission.admit("p4", prepare, now=4.0)
    assert admission.admit("p4", prepare, now=200.0)  # a forgotten job expires with its lease
    assert main.prepare_admission().cap == int(PREPARE["maxConcurrentJobs"])


def test_a_recording_nobody_could_transcribe_is_never_guessed_at():
    """A recording is played by the document's question or task that uses it;
    one in a teaching block is taught without, and the plan says so. Its words, unknown,
    are never guessed."""
    page = "Repeat Sentence\nListen and repeat {{media:A1}}\nSay the sentence back once."
    media = [{"id": "A1", "kind": "audio", "assetId": "a", "about": ""}]
    src = from_sources(
        [{"id": "p", "text": page, "media": media}], title="Repeat Sentence", locale="en"
    )
    model = recording_compiler(src)
    plan = model.replies["plan"]
    plan["sections"] = [
        {"from": "P1", "to": "P1", "treatment": "skip", "reason": "The title.", "targetIds": []},
        {"from": "P2", "to": src.paragraphs[-1].id, "treatment": "through_practice",
         "reason": "The task.", "targetIds": ["t1"]},
    ]
    plan["targets"][0]["sources"] = [f"P2-{src.paragraphs[-1].id}"]
    model.authors["t1"] = {"chunks": [{"points": [{"text": "Play it, then say it back.",
                                                   "cites": ["P2"]}]}]}
    lesson = compiled(model)
    assert lesson.media_by_id()["A1"].about == ""
    assert any("recording A1 is never shown" in w for w in lesson.warnings)
    assert validate_v3(lesson, src) == []


def test_the_pages_own_headings_and_table_rows_become_paragraphs_of_their_own():
    page = (
        "## How is Read Aloud scored?\n"
        "Three areas are scored, as the table shows.\n"
        "Scoring area | What is assessed | What lowers the score\n"
        "Content | The words you read. Correct words receive credit. | Omissions and insertions.\n"
        "Both use a 0-5 scale.\n"
    )
    src = source(page)
    kinds = [(p.kind, p.text) for p in src.paragraphs]
    assert kinds[0] == ("heading", "How is Read Aloud scored?")
    assert kinds[1][0] == "text"
    assert kinds[2] == ("item", "Scoring area | What is assessed | What lowers the score")
    assert kinds[3][0] == "item" and kinds[3][1].startswith("Content | ")
    assert kinds[4] == ("text", "Both use a 0-5 scale.")
    assert "##" not in src.text()
