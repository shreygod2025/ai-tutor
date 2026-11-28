"""scripts/brain-trace.py rebuilds the board ledger and the speech timeline from a log."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "brain-trace.py"

B = "INFO:tutor-agent.brain:brain "
LOG = "\n".join(
    [
        "INFO:tutor-agent:official LiveKit AgentSession started room=r session=abc",
        B + 'event=begin session=abc turn=1 kind=teach segment=s1 heading="Articles"',
        B + "event=board_tool session=abc turn=1 beat=teach segment=s1 t=0.3 op=heading step=s1 "
        'title="Articles" written=yes y=40 lines=1 height=70',
        B + "event=board_tool session=abc turn=1 beat=teach segment=s1 t=1.0 op=write step=s1 "
        'role=note text="A before a consonant sound." written=yes words=5 beside=no col=1 '
        "lines=1 y=110 marks=0",
        B + "event=draw session=abc turn=1 id=k1 kind=note whole=no "
        'text="A before a consonant sound."',
        B + 'event=board_said session=abc token=k1 text="We use a before a consonant sound."',
        B + "event=board_tool session=abc turn=1 beat=teach segment=s1 t=2.0 op=write step=s1 "
        'role=note text="A before a consonant sound." written=no reason="already on the board" '
        "y=180",
        B + "event=board_tool session=abc turn=2 beat=teach segment=s2 t=9.0 op=heading step=s2 "
        'title="The" written=yes y=180 lines=1 height=70',
        B + "event=speech session=abc turn=1 t=0.2 what=created handle=h1 source=generate_reply",
        B + 'event=speech session=abc turn=1 t=0.4 what=started seg=1 first="We use a before"',
        B + 'event=speech session=abc turn=1 t=3.0 what=barge_in heard="no wait" final=yes '
        "trigger=transcript agent_state=listening",
        B + "event=speech session=abc turn=1 t=3.0 what=interrupted seg=1 chars=90 frames=20 "
        "audio_s=2.5",
        '{"message": "brain event=board_tool session=zzz turn=1 t=0.1 op=heading step=x '
        'title=\\"Other session\\" written=yes y=40"}',
        "",
    ]
)


def _load():
    spec = importlib.util.spec_from_file_location("brain_trace", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["brain_trace"] = module
    spec.loader.exec_module(module)
    return module


def test_board_view_rebuilds_the_ledger_for_one_session(tmp_path, capsys):
    log = tmp_path / "worker.log"
    log.write_text(LOG, encoding="utf-8")
    module = _load()
    assert module.main([str(log), "--session", "abc", "--board"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Board ledger abc")
    assert '[t=0.3s turn 1 teach seg=s1 step=s1 y=40] **heading** "Articles"' in out
    assert (
        '**note** "A before a consonant sound." col 1 `[[k1]]`'
        ' -- said: "We use a before a consonant sound."'
    ) in out
    assert '**REFUSED note** (already on the board) "A before a consonant sound."' in out
    assert "Headings with nothing under them: 1" in out and '- turn 2: "The"' in out
    assert "Other session" not in out


def test_speech_view_lists_segments_with_their_stop_reason(tmp_path, capsys):
    log = tmp_path / "worker.log"
    log.write_text(LOG, encoding="utf-8")
    module = _load()
    assert module.main([str(log), "--speech"]) == 0
    out = capsys.readouterr().out
    # Without --session the latest session is chosen: zzz has no speech lines.
    assert out.startswith("# Speech zzz") and "no speech segments" in out
    assert module.main([str(log), "--session", "abc", "--speech"]) == 0
    out = capsys.readouterr().out
    assert (
        'seg 1 [t=0.4s turn 1 chars=90 audio=2.5s] [generate_reply] "We use a before"'
        ' -> INTERRUPTED <- barge-in (transcript) heard "no wait"'
    ) in out
    assert "Stops: INTERRUPTED 1" in out


def test_timeline_view_still_groups_by_beat(tmp_path, capsys):
    log = tmp_path / "worker.log"
    log.write_text(LOG, encoding="utf-8")
    module = _load()
    assert module.main([str(log), "--session", "abc", "--event", "board_tool"]) == 0
    out = capsys.readouterr().out
    assert "session abc: 4 brain lines" in out and "== beat 1" in out and "== beat 2" in out
