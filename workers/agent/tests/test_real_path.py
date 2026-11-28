"""The real session, offline (``eval/tutor_lab/realpath.py``): ``run_livekit_agent_session``
with its ``LiveLesson``, ``llm_node`` and private assessment path, driven by a fake LiveKit
session on a virtual clock, a scripted model and production's I/O latency (a checkpoint save
takes 1.75 s). Ordering defects reproduce here without a network.

The replay, Hello and pause tests hold the 2 Nov production failures (a replay heard 18.8 s
late behind saves, a superseded replay said, an ``AttributeError`` leaving a silent turn, a
pause handled 38.6 s late) to the SLO.
"""

from __future__ import annotations

import pytest
from eval.tutor_lab.realpath import (
    Latency,
    Piece,
    Step,
    leave,
    pause,
    resume,
    run_realpath,
    say,
    say_in_pieces,
    wait,
)

from support import _target, blueprint, plan_of
from tutor_agent.config import PROVIDERS
from tutor_agent.lesson.live import PRESENCE_LISTENING, PRESENCE_QUIET_S
from tutor_agent.limits import LESSON, MATERIALS, SLO
from tutor_agent.tutor_language import support_message

#: The opening answer, then an answer to the first step's question: the lesson is then on a
#: question the private assessor reads.
TO_A_QUESTION = [
    say("I have tried it twice. Fluency is my problem."),
    say("A steady pace, I think."),
]
AGAIN = {"intent": "again", "verdict": "uncertain", "reason": "non_answer", "evidence": ""}
#: The private assessor's reading of words that are a remark, not an answer.
REMARK = {"intent": "chat", "verdict": "uncertain", "reason": "non_answer", "evidence": ""}
PRESENCE = {"intent": "presence", "verdict": "uncertain", "reason": "non_answer", "evidence": ""}
#: The owner's answer on 4 Nov 2026 (30b8ffda), as the recogniser closed it, with the timing
#: production measured: each piece's length, the pause after it and when its final landed
#: after the voice stopped (Sarvam's audio positions 267.85-272.70, 272.95-287.45,
#: 288.30-293.90; finals 0.44 s, 0.99 s and 0.89 s after Silero's end of speech).
OWNERS_ANSWER = (
    Piece("Um, so reading labels means like, you know, you just read whatever it is one by "
          "one.", seconds=4.85, pause=0.25, final_lag=0.44),
    Piece("it it can be just a list of words or and there there won't be possible any "
          "correlation between what you're saying. Whereas describing main features include "
          "like you know we have to particularly select the main features.",
          seconds=14.5, pause=0.77, final_lag=0.99),
    Piece("give the correlation between them and give a very like you know formatted "
          "description.", seconds=5.6, final_lag=0.89),
)
WHOLE = " ".join(piece.text for piece in OWNERS_ANSWER)
#: Production's assessor read the last piece, given alone, as a remark.
READ_ALONE = {OWNERS_ANSWER[2].text: REMARK}
PRESENCE_LINES = {
    support_message(kind, "en") for kind in ("presence", "presence_board", "presence_more")
}


def test_the_harness_runs_the_real_session_and_every_turn_is_heard() -> None:
    run = run_realpath(blueprint(), [*TO_A_QUESTION, say("Because restarts break the flow.")])
    assert run.crashes == []
    assert [p for p in run.problems if "Traceback" in p] == []
    # The greeting, then the tutor's turns, each audible: every learner turn is answered,
    # and each teaching move of a target is its own turn, the next said once it is heard.
    sources = [s.source for s in run.speeches]
    assert sources[0] == "say" and set(sources[1:]) == {"reply"}
    assert len(sources) - 1 >= len(run.learner_turns)
    assert all(s.audible is not None for s in run.speeches)
    assert len(run.learner_turns) == 3
    assert run.metrics["turns"] == 3 and run.silent_turns == 0 and run.stale_spoken == []
    # Production's latency is in it: every save took 1.75 s, and no lesson work waited for one.
    assert run.saves and all(round(end - start, 2) == 1.75 for start, end in run.saves)
    assert (run.metrics["queue_wait_max_ms"] or 0) < 1750


def test_the_virtual_clock_makes_a_run_repeatable() -> None:
    first = run_realpath(blueprint(), TO_A_QUESTION, settle=5)
    second = run_realpath(blueprint(), TO_A_QUESTION, settle=5)
    assert [(s.text, s.audible) for s in first.speeches] == [
        (s.text, s.audible) for s in second.speeches
    ]
    assert first.metrics == second.metrics


def test_the_journal_holds_every_turn_whole_with_the_answer_in_the_learners_turn() -> None:
    long_answer = "Because the pauses between thought groups let the listener follow. " * 12
    run = run_realpath(blueprint(), [*TO_A_QUESTION, say(long_answer.strip())])
    rows = run.journal
    learner = [row for row in rows if row["role"] == "learner"]
    assert [row["text"] for row in learner] == [
        "I have tried it twice. Fluency is my problem.",
        "A steady pace, I think.",
        long_answer.strip(),
    ]
    assert all(row["kind"] == "said" and row["spoken"] for row in learner)
    for row in learner:
        answer = next(
            r for r in rows if r["turnId"] == row["turnId"] and r["role"] == "tutor"
        )
        assert answer["seq"] == row["seq"] + 1 and answer["kind"] == "generated"
        assert answer["heard"] and answer["text"].startswith("That is the idea")
        assert "decidedToHeard" in answer["latencyMs"]
    assert rows[0]["role"] == "tutor" and rows[0]["kind"] == "scripted"  # the greeting


def test_the_lab_gates_are_the_slo() -> None:
    run = run_realpath(blueprint(), TO_A_QUESTION, settle=5)
    gates = run.gates()
    assert gates["silentTurns"]["limit"] == SLO["maxSilentTurns"]
    assert gates["staleSpoken"]["limit"] == SLO["maxStaleSpoken"]
    assert gates["replayHeardMs"]["limit"] == SLO["replayHeardP95Ms"]
    assert gates["pauseAckMs"]["limit"] == SLO["pauseAckP95Ms"]
    assert run.passed


def test_a_replay_decided_while_saves_are_in_flight_is_heard_within_the_slo() -> None:
    run = run_realpath(
        blueprint(), [*TO_A_QUESTION, say("Sorry, can you say that again?", assessment=AGAIN)]
    )
    (decided, _fields), = [(t, f) for t, f in run.events("llm") if f.get("phase") == "replay"]
    assert any(start <= decided < end for start, end in run.saves), "a save was in flight"
    (heard_ms,) = run.replay_heard_ms
    assert heard_ms <= SLO["replayHeardP95Ms"], f"the replay was heard {heard_ms:.0f} ms late"


def test_a_replay_the_learner_has_moved_past_is_never_said() -> None:
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION,
        say("Sorry, can you say that again?", assessment=AGAIN),
        say("Oh, I see. Restarts break the rhythm.", when="now", after=3.0),
    ])
    assert run.stale_spoken == [], [s.text for s in run.stale_spoken]


def test_hello_on_an_open_question_is_answered_and_nothing_crashes() -> None:
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION,
        say("Hello", assessment={**AGAIN, "navigationTarget": "question"}),
        say("Hello? Are you there?", after=8.0),
    ], settle=10)
    assert [c.error for c in run.crashes] == []
    assert run.silent_turns == 0


def test_a_pause_is_processed_within_the_control_deadline() -> None:
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION,
        pause(when="speaking", after=1.0),
        resume(when="now", after=6.0),
    ], settle=15)
    (ack_ms,) = run.pause_ack_ms
    assert ack_ms <= SLO["pauseAckP95Ms"], f"the pause was processed {ack_ms:.0f} ms late"


def test_with_saves_as_fast_as_the_model_the_same_replay_is_on_time() -> None:
    """The control for the replay test above, which runs at production's 1.75 s saves: with
    saves at 50 ms the same replay is heard inside the SLO too, so what that test holds is
    the session's ordering, not the harness's timing."""
    run = run_realpath(
        blueprint(),
        [*TO_A_QUESTION, say("Sorry, can you say that again?", assessment=AGAIN)],
        latency=Latency(checkpoint_save=0.05),
    )
    (heard_ms,) = run.replay_heard_ms
    assert heard_ms <= SLO["replayHeardP95Ms"]
    assert run.passed


def test_checkpoint_saves_with_usage_ticking_all_session_are_one_per_minimum_interval() -> None:
    """Live, 3 Nov 2026: about 80 saves a minute per session, idle or not (1617 in 19:44),
    one for every usage update the streaming speech-to-text reports. A background change is
    written at most once per ``minIntervalSeconds``; turns still save at once."""
    interval = float(MATERIALS["checkpoint"]["minIntervalSeconds"])
    run = run_realpath(
        blueprint(), [*TO_A_QUESTION, say("Because restarts break the flow.")],
        latency=Latency(checkpoint_save=0.4, stream_usage_every=0.75), settle=240,
    )
    assert run.passed
    # Idle once the last thing said has ended: the v2 lesson goes on teaching after the
    # learner's last words (each move its own turn) until it leaves them a question.
    last_said = max(s.ended or s.audible or s.decided for s in run.speeches)
    idle_from = max(max(run.learner_turns), last_said) + 30  # only usage ticks now
    # Until the session closes: its end is written at once, as a turn's boundary is.
    idle_until = next(
        t for t, f in run.events("speech") if f.get("what") == "session_close"
    )
    idle = [began for began, _ended in run.saves if idle_from <= began < idle_until]
    minutes = (idle_until - idle_from) / 60
    assert minutes > 1
    assert len(idle) <= minutes * 60 / interval + 1, f"{len(idle)} saves in {minutes:.1f} min"
    per_minute = len(run.saves) / ((idle_until - run.saves[0][0]) / 60)
    assert per_minute <= 60 / interval + 6, f"{per_minute:.0f} saves a minute"


def _after_answer(run, spoken_from: float) -> list[str]:
    return [s.text for s in run.speeches if s.audible is not None and s.audible > spoken_from]


def test_an_answer_in_three_pieces_with_short_pauses_is_one_turn_assessed_whole() -> None:
    """Live, 4 Nov 2026 (30b8ffda): LiveKit ended the turn 0.55 s after Silero heard the
    voice stop, before Sarvam's final for the 14.5 s piece had landed; each piece became its
    own turn, each was assessed alone, and the last, read as a remark, was met with "I'm
    here. Take your time; the question is on the board." The lesson's turn detector holds
    the turn while words it heard are still owed, and the pause in an open answer is held
    for ``answerDelaySeconds``: one turn, one assessment of the whole answer, feedback."""
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION, say_in_pieces(*OWNERS_ANSWER, readings=READ_ALONE),
    ], settle=20)
    assert run.crashes == [] and [p for p in run.problems if "Traceback" in p] == []
    ended = [text for _at, text in run.turns_ended]
    assert ended[-1] == WHOLE and len(ended) == len(TO_A_QUESTION) + 1
    assert run.assessed[-1] == WHOLE and OWNERS_ANSWER[2].text not in run.assessed
    assert [f["answer"] for _t, f in run.events("assess_request")][-1] == WHOLE
    said = _after_answer(run, run.turns_ended[-1][0])
    assert said and not PRESENCE_LINES & set(said), said
    assert not [f for _t, f in run.events("presence")]
    # The holds that made it one turn, as the brain lines say them.
    held = [f.get("held") for _t, f in run.events("end_of_turn")]
    assert "words_owed" in held
    assert run.passed


def test_pieces_whose_turns_end_before_the_reply_is_made_are_still_one_answer() -> None:
    """The same answer with pauses longer than any hold: each piece ends a turn, and the
    next piece cuts the reply before its assessment returns. The pieces are one answer:
    each assessment is given everything said so far, only the last returns a verdict, on
    the whole, and the learner hears feedback, never the presence line."""
    hold = float(LESSON["turns"]["answerDelaySeconds"])
    pieces = tuple(
        Piece(piece.text, seconds=piece.seconds, pause=hold + 0.4 if piece.pause else 0.0,
              final_lag=0.3)
        for piece in OWNERS_ANSWER
    )
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION, say_in_pieces(*pieces, readings=READ_ALONE),
    ], settle=20)
    assert run.crashes == []
    ended = [text for _at, text in run.turns_ended][len(TO_A_QUESTION):]
    assert ended == [piece.text for piece in pieces]  # three turns, as LiveKit ended them
    began = run.turns_ended[len(TO_A_QUESTION)][0]
    requests = [f["answer"] for t, f in run.events("assess_request") if t >= began]
    assert requests == [
        pieces[0].text, f"{pieces[0].text} {pieces[1].text}", WHOLE,
    ]
    # The first two readings were cut before they returned: one verdict, on the whole.
    verdicts = [f for t, f in run.events("assess") if t >= began]
    assert len(verdicts) == 1 and verdicts[0]["intent"] == "answer"
    said = _after_answer(run, run.turns_ended[-1][0])
    assert said and not PRESENCE_LINES & set(said), said


def test_hello_on_an_open_question_still_gets_the_presence_line() -> None:
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION, say("Hello? Are you there?", assessment=PRESENCE),
    ], settle=10)
    assert run.crashes == []
    said = _after_answer(run, run.turns_ended[-1][0])
    assert said and said[0] in PRESENCE_LINES
    assert [f["what"] for _t, f in run.events("presence")][:1] in (
        ["presence"], ["presence_board"],
    )


def test_a_pause_in_an_open_answer_is_held_longer_and_only_there() -> None:
    """The endpointing is the lesson's: ``answerDelaySeconds`` while a question is open and
    the floor is the learner's, ``minDelaySeconds`` otherwise. A one-piece answer ends that
    long after the voice stops, once its final has landed."""
    hold = float(LESSON["turns"]["answerDelaySeconds"])
    one = Piece("A steady pace, so the listener follows.", seconds=2.0, final_lag=0.3)
    run = run_realpath(blueprint(), [*TO_A_QUESTION, say_in_pieces(one)], settle=10)
    changes = [delays["min_delay"] for _at, delays in run.endpointing_changes]
    assert hold in changes
    ((ended_at, text),) = run.turns_ended[-1:]
    assert text == one.text
    started = max(t for t, f in run.events("speech") if f.get("what") == "learner_speaking")
    assert round(ended_at - (started + one.seconds), 2) == hold


def test_the_record_is_posted_promptly_when_the_learner_leaves_however_slow_the_close() -> None:
    """Live, 3 Nov 2026 (0440158): the learner left at 10:38:33.0 and the session's record
    went out at 10:38:55: LiveKit closes the AgentSession (its providers' sockets) before it
    runs any shutdown callback, and that close took 22 s. The lesson's end (the last save,
    the record, the journal) does not wait for it."""
    run = run_realpath(
        blueprint(), [*TO_A_QUESTION, leave(when="floor", after=2.0)],
        latency=Latency(checkpoint_save=0.4, session_close=20.0), settle=40,
    )
    ((ended, fields),) = run.events("lesson_end")
    assert fields["cause"] == "student"
    (posted,) = run.records
    assert posted - ended <= 3.0, f"the record went out {posted - ended:.1f} s after the leave"


# -- the teaching redesign's runtime (REDESIGN 3.5, 3.9, 4.1, 6.5) ---------------------------
#
# The scenarios are played on the plan each names (lane A's Read Aloud v3 fixture) by the
# real engine; the scripted model answers the engine's own private cards.


def _scenario(name: str, *, latency: Latency | None = None, **changes):
    """A real-path scenario as the command line plays it, on the plan it names."""
    from eval.tutor_lab.common import SCENARIOS, load_blueprint
    from eval.tutor_lab.realpath import load_scenario, scenario_options, scenario_plan

    path = SCENARIOS / "realpath" / f"{name}.json"
    steps, timing, settle = load_scenario(path)
    options = {**scenario_options(path), **changes}
    plan = load_blueprint(scenario_plan(path))
    return run_realpath(plan, steps, latency=latency or timing, settle=settle, **options)


def _clean(run) -> None:
    assert run.crashes == [] and [p for p in run.problems if "Traceback" in p] == []
    assert run.passed, run.gates()


def _credited(run) -> list[tuple[float, int, tuple]]:
    return [entry for entry in run.credited if entry[2]]


def test_a_check_spoken_over_before_its_question_is_asked_again_and_only_then_assessed() -> None:
    run = _scenario("check-asked-again")
    _clean(run)
    cut = next(s for s in run.speeches if s.interrupted and "[[ask]]" in s.text)
    assert "?" not in cut.heard  # the question was never heard
    after = [s for s in run.speeches if s.audible is not None and s.created > cut.created]
    assert "?" in after[0].heard  # the reply to their words asks it again
    # The check opened only once that reply was heard, and their answer to it is assessed.
    opened = [t for t, _f in run.events("check_opened")]
    assert opened and min(opened) > cut.created
    assert [f["answer"] for _t, f in run.events("assess_request")][1:] == [
        "A steady pace, I think.",
    ]


def test_the_opening_answer_is_read_privately_once_before_the_place_turn() -> None:
    run = _scenario("place-reading")
    _clean(run)
    assert [kind for _at, kind in run.calls][:2] == ["reading", "expression"]
    assert [kind for _at, kind in run.calls].count("reading") == 1
    (claim,) = _credited(run)
    assert [credit.kind for credit in claim[2]] == ["claimed"] and claim[1] == 1
    loops = run.voice_loop()
    assert loops[0]["kind"] == "place" and loops[0]["serial"] == 2
    assert all(loop["kind"] != "place" for loop in loops[1:])
    (read,) = [f for _t, f in run.events("llm") if f.get("phase") == "reading"]
    assert read["halted"] is False


def test_the_opening_reading_halts_when_the_learner_speaks_again() -> None:
    from eval.tutor_lab.common import SCENARIOS, load_blueprint
    from eval.tutor_lab.realpath import scenario_plan

    plan = load_blueprint(scenario_plan(SCENARIOS / "realpath" / "place-reading.json"))
    more = Piece("And I rush the long words.", seconds=1.5, final_lag=0.3)
    run = run_realpath(plan, [
        say("I have tried it twice. Fluency is my problem."),
        say_in_pieces(more, when="now", after=0.3),
        # Their turn ends after its last word's final: the floor is looked for after that.
        wait(1.0),
        say("A steady pace, I think."),
    ], credits={"reading": "claimed"}, settle=20)
    _clean(run)
    readings = [f for _t, f in run.events("llm") if f.get("phase") == "reading"]
    assert readings[0]["halted"] is True and readings[0].get("cancelled") is True
    assert readings[-1]["halted"] is False
    assert [kind for _at, kind in run.calls].count("reading") == 2
    # Only the reading that went on was accepted: one claim, credited once.
    assert len(_credited(run)) == 1


def test_an_evidence_reading_back_after_the_learners_next_turn_still_credits_once() -> None:
    run = _scenario("evidence-after-next-turn")
    _clean(run)
    started = [int(f["turn_id"]) for _t, f in run.events("evidence_started")]
    credited = [turn_id for _at, turn_id, _credits in _credited(run)]
    assert started and credited == started and len(set(credited)) == len(credited)
    report = run.latency_report()["evidence"]
    assert report["reads"] == len(started) and report["afterTheNextTurn"] == len(started)


def test_the_evidence_reader_holds_nothing_whatever_it_takes() -> None:
    """The same scenario with a reader that answers at once: every voice loop is the same,
    so the reader is never in front of what the learner hears."""
    from eval.tutor_lab.realpath import Latency as Timing

    slow = _scenario("evidence-after-next-turn")
    fast = _scenario("evidence-after-next-turn", latency=Timing(evidence_first_token=0.1))
    assert [loop["ms"] for loop in slow.voice_loop()] == [
        loop["ms"] for loop in fast.voice_loop()
    ]
    assert all(loop["serial"] == 1 for loop in fast.voice_loop() if loop["kind"] == "reply")


def test_the_guard_cuts_an_invented_time_order_and_quotation_and_the_cut_question_is_asked_again(
) -> None:
    run = _scenario("fidelity-guard")
    _clean(run)
    heard = " ".join(s.heard for s in run.speeches)
    assert "35 seconds" not in heard and "third scoring" not in heard
    assert "weather" not in heard
    assert "Keep the reading steady and even." in heard  # the rest of the turn was heard
    assert [f["kind"] for _t, f in run.events("fidelity_cut")] == ["number", "ordinal", "quote"]
    (repair,) = run.events("ask_repair")
    assert repair[1]["repair"] == "ask"
    assert any(f.get("kind") == "ask" for _t, f in run.events("begin"))
    assert [f["answer"] for _t, f in run.events("assess_request")][1] == "A steady pace, I think."
    guard = run.latency_report()["fidelityGuard"]
    assert guard["cut"] == 3 and guard["sentences"] > 3 and guard["maxMsPerSentence"] > 0


def test_the_voice_loop_is_measured_against_the_slo_by_turn_kind() -> None:
    """REDESIGN 3.9: a reply is one serial model call, a graded answer two (the private
    assessment, then the expression), the opening's answer two (its private reading, then
    the expression), and every loop is held up to ``LIMITS.slo.voiceLoopP95Ms`` in the
    report; graded turns do not meet it (debt 58), so it is reported, never gated."""
    run = _scenario("evidence-after-next-turn")
    report = run.latency_report()["voiceLoop"]
    assert report["limitMs"] == SLO["voiceLoopP95Ms"]
    assert {kind: row["serialCalls"] for kind, row in report["byKind"].items()} == {
        "place": 2, "reply": 1, "graded": 2,
    }
    assert report["byKind"]["graded"]["p95Ms"] > report["byKind"]["reply"]["p95Ms"]
    assert run.report()["latency"]["voiceLoop"] == report and run.passed


# -- the voice after a long quiet, however the tutor came to speak (4 Nov 2026) ----------------

#: The voice as the latency study of 4 Nov 2026 measured it from production's region
#: (us-west2 to Rumik): a sentence audible 0.83 s after it is sent (the greeting, sent whole),
#: a socket opened in 1.5 s and closed by Rumik after 25 s of quiet; the models at the study's
#: calibration (a first token in about 0.9 s, then about 150 tokens a second).
MEASURED = Latency(
    voice_first_audio=0.83, voice_open=1.5, voice_idle_close=25.0,
    model_first_token=0.9, model_chunk=0.009,
)
#: How long the voice's pooled socket may be idle before its keeper replaces it.
IDLE_REFRESH = PROVIDERS["speechOut"]["idleRefreshSeconds"]
LISTENING = support_message(PRESENCE_LISTENING, "en")
#: A teaching turn of about 75 s, as the long replies of 4 Nov were: its synthesis is over
#: in seconds, and the socket is quiet for the rest of its playing before the next beat.
LONG_REPLY = "TONE: calm\n" + " ".join(f"<speech>{sentence}</speech>" for sentence in (
    "That is the idea of this part, put plainly, and it matters more than it first seems.",
    "When you read aloud, the listener only has your voice to follow, so every pause you make "
    "tells them where one idea ends and the next one begins.",
    "A steady pace keeps them with you, and a rushed one leaves them behind.",
    "Think of each thought group as a small parcel of meaning that you hand over whole.",
    "If you break a parcel in the middle, the listener has to guess what belongs together.",
    "So before you start, glance at the sentence and find where its natural breaks are.",
    "Commas often mark them, but so do the joins between a subject and what it does.",
    "Then read each group in one breath, and let a short pause sit between the groups.",
    "A longer pause belongs at the end of a sentence, where a whole thought is complete.",
    "Practise this on a short paragraph first, and listen to how it sounds when you replay it.",
    "You will notice that the steadier version is easier to follow, even when it is slower.",
    "What do you think matters most here?",
))


@pytest.fixture
def no_keeper(monkeypatch):
    """The voice without its keeper: the control, the voice as it was before it kept its
    socket fresh (and before the per-turn refresh it replaces)."""
    from tutor_agent.plugins import rumik_tts

    monkeypatch.setattr(rumik_tts.TTS, "_start_keeping", lambda _self: None)


def _utterances(run):
    """Every utterance the learner heard, with its first sentence's ``first_byte`` line."""
    first_bytes = [(t, f) for t, f in run.events("speech") if f.get("what") == "first_byte"]
    heard = []
    for speech in run.speeches:
        if speech.audible is None:
            continue
        line = next(f for t, f in first_bytes if t == pytest.approx(speech.audible))
        heard.append((speech, line))
    return heard


def _answer_heard():
    """The owner's three-piece answer of 4 Nov (about 26 s of speech after the question),
    at the measured voice timings: the run, the graded turn and when its answer ended."""
    run = run_realpath(blueprint(), [
        *TO_A_QUESTION, say_in_pieces(*OWNERS_ANSWER, readings=READ_ALONE),
    ], latency=MEASURED, settle=20)
    ended_at = run.turns_ended[-1][0]
    (graded,) = [turn for turn in run.turns if turn.started >= ended_at and turn.graded]
    return run, graded, ended_at


def test_without_the_keeper_the_feedback_after_a_long_answer_opens_a_socket_first(
    no_keeper,
) -> None:
    """The control, as production met it (30b8ffda turn 7): the feedback's first sentence is
    sent on the socket Rumik closed while the learner answered, sent again on one it opens,
    and is heard about 1.5 s later."""
    run, graded, _ended = _answer_heard()
    assert graded.voice_reopened is True
    assert graded.voice_ttfb == pytest.approx(MEASURED.voice_open + MEASURED.voice_first_audio)
    assert run.sent_on_closed >= 1 and run.metrics["voice_reopened"] >= 1
    assert any("rumik sentence sent again" in problem for problem in run.problems)


def test_the_feedback_after_a_long_answer_finds_the_voices_socket_open() -> None:
    """Latency step 1: 37% of graded turns sent their first sentence on the socket Rumik had
    closed during the learner's answer, and again on one they opened first. The voice's keeper
    replaces the socket while the learner speaks, before Rumik closes it: the feedback's first
    sentence goes once, on an open socket, and is heard ``voice_open`` sooner than the
    control."""
    run, graded, ended_at = _answer_heard()
    assert run.crashes == [] and run.passed
    refreshed = [f for _t, f in run.events("speech") if f.get("what") == "voice_refresh"]
    assert refreshed and all(f["ok"] for f in refreshed)
    assert all(f["quiet"] < MEASURED.voice_idle_close for f in refreshed)  # before Rumik's close
    assert graded.voice_reopened is False
    assert graded.voice_ttfb == pytest.approx(MEASURED.voice_first_audio)
    assert run.sent_on_closed == 0 and run.metrics["voice_reopened"] == 0
    assert not any("rumik sentence sent again" in problem for problem in run.problems)
    # The stages the turn metrics measured on it, in order.
    stages = graded.stages()
    assert stages["eot"] == pytest.approx(LESSON["turns"]["answerDelaySeconds"] * 1000)
    assert 0 < stages["assess"] < stages["released"] < stages["first_audio"]


def test_the_feedback_after_a_long_answer_is_heard_a_socket_opening_sooner(monkeypatch) -> None:
    from tutor_agent.plugins import rumik_tts

    _run, fixed, _ended = _answer_heard()
    monkeypatch.setattr(rumik_tts.TTS, "_start_keeping", lambda _self: None)
    _run, control, _ended = _answer_heard()
    saved = control.stages()["first_audio"] - fixed.stages()["first_audio"]
    assert saved == pytest.approx(MEASURED.voice_open * 1000, abs=1)


#: The learner stays quiet on an open question until the tutor says it is listening, then
#: answers after more than 30 s of quiet.
QUIET_ON_A_QUESTION = [
    *TO_A_QUESTION,
    Step("wait", when="floor", after=PRESENCE_QUIET_S + 6.0),
    say("Restarts break the flow, so I keep a steady pace.", after=32.0),
]


def test_without_the_keeper_the_listening_line_after_a_quiet_opens_a_socket_first(
    no_keeper,
) -> None:
    """The control, as the live session of 4 Nov 2026 met it (85492cd4: 5 of 5): the tutor
    says on its own that it is listening, after ``presenceQuietSeconds`` on an open question,
    and the line is sent on the socket Rumik has closed by then, sent again on one it opens."""
    run = run_realpath(blueprint(), QUIET_ON_A_QUESTION, latency=MEASURED, settle=10)
    lines = [line for speech, line in _utterances(run) if speech.text == LISTENING]
    assert lines and all(line["reopened"] is True for line in lines)
    assert all(
        line["ttfb"] == pytest.approx(MEASURED.voice_open + MEASURED.voice_first_audio)
        for line in lines
    )
    assert run.sent_on_closed >= len(lines)


def test_the_listening_line_and_the_answer_after_a_long_quiet_find_the_voices_socket_open(
) -> None:
    """Whoever makes the tutor speak after a quiet, its first sentence finds an open socket:
    the listening line the tutor says on its own, and the reply to an answer given after
    another 32 s of quiet. Nothing is sent on a closed socket and no request opens one."""
    run = run_realpath(blueprint(), QUIET_ON_A_QUESTION, latency=MEASURED, settle=10)
    assert run.crashes == [] and run.passed
    heard = _utterances(run)
    assert [speech.text for speech, _line in heard].count(LISTENING) >= 1
    answered = run.turns_ended[-1][0]
    assert any(speech.audible > answered for speech, _line in heard)
    for speech, line in heard:
        assert line["reopened"] is False, speech.text
        assert line["ttfb"] == pytest.approx(MEASURED.voice_first_audio), speech.text
    assert run.sent_on_closed == 0 and run.metrics["voice_reopened"] == 0
    assert run.metrics["voice_refreshes"] >= 2


def _runs_on():
    """A lesson whose first three targets only teach: each is one turn that asks nothing,
    so the tutor makes beat after beat of its own before the fourth target's check."""
    teaching = {"check": False, "document": False, "target_check": False}
    return plan_of([
        _target("s1", "Not a race", **teaching), _target("s2", "Thought groups", **teaching),
        _target("s3", "Stress", **teaching), _target("s4", "Your turn"),
    ])


def test_without_the_keeper_the_next_beat_after_a_long_reply_opens_a_socket_first(
    no_keeper,
) -> None:
    """The control (85492cd4: 3 of 3): a reply of about 75 s is synthesised in seconds, so the
    socket is quiet for most of its playing, and the tutor's own next beat is sent on the
    socket Rumik closed meanwhile."""
    run = run_realpath(_runs_on(), TO_A_QUESTION[:1], latency=MEASURED, settle=200,
                       reply=LONG_REPLY)
    long = [(speech, line) for speech, line in _utterances(run) if speech.source == "reply"]
    assert len(long) >= 3
    assert long[0][0].ended - long[0][0].audible > 60
    assert all(line["reopened"] is True for _speech, line in long[1:])
    assert run.sent_on_closed >= len(long) - 1


def test_the_next_beat_after_a_long_reply_finds_the_voices_socket_open() -> None:
    """The keeper replaces the socket while the long reply plays, every ``idleRefreshSeconds``
    of quiet: each next beat goes on an open socket, heard ``voice_first_audio`` after it was
    sent, at a cost of one opening per ``idleRefreshSeconds`` and an opening of quiet."""
    run = run_realpath(_runs_on(), TO_A_QUESTION[:1], latency=MEASURED, settle=200,
                       reply=LONG_REPLY)
    assert run.crashes == [] and run.passed
    long = [(speech, line) for speech, line in _utterances(run) if speech.source == "reply"]
    assert len(long) >= 3
    for speech, line in long:
        assert line["reopened"] is False and line["ttfb"] == pytest.approx(
            MEASURED.voice_first_audio
        ), speech.text[:40]
    assert run.sent_on_closed == 0 and run.metrics["voice_reopened"] == 0
    refreshes = [t for t, f in run.events("speech") if f.get("what") == "voice_refresh"]
    span = max(refreshes) - min(refreshes)
    assert len(refreshes) - 1 <= span / (IDLE_REFRESH + MEASURED.voice_open) + 1


def _left_two_minutes_ago():
    """The learner leaves; the run goes on for two minutes after the session closes. The
    socket openings after the close, and the close's time."""
    run = run_realpath(
        blueprint(), [*TO_A_QUESTION, leave(when="floor", after=2.0)], latency=MEASURED,
        settle=120,
    )
    ((closed, _fields),) = [
        (t, f) for t, f in run.events("speech") if f.get("what") == "session_close"
    ]
    return [at for at in run.voice_opened_at if at > closed], closed, run


def test_a_voice_left_open_after_the_session_keeps_opening_sockets(monkeypatch) -> None:
    """The control: LiveKit leaves the session's voice open when the session closes, and a
    voice nobody closes keeps its socket fresh for nobody."""
    from tutor_agent.plugins import rumik_tts

    async def left_open(_self):
        return None

    monkeypatch.setattr(rumik_tts.TTS, "aclose", left_open)
    after, _closed, _run = _left_two_minutes_ago()
    assert len(after) >= 4


def test_the_voice_costs_nothing_once_the_session_has_closed() -> None:
    """The session closes its voice as it closes: no socket is opened in the two minutes
    after, and before it at most one per ``idleRefreshSeconds`` of the session."""
    after, closed, run = _left_two_minutes_ago()
    assert after == []
    assert run.voice_sockets <= 1 + int(closed / IDLE_REFRESH)
