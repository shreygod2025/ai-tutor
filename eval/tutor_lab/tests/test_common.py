"""Missing audible timing stays unknown, and paid model evidence survives failures."""

import asyncio
import json

import pytest

from eval.tutor_lab.common import Generation, RecordingModel, pct


def test_percentiles_exclude_non_audible_turns_without_inventing_zero_latency():
    assert pct([None, None], 0.5) is None
    assert pct([1.0, None, 2.0, None, 3.0], 0.5) == 2.0


def test_model_call_is_saved_before_a_later_failure_and_errors_reveal_only_type(tmp_path):
    class Model:
        name = "offline-model"

        async def __call__(self, messages):
            if messages[-1][1] == "fail":
                raise ValueError("private provider exception detail")
            return Generation("<speech>Teaching.</speech>", 0.1, 0.2, 0.3, 10, 4, 3, 2)

    path = tmp_path / "calls.jsonl"
    model = RecordingModel(Model(), path, role="tutor")
    messages = [("system", "The selected action")]
    result = asyncio.run(model(messages))
    (saved,) = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert saved["text"] == result.text and saved["messages"] == [list(messages[0])]
    assert saved["prompt_tokens"] == 10 and saved["cache_written_tokens"] == 2
    assert saved["role"] == "tutor" and saved["call"] == 1
    with pytest.raises(ValueError):
        asyncio.run(model([("system", "fail")]))
    log = path.read_text(encoding="utf-8")
    assert len(log.splitlines()) == 2 and "private provider exception detail" not in log
    assert json.loads(log.splitlines()[-1])["errorType"] == "ValueError"
