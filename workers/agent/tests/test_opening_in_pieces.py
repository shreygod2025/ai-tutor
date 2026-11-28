"""The opening and the answers that come in pieces, through the real session offline
(``eval/tutor_lab/realpath.py``), at the timings TCY's 6 Nov 2026 sessions logged.

TCY's reviewer: "there is not a clear starting point". The reviewers spoke, often in
pieces, and every turn of the tutor's they spoke over was made again from its start:

- c63a6205: ten ``place`` beats in stage ``opening``. The opening was read and made five
  times; the learner heard three of them start ("That's a fair place to start", "Thanks
  for telling me about the", "Thank you for telling me, and"), each meeting every piece
  said so far, because a place turn spoken over closed nothing and the next words joined
  the opening answer.
- 5fcabc3a: six ``place`` beats; the opening heard twice before the lesson moved.
- ff773dfd: seven ``ack`` beats on the place turn's question; two of them answered every
  question asked since the last ACK heard to its end, the earlier ones again.

A turn with no verdict that the learner heard some of answered them: what they say over it
is a turn of its own, answered by a turn that goes on from where the cut one was. Words said
before any of a reply was heard are still one turn with what follows. The learner's words
here are this file's own; the timings are the sessions'.
"""

from __future__ import annotations

from eval.tutor_lab.realpath import Latency, Piece, run_realpath, say, say_in_pieces, sound

from support import _target, blueprint, plan_of
from tutor_agent.lesson.prompts import heard_tail
from tutor_agent.limits import LESSON

#: A spoken turn long enough to be spoken over the way the sessions spoke over theirs (the
#: place turns were 54.8 s and 65.4 s of audio): about 46 s at the harness's pace.
LONG = (
    "INTENT: answer\nTONE: calm\n<speech>"
    + " ".join(["That is the idea of this part, put plainly, one step at a time."] * 8)
    + "</speech> <speech>What do you think matters most here?</speech>"
)
#: Its length as the harness plays it (``Latency.tutor_words_per_second``).
LONG_SECONDS = len(LONG.split("\n", 2)[2].replace("<speech>", " ").replace(
    "</speech>", " ").split()) / Latency().tutor_words_per_second
#: The same, read as an answer to a question of theirs (an ACK on a try question).
LONG_QUESTION = LONG.replace("INTENT: answer", "INTENT: question")

# c63a6205 (11:32 UTC), seconds after the greeting ended (131.76). The voice detector heard
# the learner over the greeting (learner_speaking 7.7 s and 8.8 s into it) and the recogniser
# wrote nothing of it; the harness plays that sound as the greeting ends, since its steps begin
# there. Then a filler the voice detector missed (0.45 s, its final 0.13 s after), 0.40 s of
# quiet and the answer (5.05 s, final 0.13 s after); 20.85 s into the place turn a remark over
# it (1.6 s), 0.75 s of quiet and more of it (1.2 s); 0.47 s into the next turn, more words
# (1.65 s).
C63_FILLER = Piece("Umm", seconds=0.45, pause=0.40, final_lag=0.13, voiced=False)
C63_ANSWER = Piece("Honestly I find it hard. What does the task want from me?",
                   seconds=5.05, final_lag=0.13)
C63_REMARK = (
    Piece("Wait, one thing.", seconds=1.6, pause=0.75, final_lag=0.16),
    Piece("Something sounded odd there.", seconds=1.2, final_lag=0.12),
)
C63_MORE = Piece("Right, and then", seconds=1.65, final_lag=0.17)


def _c63():
    return run_realpath(blueprint(), [
        sound(1.6, after=0.3),
        say_in_pieces(C63_FILLER, C63_ANSWER, when="now", after=2.0),
        say_in_pieces(*C63_REMARK, when="speaking", after=20.85),
        say_in_pieces(C63_MORE, when="speaking", after=0.47),
    ], reply=LONG, settle=90)


def _clean(run) -> None:
    assert run.crashes == [] and [p for p in run.problems if "Traceback" in p] == []


def _spoken(run, kind: str) -> list[dict]:
    """The turns of ``kind`` the learner heard, in full or in part (``spoken``)."""
    return [fields for _t, fields in run.events("spoken") if fields.get("beat") == kind]


def _said(run, mark: str) -> list[str]:
    """What each spoken turn's card quotes on its line that starts with ``mark``, in order."""
    return [
        line[len(mark):].strip().strip('"')
        for _t, card in run.cards for line in card.splitlines() if line.startswith(mark)
    ]


def _carried(run) -> list[str]:
    """The cards of the turns that carried the opening on after it was spoken over."""
    return [card for _t, card in run.cards if "You were opening the lesson when" in card]


def test_c63a6205_the_opening_is_made_and_heard_once_however_it_is_spoken_over() -> None:
    run = _c63()
    _clean(run)
    # The filler ended a turn on its own: LiveKit measured the end of turn from the end of
    # the sound no transcript followed, and committed at its final. The reply was cut before
    # any of it was heard, so the answer is one, met once.
    assert [text for _at, text in run.turns_ended][:2] == [C63_FILLER.text, C63_ANSWER.text]
    whole = f"{C63_FILLER.text} {C63_ANSWER.text}"
    assert _said(run, "THEY SAID:") == [whole]
    # The opening was heard once, spoken over, and never made again: one reading of the
    # whole answer after the cut one, one place turn.
    assert [kind for _at, kind in run.calls].count("reading") == 2
    (place,) = _spoken(run, "place")
    assert place["interrupted"] is True and place["stage"] == "teach"
    assert len(run.events("opening_spoken_over")) == 1
    # The remark in two pieces is one turn: the reply to its first piece was cut before any
    # of it was heard. It is answered, and the opening goes on from what they heard, the
    # gist with it while they may not have heard it.
    remark = " ".join(piece.text for piece in C63_REMARK)
    carried = _carried(run)
    assert _said(run, "The learner just said:") == [C63_REMARK[0].text, remark, C63_MORE.text]
    assert all(blueprint().gist in card for card in carried)
    # Their words over that reply, a moment into it, are a turn of their own: never joined
    # to the remark it met. The opening is carried on until its first step is heard.
    joined = [f["answer"] for _t, f in run.events("answer_joined")]
    assert joined == [whole, remark]
    assert len(carried) == 3 and _spoken(run, "reply")[-1]["interrupted"] is False


def test_c63a6205_the_greetings_question_holds_a_pause_as_an_answer_from_the_start() -> None:
    """The endpointing is the answer's as soon as the greeting's question is open, before
    the voice detector hears the learner at all: a piece it never hears (the filler) is a
    pause in an open answer too."""
    run = _c63()
    hold = float(LESSON["turns"]["answerDelaySeconds"])
    voice = min(t for t, f in run.events("speech") if f.get("what") == "learner_speaking")
    changes = [(at, delays["min_delay"]) for at, delays in run.endpointing_changes]
    assert changes and changes[0][1] == hold and changes[0][0] < voice


# 5fcabc3a (11:24 UTC), seconds after the greeting ended (43.18): the answer in two pieces
# the turn detector held as one (3.05 s, 0.44 s of quiet, 1.63 s; finals 0.09 s and 0.25 s
# after), then 2.23 s of quiet and a question (1.5 s, final 0.06 s after) while the reply was
# being made; 25.9 s into the place turn, a request over it (2.34 s, 0.55 s of quiet, 7.7 s).
F5_ANSWER = (
    Piece("Not very sure.", seconds=3.05, pause=0.44, final_lag=0.09),
    Piece("Where should I begin?", seconds=1.63, pause=2.23, final_lag=0.25),
    Piece("Any advice?", seconds=1.5, final_lag=0.06),
)
F5_REQUEST = (
    Piece("Let us speed this up.", seconds=2.34, pause=0.55, final_lag=0.13),
    Piece("Give me the key points and then one practice item.", seconds=7.7,
          final_lag=0.27),
)


def test_5fcabc3a_a_question_before_the_reply_joins_the_answer_and_the_opening_is_heard_once(
) -> None:
    run = run_realpath(blueprint(), [
        say_in_pieces(*F5_ANSWER, after=2.22),
        say_in_pieces(*F5_REQUEST, when="speaking", after=25.9),
    ], reply=LONG, settle=90)
    _clean(run)
    first = " ".join(piece.text for piece in F5_ANSWER[:2])
    whole = " ".join(piece.text for piece in F5_ANSWER)
    # The place turn made for the first two pieces was cut before any of it was heard: the
    # question joins the answer, and the turn the learner hears meets all of it, once.
    assert _said(run, "THEY SAID:") == [first, whole]
    (place,) = _spoken(run, "place")
    assert place["interrupted"] is True
    # Their request over it is answered on its own, and the opening goes on from there.
    request = " ".join(piece.text for piece in F5_REQUEST)
    assert _said(run, "The learner just said:") == [request]
    assert len(_carried(run)) == 1


# ff773dfd (11:37 UTC): the place turn ended on a question that has them use its idea, met
# in an ACK and never graded. The learner asked questions instead, 2.17 s after it ended and
# again after each ACK: one ACK heard to its end, then spoken over 14.15 s and 26.0 s in; then
# a question in two pieces, the first said over the end of an ACK (2.26 s, its final
# 1.2 s after), ending the turn, and the second begun 2.05 s after the voice stopped (6.65 s)
# while the reply to the first was still being made (its first token took 1.28 s). The
# timings are the session's; the plan teaches its first chunk with no check of its own.
FF_Q1 = Piece("Nothing comes to mind. Could you put the passage up?", seconds=4.2,
              final_lag=0.13)
FF_Q2 = Piece("Is the passage not with you?", seconds=2.3, final_lag=0.25)
FF_Q3 = Piece("It is in the file I shared.", seconds=2.6, final_lag=0.26)
FF_Q4 = (
    Piece("How come it cannot", seconds=2.3, pause=0.65, final_lag=0.2),
    Piece("go up all at once?", seconds=1.95, final_lag=0.09),
)
FF_Q5 = (
    Piece("This feels slow to me. Could you", seconds=2.26, pause=2.05, final_lag=1.2),
    Piece("go through the passage before the lesson goes on?", seconds=6.65, final_lag=1.2),
)


def _tries() -> object:
    adapt = _target("s1", "Adapt the route", chunks=3, check=False, example=False,
                    document=False, target_check=True)
    return plan_of([adapt, _target("s2", "Next part")], stated=False)


def test_ff773dfd_each_question_over_an_ack_is_answered_alone_and_pieces_are_one() -> None:
    run = run_realpath(_tries(), [
        say("I would like to try it."),
        say_in_pieces(FF_Q1, after=2.17),
        say_in_pieces(FF_Q2, when="speaking", after=LONG_SECONDS + 1.5),
        say_in_pieces(FF_Q3, when="speaking", after=14.15),
        say_in_pieces(*FF_Q4, when="speaking", after=26.0),
        say_in_pieces(*FF_Q5, when="speaking", after=LONG_SECONDS - 2.0),
    ], reply=LONG_QUESTION, latency=Latency(model_first_token=1.28), settle=120)
    _clean(run)
    q4 = " ".join(piece.text for piece in FF_Q4)
    q5 = " ".join(piece.text for piece in FF_Q5)
    # Each question is met on its own once the ACK before it was heard, in full or in part;
    # the pieces of one question are one, whether the turn detector held them or the reply
    # to the first was cut before any of it was heard.
    assert _said(run, "Learner said:") == [FF_Q1.text, FF_Q2.text, FF_Q3.text, q4, FF_Q5[0].text,
                                           q5]
    assert [f["answer"] for _t, f in run.events("answer_joined")] == [q5]
    acks = _spoken(run, "ack")
    assert [ack["interrupted"] for ack in acks] == [False, True, True, True, False]


def test_the_heard_tail_is_what_a_resumed_turn_and_a_carried_opening_start_after() -> None:
    spoken = " ".join(f"w{n}" for n in range(100))
    assert heard_tail(spoken).split()[-1] == "w99" and "w0 " not in heard_tail(spoken)
    assert heard_tail("  a  b ") == "a b"
