"""The lab prepares a lesson as production does (``prepare_lesson``): every picture is loaded
from the file the ingest stored it in and described before the plan is compiled, a file
that cannot be read refuses the compile, and one that cannot be described is taught as
unknown with a warning. Offline: the understanding and the compile are fakes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from tutor_agent.lesson import prepare as prepare_module
from tutor_agent.lesson.compiler import CompileError
from tutor_agent.limits import SESSION

from eval.tutor_lab import ingest, pipeline
from eval.tutor_lab.common import compiled_sources, lesson_source
from eval.tutor_lab.runtime import REPO_ROOT

WORKER_TESTS = REPO_ROOT / "workers" / "agent" / "tests"
#: The Describe Image chapter as the web extractor reads it: three charts, M1 to M3.
DOCUMENT = WORKER_TESTS / "fixtures" / "documents" / "PTE_Describe_Image_Lesson_2026.json"
PICTURES_PDF = Path(__file__).resolve().parents[1] / "fixtures" / "pictures.pdf"
PNG, JPEG = b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"
#: The model that describes a picture: the one that teaches.
LLM = SESSION["providers"]["llm"]


def plan():  # noqa: ANN201 - the Describe Image fixture's BlueprintV3
    if str(WORKER_TESTS) not in sys.path:
        sys.path.insert(0, str(WORKER_TESTS))
    from test_blueprint_v3 import fixture

    return fixture("describe-image")[0].model_copy(deep=True)


def lesson_of(folder: Path, *, unstored: tuple[str, ...] = ()) -> ingest.Ingested:
    """The Describe Image lesson as the ingest gives it, each picture's file in ``folder``
    (bytes naming the picture) except ``unstored``'s."""
    stored = json.loads(DOCUMENT.read_text(encoding="utf-8"))
    assets: dict[str, dict[str, Any]] = {}
    for page in stored["pages"]:
        for item in page.get("media") or []:
            data = f"picture {item['id']}".encode()
            file = folder / f"{item['assetId']}.png"
            if item["id"] not in unstored:
                file.write_bytes(data)
            assets[item["assetId"]] = {
                "mediaId": item["id"], "file": str(file), "mimeType": "image/png",
                "sha256": hashlib.sha256(data).hexdigest(),
            }
    launch = {"topicTitle": "Describe Image", "locale": "en",
              "sessionDuration": {"value": 1200}}
    return ingest.Ingested("upload", launch, None, {}, stored["pages"], stored["ir"], assets)


class Understanding:
    """Says what a picture is from its bytes and counts its tokens as ``MediaUnderstanding``
    does; the pictures named in ``fail`` raise, with a message that must never be kept."""

    def __init__(self, *fail: str) -> None:
        self.fail = set(fail)
        self.described: list[bytes] = []
        self.usage = {"transcribedSeconds": 0.0, "describePromptTokens": 0,
                      "describeCompletionTokens": 0}

    async def describe(self, data: bytes, mime_type: str) -> str:
        self.described.append(data)
        if data.decode().removeprefix("picture ") in self.fail:
            raise RuntimeError("provider refused the request for key sk-private")
        self.usage["describePromptTokens"] += 1000
        self.usage["describeCompletionTokens"] += 100
        return f"A bar chart: the {data.decode()} as the tutor knows it."

    async def transcribe(self, data: bytes, mime_type: str) -> str:
        raise AssertionError("the lesson has no recording")

    def describe_row(self) -> dict[str, Any]:
        return {"provider": LLM["provider"], "model": LLM["model"],
                "inputTokens": self.usage["describePromptTokens"], "cachedInputTokens": 0,
                "outputTokens": self.usage["describeCompletionTokens"]}


@pytest.fixture
def compiled(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every source ``prepare_lesson`` hands the compiler; the compile returns the Describe
    Image fixture's plan."""
    seen: list[Any] = []

    async def compile_lesson(source: Any, *, model: Any) -> Any:
        seen.append(source)
        return plan()

    monkeypatch.setattr(prepare_module, "compile_lesson", compile_lesson)
    return seen


def media_of(lesson: ingest.Ingested, understanding: Understanding,
             folder: Path) -> pipeline.RecordedMedia:
    return pipeline.RecordedMedia(lesson.assets, understanding, folder / "describe-calls.jsonl")


def test_every_picture_reaches_the_compile_with_what_it_shows(
    tmp_path: Path, compiled: list[Any]
) -> None:
    lesson = lesson_of(tmp_path)
    media = media_of(lesson, Understanding(), tmp_path)
    prepared = asyncio.run(pipeline.prepare(lesson, model=object(), media=media))
    (source,) = compiled
    images = {m.id: m.about for m in source.media if m.kind == "image"}
    assert images == {m: f"A bar chart: the picture {m} as the tutor knows it."
                      for m in ("M1", "M2", "M3")}
    # The lesson row's sources after prepare carry it, and read back as the compiled source.
    about = {m["id"]: m["about"] for page in prepared.sources for m in page.get("media") or []}
    assert about == images
    assert lesson_source(lesson, prepared.sources).digest == source.digest
    # Before it, the pages had none: the digest is what the plan was compiled from.
    assert lesson_source(lesson).digest != source.digest
    usage = prepared.blueprint.usage["media"]
    assert usage["describePromptTokens"] == 3000 and usage["describeCompletionTokens"] == 300
    calls = [json.loads(line) for line in media.path.read_text(encoding="utf-8").splitlines()]
    assert sorted(m for call in calls for m in call["media"]) == ["M1", "M2", "M3"]


def test_a_picture_that_cannot_be_described_is_taught_unknown_with_a_warning(
    tmp_path: Path, compiled: list[Any]
) -> None:
    lesson = lesson_of(tmp_path)
    media = media_of(lesson, Understanding("M2"), tmp_path)
    prepared = asyncio.run(pipeline.prepare(lesson, model=object(), media=media))
    (source,) = compiled
    about = {m.id: m.about for m in source.media}
    assert about["M2"] == "" and about["M1"] and about["M3"]
    assert "image M2 could not be understood" in prepared.warnings
    assert "image M2 could not be understood" in prepared.blueprint.usage["mediaWarnings"]
    log = media.path.read_text(encoding="utf-8")
    assert "sk-private" not in log
    failed = [json.loads(line) for line in log.splitlines() if "errorType" in line]
    assert [(call["media"], call["errorType"]) for call in failed] == [(["M2"], "RuntimeError")]
    assert media.report()["notUnderstood"] == ["M2"]


def test_a_picture_file_that_cannot_be_read_refuses_the_compile(
    tmp_path: Path, compiled: list[Any]
) -> None:
    lesson = lesson_of(tmp_path, unstored=("M3",))
    media = media_of(lesson, Understanding(), tmp_path)
    with pytest.raises(CompileError, match="image M3 could not be read"):
        asyncio.run(pipeline.prepare(lesson, model=object(), media=media))
    assert compiled == []
    code = asyncio.run(pipeline.compile_runs(
        lesson, runs=1, folder=tmp_path, model=object(), media=media))
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert code == 1 and len(report["refused"]) == 1 and "M3" in report["refused"][0]
    assert not (tmp_path / "blueprint-1.json").exists()


def test_each_picture_is_described_once_for_every_compile_and_the_lesson_reads_them(
    tmp_path: Path, compiled: list[Any]
) -> None:
    from tutor_agent.usage import price_llm

    lesson = lesson_of(tmp_path)
    understanding = Understanding("M1")
    media = media_of(lesson, understanding, tmp_path)
    asyncio.run(pipeline.compile_runs(
        lesson, runs=2, folder=tmp_path, model=object(), media=media))
    # Production understands a document version once: two compiles, three descriptions.
    assert len(understanding.described) == 3 and len(compiled) == 2
    assert compiled[0].digest == compiled[1].digest
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    described = report["describe"]
    assert described["calls"] == 3 and described["notUnderstood"] == ["M1"]
    assert described["describePromptTokens"] == 2000
    assert described["usd"] == round(price_llm(understanding.describe_row())["meteredUsd"], 4)
    for run in report["runs"]:
        assert "image M1 could not be understood" in run["mediaWarnings"]
    # The lesson harness teaches each plan from the pages it was compiled from.
    for number in (1, 2):
        sources = compiled_sources(tmp_path / f"blueprint-{number}.json")
        assert lesson_source(lesson, sources).digest == compiled[number - 1].digest
    assert compiled_sources(tmp_path / "plan.json") is None


@pytest.mark.skipif(
    shutil.which("node") is None, reason="the ingest runs the web extractor under node"
)
def test_the_ingest_writes_each_picture_marked_on_its_page_as_the_file_it_is_stored_as(
    tmp_path: Path,
) -> None:
    ingested = ingest.ingest_pdf(PICTURES_PDF, 20, None, assets=tmp_path)
    marked = {m["assetId"]: (page["id"], m) for page in ingested.sources
              for m in page.get("media") or []}
    assert set(marked) == set(ingested.assets) == {"lab-M1", "lab-M2"}
    for asset_id, stored in ingested.assets.items():
        page_id, item = marked[asset_id]
        page = next(p for p in ingested.sources if p["id"] == page_id)
        assert "{{media:" + item["id"] + "}}" in page["text"]
        assert stored["mediaId"] == item["id"] and page_id == f"page-{stored['page']}"
        data = Path(stored["file"]).read_bytes()
        assert Path(stored["file"]).parent == tmp_path
        assert hashlib.sha256(data).hexdigest() == stored["sha256"] == item["sha256"]
        assert stored["mimeType"] == item["mimeType"] and item["about"] == ""
    # The chart is stored as PNG; the photograph as the document's own JPEG.
    assert Path(ingested.assets["lab-M1"]["file"]).read_bytes().startswith(PNG)
    assert Path(ingested.assets["lab-M2"]["file"]).read_bytes().startswith(JPEG)
    assert ingested.assets["lab-M2"]["mimeType"] == "image/jpeg"
