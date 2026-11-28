"""A whole Blueprint v3 lesson through the lab's lesson harness, offline: lane A's Describe
Image and Read Aloud plans, the production engine, policy, cards and turn finishing, a
scripted model in the tutor's and the learner's seats, the evidence reader driven as the
session drives it, and every measure of ``naturalness`` computed on the result with a
fake judge and the live fidelity guard. No model is called and nothing is billed.

The scripted model answers each card by what it is (``CardModel``): the opening's private
reading, the evidence reader, the private assessment, and the speaking turn, which says a
sentence with each board note the card lists and, when the card has a check, a question
the tutor writes live. What is tested is what the harness and the measures do with a v3
lesson, not what a model would say.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import pytest

from eval.tutor_lab import naturalness as n
from eval.tutor_lab.common import Generation
from eval.tutor_lab.lesson import run_lesson, score
from eval.tutor_lab.tests.test_pipeline_score import fixture

#: The owner's opening answer (session 30b8ffda), the words ``knows-early`` says.
OPENING = (
    "Um, so basically it felt like it was normal like I had to, um, I normally see the highs "
    "and the lows of a graph or maybe like, you know, I see the main features of an image."
)
#: What the learner says over the second part's first turn (the first part's chunks open on
#: their case, so its first turn asks): an aside the evidence reader reads.
ASIDE = ("So in the real task I should pick the bar that stands out, like the tallest one, "
         "and compare it with the others?")
#: The scripted answers, each marked with the verdict its author expects.
CHUNK_ANSWER = "The hotel bars stand out, they are the tallest next to all the others."
TARGET_ANSWER = "I describe the main features and how they relate, not every label."
#: The question a scripted turn hands a live check over on.
LIVE_QUESTION = "Looking at the chart, which feature would you start with, and why?"
TOKEN = re.compile(r"\[\[(t\d+c\d+b\d+(?:\.\d+)?)\]\]")
SIZES = logging.getLogger("tutor-lab.v3-lesson")
#: Every measure of REDESIGN 6.1 a lesson report holds.
MEASURES = (
    "checkBuildsOn", "buildsOnLearnerOrInstance", "echoAnswerable", "trivialChecks",
    "checkInventsMaterial", "framesBeforeMiss", "inventedExamClaims", "elaborations",
    "inventedReasons", "tutorTurnWords",
    "wordsBetweenFloors", "longestMonologueSeconds", "learnerTalkShare",
    "learnerTurnsPerMinute", "redundantTeachMoves", "checkFirstMissed", "creditsFromOpening",
    "turnsToFirstNewCheck", "checksPerTarget", "gradeAgreement", "ordinalErrors",
    "numberErrors", "falseCuts", "fidelityCuts",
)


def _data(card: str) -> dict[str, Any]:
    for line in reversed(card.splitlines()):
        if line.startswith("DATA: "):
            return json.loads(line[len("DATA: "):])
    return {}


def _quote(words: str, *candidates: str) -> str:
    return next((c for c in candidates if c in words), "")


class CardModel:
    """The tutor's and the learner's seats, scripted by what each card is."""

    name = "offline-cards"

    def __init__(self) -> None:
        self.heads: list[str] = []
        self.evidence: list[dict[str, Any]] = []

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        card = messages[-1][1]
        head = card.splitlines()[0] if card else ""
        self.heads.append(head)
        if messages[0][1].startswith("You role-play a learner"):
            text = "I would start with what stands out most and compare it with the rest."
        elif head.startswith("READ THE OPENING ANSWER"):
            said = str(_data(card).get("learnerAnswer") or "")
            quote = _quote(said, "I see the main features of an image")
            text = json.dumps({"claims": [], "credits": [
                {"criterion": "t1c2k.1", "quote": quote, "kind": "claimed"},
            ] if quote else []})
        elif head.startswith("READ FOR EVIDENCE"):
            data = _data(card)
            self.evidence.append(data)
            said = str(data.get("learnerAnswer") or "")
            opened = [c["id"] for c in data.get("openCriteria") or []]
            # The aside shows the first two criteria still open.
            credits = [
                {"criterion": criterion, "quote": quote, "kind": "shown"}
                for criterion, quote in zip(opened, (
                    _quote(said, "pick the bar that stands out"),
                    _quote(said, "compare it with the others"),
                ), strict=False) if quote
            ]
            text = json.dumps({"credits": credits})
        elif head.startswith("ASSESS THE CURRENT RESPONSE"):
            data = _data(card)
            ids = [c["id"] if isinstance(c, dict) else c for c in data.get("criteria") or []]
            text = json.dumps({
                "verdict": "correct", "reason": "demonstrated", "metCriteria": ids,
                "missingCriteria": [], "misconception": "", "intent": "answer",
                "evidence": str(data.get("learnerAnswer") or "")[:40], "navigationTarget": "",
                "learnerQuestion": "", "formSlip": "", "credits": [],
            })
        else:
            spans = [f"<speech>[[{token}]] Here is that idea, put plainly.</speech>"
                     for token in dict.fromkeys(TOKEN.findall(card))]
            spans = spans or ["<speech>Here is that idea, put plainly.</speech>"]
            if "CHECK " in card:
                spans.append(f"<speech>{LIVE_QUESTION}</speech>")
            elif "EXACTLY" in card:
                question = card.split("EXACTLY as written, every word, as the very last thing "
                                      "you say: ", 1)[-1].splitlines()[0]
                spans.append(f"<speech>{question}</speech>")
            if "[[answered]]" in card:
                spans.append("<speech>That is the model answer. [[answered]]</speech>")
            text = "INTENT: answer\nTONE: warm\n" + "".join(spans)
        return Generation(text, 0.1, 0.2, 0.3, 10, 4, 3)


class Judge:
    """The lab's judges, offline: every check built on its instance and fit, no reason
    invented, every sentence the guard flags read as supported."""

    name = "offline-judge"

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        words = messages[-1][1].splitlines()[0].split()
        if words[0] == "CHECK":
            answer: Any = {"buildsOn": "instance", "echoAnswerable": False, "trivial": False,
                           "inventsMaterial": False, "frame": False, "why": "it uses the chart"}
        elif words[0] == "TURN":
            answer = {"reasons": []}
        elif words[:2] == ["LEARNER", "TURN"]:
            answer = {"credits": []}
        else:
            answer = {"supported": True, "paragraph": "P5"}
        return Generation(json.dumps(answer), None, 0.0, 0.0, 0, 0, 0)


SCENARIO = {
    "description": "Offline: the owner's opening, an answer to the first chunk's check and "
                   "to the target check, and an aside over the second part's first turn.",
    "persona": "a learner who has described charts before.",
    "maxTurns": 40,
    # The second part is said in passing in a turn of its own, the aside spoken over it.
    "leadOn": False,
    "script": [
        {"when": "open", "say": OPENING},
        {"when": "teach", "over": True, "segment": 2, "say": ASIDE},
        {"when": "teach", "segment": 1, "say": CHUNK_ANSWER, "expect": "correct"},
        {"when": "check", "segment": 1, "say": TARGET_ANSWER, "expect": "correct"},
    ],
}


def run(name: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], CardModel]:
    plan, source = fixture(name)
    model = CardModel()
    result = asyncio.run(run_lesson(plan, SCENARIO, learner_name="Rakesh", tutor_model=model,
                                    learner_model=model, source=source))
    scored = score(result, plan, source.text())
    plan_json = json.loads(plan.model_dump_json(by_alias=True))
    guard = n.live_guard()
    assert guard is not None, "the live fidelity guard is in this tree"
    report = asyncio.run(n.measure(
        n.from_lesson(result, plan_json, scenario=SCENARIO), Judge(),
        document=[(p.id, p.text) for p in source.paragraphs], guard=guard,
        fidelity=plan_json["fidelity"],
    ))
    return result, scored, report, model


@pytest.fixture(scope="module")
def describe_image() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], CardModel]:
    return run("describe-image")


def test_a_v3_lesson_runs_to_its_recap_offline(describe_image) -> None:
    result, scored, _report, model = describe_image
    assert result["finished"] and not result["waiting"] and result["unusedScript"] == []
    conversation = scored["conversation"]
    assert conversation["gatesFailed"] == [] and conversation["silentTurns"] == 0
    assert scored["questions"]["praiseWithoutCorrect"] == []
    assert scored["questions"]["decisionDrift"] == []
    assert {t["beat"] for t in result["turns"]} >= {"place", "teach", "reply", "grade", "recap"}
    # Every check the lesson opened, as heard, and the engine's record of them.
    asked = result["checksAsked"]
    assert asked and {entry["question"] for entry in asked} == {LIVE_QUESTION}
    assert scored["lesson"]["checksAsked"] == len(asked)
    assert any(head.startswith("TURN CARD — CHECK") for head in model.heads)
    records = result["targets"]
    assert "items" not in records["t1"] and records["t1"]["chunks"]
    assert set(records["t1"]["checks"]) >= {"t1c2k", "t1k"}


def test_the_evidence_reader_reads_the_aside_and_its_credits_hold(describe_image) -> None:
    result, scored, _report, model = describe_image
    (read,) = [t["evidence"] for t in result["turns"] if t.get("evidence")]
    assert model.evidence and model.evidence[0]["learnerAnswer"] == ASIDE
    shown = [c["id"] for c in model.evidence[0]["openCriteria"][:2]]
    assert len(shown) == 2 and all(not c.startswith("t1") for c in shown)
    assert read["credits"] and {c["criterion_id"] for c in read["credits"]} == set(shown)
    said = {entry["said"] for entry in result["learner"]}
    assert ASIDE in said and any(entry.get("over") for entry in result["learner"])
    credited = {(c["criterion_id"], c["kind"]) for c in result["credits"]}
    assert {("t1c2k.1", "claimed"), *((c, "shown") for c in shown)} <= credited
    assert scored["lesson"]["evidenceReads"] == 1 and scored["lesson"]["evidenceCredits"] == 2


def test_every_naturalness_measure_is_computed_on_the_v3_lesson(describe_image,
                                                                 record_property) -> None:
    _result, _scored, report, _model = describe_image
    assert report["status"] == "complete" and report["invalidJudgments"] == 0
    assert report["creditsSource"] == "engine" and report["fidelityGuard"] == "live"
    missing = [name for name in MEASURES if report.get(name) is None]
    assert missing == []
    assert report["creditsFromOpening"] == [
        {"criterion": "t1c2k.1", "kind": "claimed", "quote": "I see the main features of an image"},
    ]
    assert report["gradeAgreement"] == 1.0 and len(report["graded"]) == 2
    assert report["checks"] and all("buildsOn" in check for check in report["checks"])
    for name in MEASURES:
        SIZES.info("measure %s = %s", name, report[name])
        record_property(f"measure_{name}", json.dumps(report[name], default=str))


def test_read_aloud_runs_offline_too() -> None:
    """Read Aloud's first part teaches brief chunks only, so the lines scripted for its
    first part's checks never come: nothing is marked for the grade agreement, and every
    other measure is computed."""
    result, scored, report, _model = run("read-aloud")
    assert result["finished"] and result["checksAsked"] and report["status"] == "complete"
    assert scored["lesson"]["evidenceReads"] == 1
    assert [m for m in MEASURES if report.get(m) is None] == ["gradeAgreement"]


class PresenceOnReply(CardModel):
    """The speaking model reads the aside as presence ("go on")."""

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        generation = await super().__call__(messages)
        if messages[-1][1].startswith("TURN CARD — REPLY"):
            generation = Generation(generation.text.replace("INTENT: answer", "INTENT: more"),
                                    0.1, 0.2, 0.3, 10, 4, 3)
        return generation


def test_the_evidence_reader_never_reads_a_turn_the_model_read_as_presence() -> None:
    """As in the session, the reader starts once the turn's INTENT is read, and never on
    presence, a request to hear the words again or a move."""
    plan, source = fixture("describe-image")
    model = PresenceOnReply()
    result = asyncio.run(run_lesson(plan, SCENARIO, learner_name="Rakesh", tutor_model=model,
                                    learner_model=model, source=source))
    reply = next(t for t in result["turns"] if t["beat"] == "reply")
    assert reply["intent"] == "more" and "evidence" not in reply
    assert model.evidence == [] and not any(t.get("evidence") for t in result["turns"])


#: A hand-over question quoting a sentence no document, plan or learner holds: the live
#: guard's quote rule cuts it.
QUOTED_QUESTION = 'Which word is stressed in "The weather was lovely yesterday"?'


class QuotesOnce(CardModel):
    """The first check is handed over on a made-up quotation; every later one is not."""

    def __init__(self) -> None:
        super().__init__()
        self.quoted = False

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        generation = await super().__call__(messages)
        if not self.quoted and LIVE_QUESTION in generation.text:
            self.quoted = True
            generation = Generation(generation.text.replace(LIVE_QUESTION, QUOTED_QUESTION),
                                    0.1, 0.2, 0.3, 10, 4, 3)
        return generation


def test_the_lab_runs_the_live_guard_and_the_ask_repair_follows_a_cut_question() -> None:
    """The lab's turn goes through the stream's own guard (``turns.guard_speech``): the
    cut question is never heard, the turn hands nothing over, the ask repair puts the check
    again, and the measures read the cut as the run recorded it, not as heard."""
    plan, source = fixture("describe-image")
    model = QuotesOnce()
    # Nothing said over a turn: a turn spoken over hands nothing over to repair.
    scenario = {**SCENARIO, "script": [s for s in SCENARIO["script"] if not s.get("over")]}
    result = asyncio.run(run_lesson(plan, scenario, learner_name="Rakesh", tutor_model=model,
                                    learner_model=model, source=source))
    assert model.quoted and result["fidelityGuard"] == "live"
    at, cut = next((i, t) for i, t in enumerate(result["turns"]) if t["fidelityCuts"])
    (found,) = cut["fidelityCuts"]
    assert found["kind"] == "quote" and found["check"] and "weather" in found["sentence"]
    assert cut["handoverCut"] and cut["askRepair"] == "ask" and not cut["waits"]
    repair = result["turns"][at + 1]
    assert repair["beat"] == "ask" and LIVE_QUESTION in repair["speech"]
    assert not any("weather was lovely" in t["speech"] for t in result["turns"])
    assert LIVE_QUESTION in {entry["question"] for entry in result["checksAsked"]}
    plan_json = json.loads(plan.model_dump_json(by_alias=True))
    report = asyncio.run(n.measure(
        n.from_lesson(result, plan_json, scenario=scenario), Judge(),
        document=[(p.id, p.text) for p in source.paragraphs], guard=n.live_guard(),
        fidelity=plan_json["fidelity"],
    ))
    assert report["fidelityGuard"] == "live"
    (reported,) = report["fidelityCuts"]["quote"]
    assert reported["turn"] and "weather" in reported["sentence"]
    assert report["quoteErrors"] == 0 and report["numberErrors"] == 0
    heard = [f for f in report["guardFindings"] if f["heard"]]
    assert all(not f["cut"] for f in heard)


def test_the_lab_learner_answers_at_the_length_the_request_asks_for() -> None:
    """A check that asks for a performance gets a whole attempt (the 4 Nov trial's learner
    answered 24 to 27 words whatever it was asked), cut only past the longest response window
    a task gives."""
    from tutor_agent.limits import LESSON

    from eval.tutor_lab.lesson import LEARNER_MAX_WORDS, LEARNER_SYSTEM, Learner

    assert "one or two short sentences" not in LEARNER_SYSTEM
    assert "the length the tutor's request asks for" in LEARNER_SYSTEM
    assert "the whole attempt" in LEARNER_SYSTEM
    longest = max(float(c.get("respondSeconds", 0)) for c in LESSON["tasks"]["timing"].values())
    assert LEARNER_MAX_WORDS == int(longest * float(LESSON["teach"]["spokenWordsPerSecond"]))

    class Speaks:
        name = "offline-learner"

        def __init__(self, words: int) -> None:
            self.words = words

        async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
            return Generation(" ".join(["word"] * self.words), None, 0.0, 0.0, 0, 0, 0)

    attempt = asyncio.run(Learner({}, Speaks(100)).answer("Describe the image.", "Go ahead."))
    assert len(attempt.split()) == 100
    runaway = asyncio.run(Learner({}, Speaks(LEARNER_MAX_WORDS + 50)).answer("Go on.", "Go."))
    assert len(runaway.split()) == LEARNER_MAX_WORDS
