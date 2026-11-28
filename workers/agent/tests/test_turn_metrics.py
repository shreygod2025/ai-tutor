"""One turn_metrics line per learner turn, measured from the brain lines the session logs."""

from __future__ import annotations

import logging

from tutor_agent import turn_metrics
from tutor_agent.lesson.brain_log import brain


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def at(self, seconds: float) -> None:
        self.now = 100.0 + seconds


def measured(script, session: str = "s1"):
    clock = Clock()
    lines: list[str] = []
    metrics = turn_metrics.TurnMetrics(session, clock=clock, write=lines.append)
    logger = logging.getLogger(turn_metrics.BRAIN_LOGGER)
    logger.addHandler(metrics)
    level = logger.level
    logger.setLevel(logging.INFO)
    try:
        script(clock, session)
        summary = metrics.close()
    finally:
        logger.removeHandler(metrics)
        logger.setLevel(level)
    return metrics, lines, summary


def state(session: str, name: str) -> None:
    brain("speech", session=session, what="state", state=name)


def test_a_reply_is_measured_from_the_learner_to_the_voice() -> None:
    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("learner_turn", session=s, spoken=True, chars=20)
        state(s, "thinking")
        clock.at(1.2)
        brain("llm", session=s, turn=4, phase="expression")
        clock.at(2.9)
        state(s, "speaking")
        clock.at(9)
        state(s, "listening")

    metrics, lines, summary = measured(script)
    assert lines[0] == (
        "turn_metrics session=s1 learner_turn=1 turn=4 outcome=reply decided_ms=1200 "
        "heard_ms=1700 queue_ms=0 save_ms=0 saves=0 pause_ack_ms=- silent=no superseded=no "
        "eot_ms=- stt_ms=- assess_ttft_ms=- assess_ms=- expr_ttft_ms=- released_ms=- "
        "voice_ttfb_ms=- voice_reopened=- first_audio_ms=2900"
    )
    assert summary["turns"] == 1 and summary["silent"] == 0 and summary["heard_p95_ms"] == 1700
    assert lines[-1].startswith("turn_metrics_summary session=s1 turns=1 silent=0")


def test_each_stage_of_a_graded_turns_voice_loop_is_measured() -> None:
    """The silence after a graded answer, stage by stage (4 Nov 2026): the end of the turn,
    the private assessment, the expression's first token, its first sentence released, the
    voice's first byte with whether its socket had to be opened first, and the first audio.
    The first sentence and the first byte count once a turn; a cut-short assessment never."""

    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("learner_turn", session=s, spoken=True, chars=40)
        brain("turn_ended", session=s, turn=6, eot=1.21, stt=0.0)
        state(s, "thinking")
        clock.at(0.3)
        brain("llm", session=s, turn=6, phase="assessment", chars=90, seconds=0.3,
              ttft=0.29, halted=True)  # cut by more of their words: it read nothing
        clock.at(1.43)
        brain("llm", session=s, turn=6, phase="assessment", chars=420, seconds=1.42,
              ttft=0.95, halted=False)
        brain("llm", session=s, turn=6, phase="expression", beat="grade")
        clock.at(2.6)
        brain("first_sentence", session=s, turn=6, ttft=0.99, seconds=1.16, repair=0)
        clock.at(2.9)
        brain("first_sentence", session=s, turn=6, ttft=0.5, seconds=0.6, repair=1)
        clock.at(3.3)
        brain("speech", session=s, what="first_byte", ttfb=0.52, reopened=False, quiet=0.4)
        brain("speech", session=s, what="first_byte", ttfb=2.2, reopened=True, quiet=40.0)
        clock.at(3.55)
        state(s, "speaking")
        clock.at(9)
        brain("learner_turn", session=s, spoken=True, chars=10)  # a reply; the voice re-opened
        clock.at(10)
        brain("first_sentence", session=s, turn=7, ttft=1.0, seconds=1.0, repair=0)
        brain("speech", session=s, what="first_byte", ttfb="2.29", reopened="yes", quiet="31")
        brain("speech", session=s, what="request_opened", ttfb="2.29", resent="yes", quiet="31")
        clock.at(12.5)
        state(s, "speaking")

    metrics, lines, summary = measured(script)
    assert lines[0].endswith(
        "eot_ms=1210 stt_ms=0 assess_ttft_ms=950 assess_ms=1420 expr_ttft_ms=990 "
        "released_ms=2600 voice_ttfb_ms=520 voice_reopened=no first_audio_ms=3550"
    )
    assert lines[1].endswith(
        "eot_ms=- stt_ms=- assess_ttft_ms=- assess_ms=- expr_ttft_ms=1000 released_ms=1000 "
        "voice_ttfb_ms=2290 voice_reopened=yes first_audio_ms=3500"
    )
    first, second = metrics.totals.turns
    assert first.graded and not second.graded
    assert summary["assess_p50_ms"] == 1420 and summary["assess_ttft_p95_ms"] == 950
    assert summary["eot_p50_ms"] == 1210 and summary["expr_ttft_p95_ms"] == 1000
    assert summary["released_p50_ms"] == 1000 and summary["released_p95_ms"] == 2600
    assert summary["voice_ttfb_p50_ms"] == 520 and summary["voice_ttfb_p95_ms"] == 2290
    assert summary["first_audio_p50_ms"] == 3500 and summary["first_audio_p95_ms"] == 3550
    assert summary["graded_first_audio_p50_ms"] == summary["graded_first_audio_p95_ms"] == 3550
    assert summary["voice_reopened"] == 1
    assert "voice_reopened=1" in lines[-1] and "graded_first_audio_p95_ms=3550" in lines[-1]


def test_every_request_that_opened_a_socket_is_counted_whoever_made_the_tutor_speak() -> None:
    """Live, 4 Nov 2026 (85492cd4): eight requests opened a socket before their sentence could
    go, every one of them for a line the tutor started on its own (the listening line, the
    next beat after a long reply), and the summary said 0, since it counted only the first
    sentence after a learner's turn. Every ``request_opened`` counts: before the first
    learner turn, a later sentence of a turn, and a beat between turns. The keeper's
    refreshes are counted beside them, the failed ones apart."""

    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("speech", session=s, what="request_opened", ttfb=0.6, resent=False, quiet=0.0)
        brain("speech", session=s, what="voice_refresh", why="quiet", quiet=20.0, age=21,
              seconds=1.5, ok=True)
        clock.at(30)
        brain("learner_turn", session=s, spoken=True, chars=20)
        brain("speech", session=s, what="first_byte", ttfb=0.4, reopened=False, quiet=3.0)
        brain("speech", session=s, what="request_opened", ttfb=1.9, resent=True, quiet=0.0)
        clock.at(32)
        state(s, "speaking")
        clock.at(90)
        brain("speech", session=s, what="voice_refresh", why="age", quiet=4.0, age=210,
              seconds=30.0, ok=False)
        brain("speech", session=s, what="first_byte", ttfb=2.3, reopened=True, quiet=58.0)
        brain("speech", session=s, what="request_opened", ttfb=2.3, resent=True, quiet=58.0)

    _metrics, lines, summary = measured(script)
    (turn,) = [line for line in lines if line.startswith("turn_metrics ")]
    assert "voice_ttfb_ms=400 voice_reopened=no" in turn  # the turn's own first sentence
    assert summary["voice_reopened"] == 3
    assert summary["voice_refreshes"] == 1 and summary["voice_refresh_failed"] == 1
    assert "voice_reopened=3 voice_refreshes=1 voice_refresh_failed=1" in lines[-1]


def test_a_replay_queued_behind_saves_is_late_and_the_saves_are_counted() -> None:
    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("learner_turn", session=s, spoken=True, chars=30)
        state(s, "thinking")
        clock.at(1)
        brain("llm", session=s, turn=7, phase="replay")
        state(s, "listening")  # the generation stepped aside; the words wait in the queue
        for n in range(6):
            clock.at(1 + 1.75 * (n + 1))
            brain("save", session=s, ms=1750, ok=True)
        brain("queue_wait", session=s, ms=10500)
        clock.at(11.6)
        state(s, "speaking")

    metrics, lines, summary = measured(script)
    turn = metrics.totals.turns[0]
    assert turn.outcome == "replay" and not turn.silent
    assert "heard_ms=10600" in lines[0] and "queue_ms=10500" in lines[0] and "saves=6" in lines[0]
    assert summary["replay_heard_max_ms"] == 10600 and summary["save_p95_ms"] == 1750


def test_a_turn_left_without_speech_or_a_wait_is_silent_and_a_wait_is_not() -> None:
    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("learner_turn", session=s, spoken=True, chars=5)  # "Hello": the node crashed
        state(s, "thinking")
        clock.at(2)
        state(s, "listening")
        clock.at(10)
        brain("learner_turn", session=s, spoken=True, chars=4)  # a fragment: a deliberate wait
        state(s, "thinking")
        brain("llm", session=s, turn=9, phase="wait")
        state(s, "listening")
        clock.at(12)
        brain("learner_turn", session=s, spoken=True, chars=40)  # spoke over the thinking
        state(s, "thinking")
        clock.at(12.5)
        brain("learner_turn", session=s, spoken=True, chars=12)

    metrics, lines, summary = measured(script)
    silent = [t.silent for t in metrics.totals.turns]
    superseded = [t.superseded for t in metrics.totals.turns]
    assert silent == [True, False, False, False]
    assert superseded == [False, False, True, True]
    assert "outcome=none" in lines[0] and "silent=yes" in lines[0]
    assert "outcome=wait" in lines[1] and "silent=no" in lines[1]
    assert summary["silent"] == 1


def test_a_turn_the_learner_took_the_floor_from_is_superseded_whatever_was_logged_first() -> None:
    """Live, 3 Nov 2026 (learner_turn=9): "Can you say that again?" typed, and their answer
    typed 0.7 s later. Its arrival interrupted the reply being made, so the floor's return
    was logged 1 ms before their next learner_turn: the turn was superseded, not silent. A
    reply that gave up with nothing said before they spoke is still silent."""

    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("learner_turn", session=s, spoken=True, chars=23)
        state(s, "thinking")
        clock.at(0.7)
        brain("student_action_received", session=s, kind="chat")  # their next typed line
        state(s, "listening")  # its arrival stopped the reply being made
        clock.at(0.701)
        brain("learner_turn", session=s, spoken=True, chars=102)
        state(s, "thinking")
        brain("speech", session=s, what="learner_speaking")  # they speak over it
        state(s, "listening")
        brain("learner_turn", session=s, spoken=True, chars=40)
        state(s, "thinking")
        clock.at(5)
        state(s, "listening")  # the reply gave up, nothing said
        clock.at(15)
        brain("speech", session=s, what="learner_speaking")  # "Hello? Are you there?"
        brain("learner_turn", session=s, spoken=True, chars=21)

    metrics, _lines, summary = measured(script)
    turns = metrics.totals.turns
    assert [t.superseded for t in turns] == [True, True, False, True]
    assert [t.silent for t in turns] == [False, False, True, False]
    assert summary["silent"] == 1


def test_a_pause_is_measured_from_its_arrival_to_its_handling() -> None:
    def script(clock: Clock, s: str) -> None:
        clock.at(0)
        brain("learner_turn", session=s, spoken=True, chars=10)
        clock.at(3)
        brain("student_action_received", session=s, kind="pause")
        clock.at(41.6)
        brain("student_action", session=s, kind="pause", paused=True)
        clock.at(50)
        brain("student_action_received", session=s, kind="resume")
        clock.at(50.2)
        brain("student_action", session=s, kind="resume", paused=True)

    metrics, lines, summary = measured(script)
    assert "pause_ack_ms=38600" in lines[0]
    assert summary["pause_acks"] == 2 and summary["pause_ack_max_ms"] == 38600


def test_another_sessions_lines_and_other_loggers_are_not_counted() -> None:
    def script(clock: Clock, s: str) -> None:
        brain("learner_turn", session="someone-else", spoken=True, chars=10)
        logging.getLogger("tutor-agent").info("brain event=learner_turn session=s1")
        brain("learner_turn", session=s, spoken=True, chars=10)

    metrics, _lines, summary = measured(script)
    assert summary["turns"] == 1


def test_the_open_turn_measures_ride_on_the_journal() -> None:
    clock = Clock()
    metrics = turn_metrics.TurnMetrics("s1", clock=clock, write=lambda _line: None)
    assert metrics.current() is None
    metrics.observe("learner_turn", {"session": "s1"})
    clock.at(0.5)
    metrics.observe("llm", {"session": "s1", "phase": "expression", "turn": 2})
    clock.at(2.0)
    metrics.observe("speech", {"session": "s1", "what": "state", "state": "speaking"})
    metrics.observe("save", {"session": "s1", "ms": 1800})
    assert metrics.current() == {
        "queueWait": 0, "save": 1800, "decided": 500, "decidedToHeard": 1500,
    }


def test_attach_and_detach_log_the_summary_once(caplog) -> None:
    caplog.set_level(logging.INFO, logger="tutor-agent")
    metrics = turn_metrics.attach("s9")
    try:
        brain("learner_turn", session="s9", spoken=True, chars=3)
    finally:
        summary = turn_metrics.detach(metrics)
    assert summary is not None and summary["turns"] == 1
    assert turn_metrics.detach(metrics)["turns"] == 1
    assert sum(r.getMessage().startswith("turn_metrics_summary") for r in caplog.records) == 1
    assert sum(r.getMessage().startswith("turn_metrics ") for r in caplog.records) == 1


def test_the_carried_fields_stay_out_of_livekits_json_and_pickle(caplog) -> None:
    """LiveKit's JSON formatter prints every record attribute without a leading underscore,
    and a job process pickles each record to forward it: the measured fields are neither
    printed twice nor able to break the forwarding."""
    import pickle

    from tutor_agent.lesson.brain_log import RECORD_ATTRIBUTE

    caplog.set_level(logging.INFO, logger=turn_metrics.BRAIN_LOGGER)
    brain("learner_turn", session="s1", said="x" * 900, beat=object(), chars=900)
    (record,) = [r for r in caplog.records if "event=learner_turn" in r.getMessage()]
    assert RECORD_ATTRIBUTE.startswith("_")
    event, fields = getattr(record, RECORD_ATTRIBUTE)
    assert event == "learner_turn" and fields["chars"] == 900 and isinstance(fields["beat"], str)
    assert pickle.loads(pickle.dumps(record)).getMessage() == record.getMessage()


def test_a_wait_the_speaking_model_read_is_deliberate_not_silent() -> None:
    """On a turn with no private assessment the speaking model's INTENT more is read in the
    stream: the generation started, nothing was said, and the engine logged its wait."""
    def script(clock: Clock, s: str) -> None:
        brain("learner_turn", session=s, spoken=True, chars=12)
        state(s, "thinking")
        clock.at(1.0)
        brain("llm", session=s, turn=3, phase="expression")
        clock.at(2.0)
        brain("wait", session=s, turn=3, intent="more")
        state(s, "listening")
        clock.at(6.0)
        brain("learner_turn", session=s, spoken=True, chars=20)

    metrics, lines, _summary = measured(script)
    assert metrics.totals.turns[0].outcome == "wait" and not metrics.totals.turns[0].silent
    assert "outcome=wait" in lines[0] and "silent=no" in lines[0]
