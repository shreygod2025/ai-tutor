"""``audit`` over a real session and ``measure`` over a lab lesson, offline: the owner's own
session (30b8ffda) audited with a fake judge, and nothing the learner said in what is
written or printed."""

from __future__ import annotations

import asyncio
import json
from argparse import Namespace

import pytest

from eval.tutor_lab import audit, common
from eval.tutor_lab.tests.test_naturalness import PLANS, SESSION, FakeJudge, v3_result

LEARNER = [row["text"] for row in json.loads((SESSION / "journal.json").read_text(
    encoding="utf-8")) if row["role"] == "learner"]


def audit_args(**given: object) -> Namespace:
    found = {"session": [str(SESSION)], "journal": None, "plan": None, "checkpoint": None,
             "pdf": None, "fidelity_from": None, "no_judge": False,
             "expect": ["t1i3=correct", "t1i2=correct"], "name": None}
    found.update(given)
    return Namespace(**found)


def test_the_audit_of_the_owners_session_holds_none_of_his_words(tmp_path, monkeypatch,
                                                                  capsys) -> None:
    monkeypatch.setattr(audit, "out_dir", lambda kind, name: tmp_path)
    monkeypatch.setattr(common, "TutorModel", FakeJudge)
    assert asyncio.run(audit.run_audit(audit_args())) == 0
    written = (tmp_path / "report.json").read_text(encoding="utf-8")
    printed = capsys.readouterr().out
    for words in LEARNER:
        if len(words.split()) > 2:
            assert words not in written and words not in printed, words
    report = json.loads(written)
    (session,) = report["sessions"]
    assert session["session"] == "session-30b8ffda"
    assert session["creditsFromOpening"] == [{"criterion": "t1i2.1", "kind": "shown"}]
    assert session["redundantTeachMoves"] == 1 and session["gradeAgreement"] == 0.5
    assert session["echoAnswerable"] == 1.0 and session["inventedReasons"] == 3
    assert report["pooled"]["checksJudged"] == 2 and report["pooled"]["echoAnswerable"] == 1.0
    assert {g["name"]: g["verdict"] for g in session["gates"]}["echoAnswerable"] == "FAIL"
    assert all("why" not in check for check in session["checks"])


def test_an_audit_reads_one_session_by_its_files_and_needs_its_plan(tmp_path,
                                                                   monkeypatch) -> None:
    monkeypatch.setattr(audit, "out_dir", lambda kind, name: tmp_path)
    args = audit_args(session=None, journal=str(SESSION / "journal.json"),
                      plan=str(SESSION / "plan.json"), no_judge=True, expect=None,
                      fidelity_from=str(PLANS / "describe-image.v3.json"))
    assert asyncio.run(audit.run_audit(args)) == 0
    (session,) = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["sessions"]
    assert session["status"] == "skipped" and session["checksPerTarget"]["byTarget"] == {"t1": 2}
    with pytest.raises(SystemExit, match="--plan"):
        audit.session_files(audit_args(session=None, journal="j.json"))
    with pytest.raises(SystemExit, match="check=verdict"):
        audit.expectations(["t1i3"])


def test_measure_re_measures_a_lesson_folder(tmp_path) -> None:
    (tmp_path / "result.json").write_text(json.dumps(v3_result()), encoding="utf-8")
    args = Namespace(lesson=str(tmp_path), blueprint=str(PLANS / "describe-image.v3.json"),
                     scenario=None, pdf=None, fidelity_from=None, no_judge=True)
    assert asyncio.run(audit.run_measure(args)) == 0
    measured = json.loads((tmp_path / "naturalness.json").read_text(encoding="utf-8"))
    assert measured["creditsSource"] == "engine" and measured["redundantTeachMoves"] == 1
    assert {g["name"] for g in measured["gates"]} >= {"echoAnswerable", "falseCuts"}


def test_the_fidelity_block_comes_from_a_v3_plan_of_the_same_document() -> None:
    block = audit.fidelity_of(Namespace(fidelity_from=str(PLANS / "describe-image.v3.json")))
    assert block is not None and block["sequences"]
    assert audit.fidelity_of(Namespace(fidelity_from=None)) is None
