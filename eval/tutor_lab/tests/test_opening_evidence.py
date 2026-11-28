"""The initial utterance and every prepared alternative are visible academic evidence."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from tutor_agent.lesson.blueprint import OpeningVariant

from eval.tutor_lab.lesson import academic_failures, fidelity, run_lesson, transcript
from eval.tutor_lab.opening import OPENING_CRITERIA, opening_quality
from eval.tutor_lab.tests.support import READING, ScriptedModel, blueprint


def lesson_with_openings():
    return blueprint().model_copy(update={"opening_variants": [
        OpeningVariant(
            id="experience", approach="experience",
            introduction="Hello {name}. Today we will talk about things that happened yesterday.",
            question="Have you ever tried telling someone about your day in English?",
            paragraphIds=["P1"],
        ),
        OpeningVariant(
            id="difficulty", approach="difficulty",
            introduction="Hi {name}. We are putting yesterday into English today.",
            question="What feels tricky when you tell someone about yesterday?",
            paragraphIds=["P1"],
        ),
    ]})


def recorded(*, answered: bool = False):
    tutor = ScriptedModel(
        READING,
        "INTENT: answer\n<speech>You have not tried it before, so we will start simply.</speech>"
        "<speech>Yesterday uses went instead of go.</speech>"
        "<speech>[[ask]] Change 'He goes today' to describe yesterday.</speech>",
    ) if answered else ScriptedModel()
    scenario = {"openingVariantId": "difficulty", "maxTurns": 1,
                "silent": not answered,
                "script": [{"when": "open", "say": "I have never tried it before."},
                           {"when": "check", "say": "He went yesterday."}]}
    return asyncio.run(run_lesson(
        lesson_with_openings(), scenario, learner_name="Asha",
        tutor_model=tutor, learner_model=ScriptedModel(),
    ))


class OpeningJudge:
    def __init__(self, *, failed: str = "", fabricated: bool = False):
        self.messages: list[list[tuple[str, str]]] = []
        self.failed = failed
        self.fabricated = fabricated

    async def __call__(self, messages):
        self.messages.append(messages)
        evidence = messages[-1][1]
        utterance = evidence.split("\n\nUTTERANCE:\n", 1)[1].split(
            "\n\nOBSERVED CONVERSATION:\n", 1,
        )[0]
        conversation = json.loads(evidence.split("\n\nOBSERVED CONVERSATION:\n", 1)[1].split(
            "\n\nPRIVATE TASK MATERIAL", 1,
        )[0])
        judged = {}
        for name in OPENING_CRITERIA:
            if name == "responsiveContinuation" and not conversation:
                judged[name] = {"meets": None, "quotes": [], "reason": "Not observed."}
            else:
                judged[name] = {
                    "meets": name != self.failed,
                    "quotes": ["invented evidence" if self.fabricated else utterance],
                    "reason": "Semantic reading of the supplied utterance.",
                }
        return SimpleNamespace(text=json.dumps(judged))


def test_opening_and_learner_answer_are_recorded_without_shifting_turn_indices():
    result = recorded(answered=True)
    opening = result["opening"]
    assert opening["variantId"] == "difficulty" and opening["approach"] == "difficulty"
    assert opening["introduction"].startswith("Hi Asha.")
    assert opening["question"] in opening["utterance"] and opening["paragraphIds"] == ["P1"]
    assert [item["variantId"] for item in result["openingVariants"]] == [
        "experience", "difficulty",
    ]
    assert result["learner"][0]["turn"] == result["turns"][0]["turn"] == 0
    assert result["turns"][0]["stageBefore"] == "opening"
    text = transcript(result, lesson_with_openings())
    assert text.index(opening["utterance"]) < text.index("I have never tried it before.")
    assert text.index("I have never tried it before.") < text.index(result["turns"][0]["speech"])


def test_a_silent_session_still_shows_the_actual_greeting_to_both_judges():
    result = recorded()
    assert not result["turns"]
    assert result["opening"]["utterance"] in transcript(result, lesson_with_openings())

    class FidelityJudge:
        async def __call__(self, messages):
            assert result["opening"]["utterance"] in messages[-1][1]
            return SimpleNamespace(text='{"examFacts": [], "unsupported": [], "madeExamples": []}')

    judged = asyncio.run(fidelity(result, "Talk about yesterday.", FidelityJudge()))
    assert judged["turns"][0]["turn"] == "opening" and judged["judged"] == 1
    judge = OpeningJudge()
    quality = asyncio.run(opening_quality(result, "Talk about yesterday.", judge))
    assert quality["status"] == "complete" and quality["judged"] == 2
    assert all(v["criteria"]["responsiveContinuation"]["meets"] is None
               for v in quality["variants"])
    assert len(judge.messages) == len(result["openingVariants"])


def test_only_the_selected_variant_receives_observed_responsive_conversation():
    result = recorded(answered=True)
    judge = OpeningJudge()
    quality = asyncio.run(opening_quality(result, "Talk about yesterday.", judge))
    assert quality["status"] == "complete"
    assert "I have never tried it before." not in judge.messages[0][-1][1]
    assert "I have never tried it before." in judge.messages[1][-1][1]
    assert result["turns"][0]["speech"] in judge.messages[1][-1][1]
    assert quality["variants"][0]["criteria"]["responsiveContinuation"]["meets"] is None
    assert quality["variants"][1]["criteria"]["responsiveContinuation"]["meets"] is True


@pytest.mark.parametrize("beat,stage_before,stage_after,task_phase", [
    ("place", "opening", "ask", ""),
    ("task_present", "task", "task", "present"),
])
def test_the_judge_sees_when_timing_belongs_to_teaching_or_requested_practice(
    beat, stage_before, stage_after, task_phase,
):
    result = recorded()
    result["learner"] = [{"turn": 0, "moment": "opening",
                          "said": "Please begin the lesson.",
                          "asked": result["opening"]["question"]}]
    timing = "This approved task gives you forty seconds to speak."
    result["turns"] = [{"turn": 0, "beat": beat, "stageBefore": stage_before,
                        "stageAfter": stage_after, "taskPhase": task_phase,
                        "speech": timing, "claimedBefore": [], "claimedAfter": []}]
    judge = OpeningJudge()
    quality = asyncio.run(opening_quality(result, timing, judge))
    context = judge.messages[1][-1][1]
    observed = json.loads(context.split("\n\nOBSERVED CONVERSATION:\n", 1)[1].split(
        "\n\nPRIVATE TASK MATERIAL", 1,
    )[0])
    assert observed[0]["moment"] == "opening" and observed[0]["asked"]
    assert observed[1]["beat"] == beat and observed[1]["stageBefore"] == stage_before
    assert observed[1]["stageAfter"] == stage_after and observed[1]["taskPhase"] == task_phase
    assert timing not in result["opening"]["utterance"]
    assert quality["status"] == "complete"


def test_a_later_teaching_quote_cannot_be_used_as_evidence_about_the_welcome():
    result = recorded(answered=True)

    class WrongPhaseJudge(OpeningJudge):
        async def __call__(self, messages):
            response = await super().__call__(messages)
            read = json.loads(response.text)
            read["examMechanicsDeferred"] = {
                "meets": False, "quotes": [result["turns"][0]["speech"]],
                "reason": "Mistook the first teaching step for the prepared welcome.",
            }
            return SimpleNamespace(text=json.dumps(read))

    quality = asyncio.run(opening_quality(result, "Talk about yesterday.", WrongPhaseJudge()))
    assert quality["invalidJudgments"] == 2
    assert not quality["failedVariants"]


def test_a_claim_and_later_personal_clarifications_all_reach_the_opening_judge():
    result = recorded()
    result["learner"] = [
        {"turn": 0, "moment": "opening", "said": "I know the basic task already."},
        {"turn": 1, "moment": "opening", "said": "Finding ideas is not the problem."},
        {"turn": 2, "moment": "opening", "said": "I lose track when organising the words."},
    ]
    result["turns"] = [
        {"turn": 0, "stageBefore": "opening", "beat": "place",
         "speech": "What happens when you try to answer?"},
        {"turn": 1, "stageBefore": "opening", "beat": "place",
         "speech": "When do you lose track?"},
        {"turn": 2, "stageBefore": "opening", "beat": "place",
         "speech": "We will focus on organising the words. Let us check the part you know."},
        {"turn": 3, "stageBefore": "teach", "beat": "check",
         "speech": "Here is the approved question about the task."},
    ]
    judge = OpeningJudge()
    asyncio.run(opening_quality(result, "Talk about yesterday.", judge))
    selected_evidence = judge.messages[1][-1][1]
    assert all(entry["said"] in selected_evidence for entry in result["learner"])
    assert all(turn["speech"] in selected_evidence for turn in result["turns"])


def test_semantic_failure_is_quoted_and_fails_acceptance_even_if_fidelity_passes():
    result = recorded()
    quality = asyncio.run(opening_quality(
        result, "Talk about yesterday.", OpeningJudge(failed="noviceAccessibility"),
    ))
    report = {"lesson": {"finished": True}, "questions": {"praiseWithoutCorrect": []},
              "fidelity": {"status": "complete"}, "openingQuality": quality}
    assert academic_failures(report) == ["openingQuality"]
    assert quality["failedVariants"] == ["experience", "difficulty"]
    assert quality["variants"][0]["criteria"]["noviceAccessibility"]["quotes"]


@pytest.mark.parametrize("response", ["{}", "not json"])
def test_invalid_judgments_and_fabricated_quotes_cannot_establish_opening_quality(response):
    class InvalidJudge:
        async def __call__(self, messages):
            return SimpleNamespace(text=response)

    for judge in (InvalidJudge(), OpeningJudge(fabricated=True)):
        quality = asyncio.run(opening_quality(recorded(), "Talk about yesterday.", judge))
        assert quality["status"] == "failed" and quality["invalidJudgments"] == 2


def test_provider_failure_is_unknown_and_never_copies_sensitive_diagnostics():
    class BrokenJudge:
        async def __call__(self, messages):
            raise RuntimeError("credential-bearing provider diagnostic")

    quality = asyncio.run(opening_quality(recorded(), "Talk about yesterday.", BrokenJudge()))
    assert quality["status"] == "failed" and quality["invalidJudgments"] == 2
    assert "credential" not in str(quality)


def test_recorded_timing_regression_remains_visible_to_the_semantic_judge():
    """A supported exam fact can still be pedagogically misplaced in the greeting."""
    path = Path(__file__).parents[1] / "fixtures" / "opening-regressions.json"
    evidence = json.loads(path.read_text(encoding="utf-8"))["r4DescribeImage"]
    judge = OpeningJudge(failed="examMechanicsDeferred")
    result = {"opening": evidence["opening"], "turns": [], "learner": []}
    quality = asyncio.run(opening_quality(
        result, "You have 40 seconds to describe the image.", judge,
    ))
    assert evidence["opening"]["utterance"] in judge.messages[0][-1][1]
    assert quality["variants"][0]["failed"] == ["examMechanicsDeferred"]
    assert evidence["kind"] == "prepared-artifact"
