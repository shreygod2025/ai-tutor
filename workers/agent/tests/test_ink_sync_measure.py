"""scripts/ink-sync-measure.py joins the worker's ink lines and the browser's ledger."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ink-sync-measure.py"

B = "INFO:tutor-agent.brain:brain "
#: A wall clock in epoch milliseconds, as both ledgers carry it.
T0 = 1_760_000_000_000
RUN_A = (
    f"event=ink_run session=abc token=s1b1 source_id=tutor-1:0 at_ms={T0 + 20} hold_ms=200 "
    "queue_ms=20 send_ms=2 saves_queued=0 shapes=1 segments=seg_a total_ms=62"
)
WORKER = "\n".join([
    B + f"event=ink_run session=zzz token=old at_ms={T0 - 9} queue_ms=9000 segments=seg_z",
    B + f"event=ink_heard session=abc token=s1b1 source_id=tutor-1:0 at_ms={T0} offset=0 audible=4",
    B + RUN_A,
    json.dumps({"message": "brain " + RUN_A}),  # the JSON-wrapped copy of the same line
    B + f"event=ink_heard session=abc token=s1b2 source_id=tutor-1:1 at_ms={T0 + 1700} offset=40",
    B + f"event=ink_run session=abc token=s1b2 source_id=tutor-1:1 at_ms={T0 + 2000} "
    "hold_ms=250 queue_ms=300 send_ms=1 saves_queued=2 shapes=2 "
    "segments=seg_b total_ms=501",
    B + "event=ink_unheard session=abc utterance=tutor-1 token=s1b3 reason=cut offset=50 "
    "audible=30 spoken=60",
    B + 'event=board_dropped session=abc turn=2 token=s1b4 reason="beat changed" '
    "source_id=tutor-1:3",
    "INFO:tutor-agent:something that is not a brain line",
])
BROWSER = [
    {"event": "voice.onset", "t": T0 + 100},
    {"event": "ink.arrive", "t": T0 + 30, "batchId": "b1", "audioSegmentId": "seg_a", "shapes": 1},
    {"event": "ink.commit", "t": T0 + 40, "id": "tutor_b1_0", "batchId": "b1",
     "audioSegmentId": "seg_a", "op": "text", "startsAtMs": T0 + 40, "durationMs": 1000,
     "waitMs": 10},
    {"event": "voice.offset", "t": T0 + 1500},
    {"event": "voice.onset", "t": T0 + 1800},
    {"event": "ink.arrive", "t": T0 + 2010, "batchId": "b2", "audioSegmentId": "seg_b",
     "shapes": 2},
    {"event": "ink.commit", "t": T0 + 2010, "id": "tutor_b2_0", "batchId": "b2",
     "audioSegmentId": "seg_b", "op": "text", "startsAtMs": T0 + 2010, "durationMs": 500,
     "waitMs": 0},
    {"event": "ink.commit", "t": T0 + 2010, "id": "tutor_b2_1", "batchId": "b2",
     "audioSegmentId": "seg_b", "op": "highlight", "startsAtMs": T0 + 2770, "durationMs": 500,
     "waitMs": 760},
    {"event": "voice.offset", "t": T0 + 3000},
    # The pen caught up: the highlight's window moved from +2770 to +2100.
    {"event": "ink.catch_up", "t": T0 + 2050, "batchId": "b3", "behindMs": 900, "budgetMs": 250,
     "shapes": [{"id": "tutor_b2_1", "startsAtMs": T0 + 2100, "durationMs": 200}]},
]


def _load():
    spec = importlib.util.spec_from_file_location("ink_sync_measure", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["ink_sync_measure"] = module
    spec.loader.exec_module(module)
    return module


def _files(tmp_path: Path) -> tuple[Path, Path]:
    worker = tmp_path / "worker.log"
    worker.write_text(WORKER, encoding="utf-8")
    browser = tmp_path / "console.jsonl"
    browser.write_text(
        "\n".join(json.dumps({**e, "_wall": T0, "_level": "info"}) for e in BROWSER) + "\n"
        + "[tutor] voice.onset " + json.dumps({"t": T0 + 5000}) + "\n",
        encoding="utf-8",
    )
    return worker, browser


def test_it_joins_ink_to_the_nearest_voice_edges_and_summarises_both_sides(tmp_path, capsys):
    worker, browser = _files(tmp_path)
    out_json = tmp_path / "ink.json"
    module = _load()
    assert module.main(
        ["--worker", str(worker), "--browser", str(browser), "--json", str(out_json)]
    ) == 0
    result = json.loads(out_json.read_text(encoding="utf-8"))
    assert result["session"] == "abc"  # the latest session in the worker log
    worker_side = result["worker"]
    assert (worker_side["heard"], worker_side["runs"]) == (2, 2)  # one copy of each line
    assert worker_side["unheard"] == {"cut": 1} and worker_side["dropped"] == {"beat changed": 1}
    assert worker_side["queue_ms"] == {"n": 2, "min": 20, "p50": 20, "p95": 300, "max": 300}
    assert worker_side["hold_ms"] == {"n": 2, "min": 200, "p50": 200, "p95": 250, "max": 250}
    assert "save_ms" not in worker_side and worker_side["saves_queued"] == 2
    browser_side = result["browser"]
    assert (browser_side["arrived"], browser_side["committed"]) == (2, 3)
    assert (browser_side["voice_onsets"], browser_side["voice_offsets"]) == (3, 2)
    assert browser_side["wait_ms"] == {"n": 3, "min": 0, "p50": 10, "p95": 760, "max": 760}
    # Starts against the nearest onset: -60 (ink first), +210, and the caught-up +300.
    assert browser_side["start_minus_onset_ms"] == {
        "n": 3, "min": -60, "p50": 210, "p95": 300, "max": 300,
        "abs_p50": 210, "abs_p95": 300, "before": 1, "after": 2,
    }
    # Ends against the nearest offset: -460, -490, and the caught-up -700.
    assert browser_side["end_minus_offset_ms"]["min"] == -700
    assert browser_side["end_minus_offset_ms"]["p50"] == -490
    assert browser_side["end_minus_offset_ms"]["max"] == -460
    assert result["publish_to_arrive_ms"] == {"n": 2, "min": 10, "p50": 10, "p95": 10, "max": 10}
    text = capsys.readouterr().out
    assert text.startswith("session abc")
    assert "unheard: cut 1; dropped: beat changed 1" in text
    assert "ink start - nearest voice.onset (ms)" in text and "(before 1, after 2)" in text


def test_it_runs_isolated_and_picks_a_session_by_prefix(tmp_path):
    worker, browser = _files(tmp_path)
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--worker", str(worker), "--browser", str(browser),
         "--session", "zz"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    assert done.stdout.startswith("session zzz")
    assert "worker queue_ms (release -> publish)" in done.stdout and "n=1 p50=9000" in done.stdout
