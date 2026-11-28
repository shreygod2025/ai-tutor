""""Say that again" in the lab: the private assessor reads it, code says the tutor's last
words once more with no speaking generation, nothing is drawn, and no attempt is spent."""

from __future__ import annotations

import asyncio
import json

from eval.tutor_lab.lesson import probes, run_lesson
from eval.tutor_lab.tests.support import (
    QUESTION,
    READING,
    ScriptedModel,
    assessment,
    blueprint,
)


def test_say_that_again_is_said_by_code_with_no_speaking_generation() -> None:
    again = json.dumps({
        "verdict": "uncertain", "reason": "non_answer", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "again", "evidence": "",
    })
    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        again,
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You demonstrated the past form independently today.</speech>",
    )
    scenario = {"maxTurns": 6, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "check", "say": "Sorry, can you say that again?", "probe": "replay"},
        {"when": "check", "say": "He went yesterday."},
    ]}
    result = asyncio.run(run_lesson(
        blueprint(), scenario, learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    replay = next(turn for turn in result["turns"] if turn["beat"] == "replay")
    assert replay["script"] and replay["speech"] == QUESTION
    assert replay["modelCalls"] == 1 and replay["ttft"] is None  # the assessor alone
    assert not [row for row in result["board"] if row["turn"] == replay["turn"]]
    assert probes(result, "")["failed"] == []
    # The repeat spent no attempt: the answer after it is a first-time success.
    assert result["finished"] and result["targets"]["s1"]["checks"] == {"s1q1": "independent"}
