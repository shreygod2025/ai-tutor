"""The Pedagogical Engine teaches a Blueprint v3 target from its plan and the learner's
evidence, never from the learner's words: every chunk is taught first, its examples with
it, then checked (on its case when it has one); only a check the document sets to be tried
first opens on its case and is taught from the learner's first try; a chunk taught in depth
with nothing to check has its guided go; what the learner showed is not taught again and
what they claimed is checked first; a miss is met once and the lesson goes on (completed,
or set right and taught; rephrased once when off the point); a check the learner moves on
from is skipped and never comes back; mastery only on an unaided answer to the deciding
check; retrieval on the target check; a state that checkpoints under its policy version.

Driven with lane A's plans (``pedagogy_support``): Describe Image (``di``) and Read Aloud
(``ra``), and small targets built for the document's own questions, which the plans do
not hold."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace

import pytest

from pedagogy_support import (
    CLOCK,
    answer,
    asked,
    blank,
    built,
    case_chunk,
    chunk,
    claimed,
    correct,
    deliver,
    di,
    drive,
    form_miss,
    heard,
    in_depth,
    intent,
    off_topic,
    partial,
    plan,
    question,
    ra,
    shown,
    tried,
    walk,
    wrong,
)
from tutor_agent.lesson.pedagogy import (
    DEFAULT,
    Assessment,
    CheckRecord,
    ChunkRecord,
    Evidence,
    Move,
    OpenCriterion,
    PolicyConfig,
    Prefs,
    TargetState,
    TargetStates,
    TeachingPolicy,
)
from tutor_agent.lesson.pedagogy.config import MISS_CLASSES
from tutor_agent.lesson.pedagogy.remediation import RESPONSE
from tutor_agent.limits import LESSON

POLICY = TeachingPolicy()
PEDAGOGY = LESSON["pedagogy"]
#: The entry check asked whenever a target has a target check: how the check works.
ASK_ENTRY = TeachingPolicy(replace(DEFAULT, entry_check="when_item"))
#: DI t1's owner case: what session 30b8ffda's opening answer named.
OPENING = "I normally see the highs and the lows of a graph, the main features of an image"
#: The learner asked to be taught first: nothing is checked before it is taught, not even
#: a check the document sets to be tried first.
TAUGHT = Prefs(teach_first=True)


def to_check(goal, check_id: str, *, state=None, prefs=Prefs(), policy=POLICY) -> Move:
    """Hear every delivery and answer every check right until ``check_id`` is open."""
    move = drive(policy, goal, state, prefs)
    while move.check_id != check_id:
        assert not move.state.done, f"ended before {check_id}"
        move = deliver(policy, goal, answer(policy, goal, move, correct(), prefs), prefs)
    return move


# -- the state machine on chunks ------------------------------------------------------------


def test_every_chunk_is_taught_first_and_its_case_goes_up_after_the_teaching() -> None:
    """TCY #4 (owner, 12 Nov 2026): a chunk whose check works on a case is explained, its
    examples shown and talked through, and only then is its case put up and its check
    asked on it. The plan carries no try-first mark, so nothing is asked before it is
    taught."""
    moves = walk(POLICY, di("t1"))
    assert heard(moves) == [
        ("explain", "t1c1"),        # brief: said, no check, the next chunk at once
        ("explain", "t1c2"),        # taught first, its examples with it
        ("example", "t1c2kc"),      # the bar chart, t1c2k's practice case, goes up raw
        ("ask", "t1c2k"),           # the check written live on it, after the teaching
        ("advance", "t1k"),         # right with no help: passed; the target check
        ("advance", ""),
    ]
    ask = moves[3].card_inputs
    assert ask["check"]["id"] == "t1c2k" and ask["purpose"] == "check"
    assert "why" not in ask
    assert [c["id"] for c in ask["check"]["criteria"]] == ["t1c2k.1", "t1c2k.2"]
    assert ask["example"]["id"] == "t1c2kc" and ask["example"]["kind"] == "picture"
    end = moves[-1].state
    assert end.status == "mastered" and end.chunk("t1c2").status == "passed"
    assert end.chunk("t1c1").status == "taught"
    # Every check asked on a chunk is asked after that chunk was taught.
    for goal in (di("t3"), di("t4"), ra("t2"), ra("t3")):
        for move in walk(POLICY, goal):
            assert move.card_inputs.get("purpose") != "check_first", (goal.id, move.check_id)


def test_only_a_check_the_document_sets_to_be_tried_first_opens_on_its_case() -> None:
    goal = tried(di("t1"))
    moves = walk(POLICY, goal)
    assert heard(moves) == [
        ("explain", "t1c1"),
        ("example", "t1c2kc"),      # the chart up raw
        ("ask", "t1c2k"),           # asked on it before any teaching
        ("advance", "t1k"),
        ("advance", ""),
    ]
    ask = moves[2].card_inputs
    assert ask["purpose"] == "check_first" and ask["why"] == "case"
    assert moves[-1].state.chunk("t1c2").status == "passed"
    # Taught first at their request: even that check comes after the teaching.
    taught = walk(POLICY, goal, prefs=TAUGHT)
    assert heard(taught)[:4] == [
        ("explain", "t1c1"), ("explain", "t1c2"), ("example", "t1c2kc"), ("ask", "t1c2k"),
    ]
    assert taught[3].card_inputs["purpose"] == "check" and "why" not in taught[3].card_inputs


def test_a_first_try_that_misses_is_taught_from_the_answer_and_the_lesson_goes_on() -> None:
    goal = tried(di("t1"))
    first = to_check(goal, "t1c2k")
    response = answer(POLICY, goal, first, partial(("t1c2k.2",)))
    # Met as a first try: no praise, no answer key.
    assert response.action == "acknowledge" and response.card_inputs["first"] is True
    assert not response.decision.praise_allowed and response.rung == 0
    assert "answer" not in response.card_inputs and response.state.remediation == ()
    # The response teaches the chunk from what they found: its points, its notes, its
    # examples; the chunk is through, its answer shown in that teaching.
    teach = response.card_inputs["teach"]["chunk"]
    assert teach["id"] == "t1c2" and [p["id"] for p in teach["points"]] == ["t1c2p1",
                                                                            "t1c2p2"]
    assert teach["checked"] and teach["material"] == goal.chunks[1].material.text
    state = response.state
    assert "t1c2" in state.delivered and state.chunk("t1c2").status == "shown"
    assert state.check("t1c2k").result == "shown"
    # The lesson goes on to its next asking in the same turn: the target check.
    upcoming = response.card_inputs["next"]
    assert (upcoming["action"], upcoming["checkId"], response.ref) == ("ask", "t1k", "")


def test_a_first_try_that_misses_is_never_asked_again_when_a_chunk_to_teach_is_next() -> None:
    goal = tried(built(chunks=[case_chunk("q1c1"), chunk("q1c2")]))
    first = drive(POLICY, goal)
    assert (first.action, first.check_id, first.card_inputs["why"]) == ("ask", "q1c1k", "case")
    response = answer(POLICY, goal, first, wrong())
    assert response.action == "acknowledge" and response.card_inputs["teach"]["chunk"][
        "id"] == "q1c1"
    # The next chunk is taught in a turn of its own; q1c1's check is never put again.
    nxt = response.card_inputs["next"]
    assert (nxt["action"], response.ref) == ("explain", "q1c2")
    assert response.state.chunk("q1c1").status == "shown"
    assert response.state.check("q1c1k").asked == 1
    rest = walk(POLICY, goal, response.state)
    assert all(move.check_id != "q1c1k" for move in rest)


def test_a_brief_chunk_flows_on_without_a_floor() -> None:
    # Brief chunks (Viji OUTLINE rule 8): taught one after another, nothing asked, no
    # guided go.
    for goal in (di("t2"), ra("t1")):
        moves = walk(POLICY, goal)
        assert [move.action for move in moves[:-1]] == ["explain"] * len(goal.chunks)
        assert not any(move.check_id for move in moves)
        assert all(not move.card_inputs["chunk"]["checked"] for move in moves[:-1])
        # Nothing decides a target that asks nothing: it ends taught, never mastered.
        assert moves[-1].state.status == "taught"


def test_a_chunk_taught_in_depth_with_nothing_to_check_has_its_guided_go() -> None:
    """A step with nothing worth testing (owner, 12 Nov 2026): taught, then worked through
    with the learner, who finishes its example or reacts to it; ungraded, never counted,
    then the next chunk. Never a check, never two questions."""
    goal = in_depth(built(chunks=[chunk("q1c1", check=False, examples=("q1c1e1",)),
                                  chunk("q1c2")]), "q1c1")
    assert not goal.chunks[0].said_in_passing
    moves = walk(POLICY, goal)
    assert heard(moves)[:4] == [
        ("explain", "q1c1"), ("guide", "q1c1:go"), ("explain", "q1c2"), ("ask", "q1c2k"),
    ]
    go = moves[1]
    assert go.check_id is None and go.decision is None and go.stage == "chunks"
    assert go.card_inputs["guide"]["chunk"] == "q1c1"
    assert [e["id"] for e in go.card_inputs["guide"]["examples"]] == ["q1c1e1"]
    end = moves[-1].state
    # Never evidence: no check record, the chunk taught, never passed or shown.
    assert end.check("q1c1:go") is None and end.chunk("q1c1").status == "taught"
    assert "q1c1:go" in end.delivered and end.status == "taught"
    # A chunk with a document question placed on it, or one that question checks, has the
    # question instead of a guided go.
    asked_on = in_depth(built(chunks=[chunk("q1c1", check=False)],
                              questions=[question("q1q1", "chunk", chunk_id="q1c1")]), "q1c1")
    assert ("guide", "q1c1:go") not in heard(walk(POLICY, asked_on))


def test_a_guided_go_waiting_for_its_receipt_is_said_again_on_a_resume() -> None:
    goal = in_depth(built(chunks=[chunk("q1c1", check=False), chunk("q1c2")]), "q1c1")
    taught = POLICY.next_move(goal, None, None, CLOCK)
    go = POLICY.next_move(goal, taught.state, Evidence.delivered(taught.ref), CLOCK)
    assert (go.action, go.ref, go.state.pending) == ("guide", "q1c1:go", "q1c1:go")
    again = POLICY.next_move(goal, go.state, None, CLOCK)
    assert (again.action, again.ref) == ("guide", "q1c1:go")
    on = POLICY.next_move(goal, go.state, Evidence.delivered("q1c1:go"), CLOCK)
    assert (on.action, on.ref) == ("explain", "q1c2")


def test_the_first_move_carries_the_bridge_and_a_teach_card_carries_the_chunk() -> None:
    move = POLICY.next_move(di("t1"), None, None, CLOCK)
    assert move.card_inputs["bridge"] == di("t1").bridge
    taught = move.card_inputs["chunk"]
    assert taught["id"] == "t1c1" and [p["id"] for p in taught["points"]] == ["t1c1p1"]
    assert taught["material"] == di("t1").chunks[0].material.text
    assert not taught["checked"] and taught["examples"] == []
    after = POLICY.next_move(di("t1"), move.state, Evidence.delivered(move.ref), CLOCK)
    assert "bridge" not in after.card_inputs and after.ref == "t1c2"
    # A chunk taught whole carries its examples, which go up and are talked through with
    # it: RA t3c2's pair of readings.
    goal = ra("t3")
    state = POLICY.credit(goal, None, [shown("t3c1k.1"), shown("t3c1k.2")])
    second = POLICY.next_move(goal, state, None, CLOCK)
    assert second.ref == "t3c2"
    assert [e["id"] for e in second.card_inputs["chunk"]["examples"]] == [
        e.id for e in goal.chunks[1].examples]
    shown_with = POLICY.next_move(goal, second.state, Evidence.delivered("t3c2"), CLOCK)
    assert all(e.id in shown_with.state.delivered for e in goal.chunks[1].examples)


def test_a_late_or_repeated_receipt_changes_nothing_and_a_resume_asks_again() -> None:
    first = POLICY.next_move(di("t1"), None, None, CLOCK)
    late = POLICY.next_move(di("t1"), first.state, Evidence.delivered("t1c2"), CLOCK)
    assert late.state == first.state and late.ref == "t1c1"
    move = to_check(di("t1"), "t1c2k")
    again = POLICY.next_move(di("t1"), move.state, None, CLOCK)
    assert (again.action, again.check_id, again.state) == ("ask", "t1c2k", move.state)
    assert again.card_inputs["again"] is True


def test_an_instance_a_check_uses_goes_up_before_the_check_even_from_an_earlier_chunk() -> None:
    # RA t3c2's check is worked on the pair of readings t3c1's check puts up: with t3c1
    # credited, the pair was never shown, so it goes up after t3c2's teaching, before the
    # check.
    state = POLICY.credit(ra("t3"), None, [shown("t3c1k.1"), shown("t3c1k.2")])
    moves = walk(POLICY, ra("t3"), state)
    assert heard(moves)[:3] == [("explain", "t3c2"), ("example", "t3c1kc"), ("ask", "t3c2k")]
    first = walk(POLICY, tried(ra("t3")), state)
    assert heard(first)[:2] == [("example", "t3c1kc"), ("ask", "t3c2k")]
    assert first[1].card_inputs["why"] == "case"


def test_a_check_is_never_asked_about_what_was_not_taught_or_shown() -> None:
    for goal in (ra("t2"), ra("t3"), di("t3"), di("t4")):
        for move in walk(POLICY, goal):
            asking = move.card_inputs.get("next", move.card_inputs)
            if asking.get("purpose") == "check":
                assert asking["chunkId"] in move.state.delivered, (goal.id, move.check_id)


# -- credits: what the learner showed or claimed -------------------------------------------


def test_the_owner_s_opening_that_shows_t1_s_main_idea_is_never_taught_it_again() -> None:
    # Session 30b8ffda: the opening answer named the main features over the labels. Read
    # privately, it credits both criteria of t1c2's check as shown.
    state = POLICY.credit(di("t1"), None, [
        shown("t1c2k.1", "the highs and the lows"), shown("t1c2k.2", "the main features"),
    ])
    assert state.chunk("t1c2").status == "credited" and state.status == "unseen"
    moves = walk(POLICY, di("t1"), state)
    assert ("explain", "t1c2") not in heard(moves)
    assert not any(move.ref == "t1c2kc" or move.check_id == "t1c2k" for move in moves)
    # Credits never master: the target check is still asked, on their own words, and
    # decides.
    assert heard(moves)[1:] == [("ask", "t1k"), ("advance", "")]
    assert moves[-1].state.status == "mastered"


def test_a_credited_chunk_is_not_taught_and_its_credits_are_kept() -> None:
    credits = [shown("t2c1k.1"), shown("t2c1k.2")]
    state = POLICY.credit(ra("t2"), None, credits)
    moves = walk(POLICY, ra("t2"), state)
    assert ("explain", "t2c1") not in heard(moves)
    assert moves[-1].state.chunk("t2c1").credits == tuple(credits)
    # What comes next is t2c2, taught, then its own case.
    assert heard(moves)[:2] == [("explain", "t2c2"), ("example", "t2c2kc")]


def test_a_claimed_chunk_is_checked_first_and_right_means_passed_never_taught() -> None:
    state = POLICY.credit(di("t1"), None, [claimed("t1c2k.1", OPENING)])
    moves = walk(POLICY, di("t1"), state)
    assert heard(moves)[:4] == [
        ("explain", "t1c1"), ("example", "t1c2kc"), ("ask", "t1c2k"), ("advance", "t1k"),
    ]
    assert moves[2].card_inputs["purpose"] == "check_first"
    # The card is told the true reason: they said they know it.
    assert moves[2].card_inputs["why"] == "claimed"
    assert ("explain", "t1c2") not in heard(moves)
    assert moves[-1].state.chunk("t1c2").status == "passed"


def test_a_claimed_chunk_answered_wrong_first_is_taught_from_the_answer() -> None:
    state = POLICY.credit(di("t1"), None, [claimed("t1c2k.1", OPENING)])
    first = to_check(di("t1"), "t1c2k", state=state)
    assert first.card_inputs["why"] == "claimed"
    response = answer(POLICY, di("t1"), first, wrong())
    # Never on the ladder before it is taught: met as a first try, no praise, and the
    # response teaches the chunk from what they said.
    assert response.action == "acknowledge" and response.card_inputs["first"] is True
    assert not response.decision.praise_allowed and "answer" not in response.card_inputs
    assert response.card_inputs["teach"]["chunk"]["id"] == "t1c2"
    assert response.state.remediation == () and response.state.chunk("t1c2").status == "shown"
    # The lesson goes on to the target check, on their own words, in the same turn.
    upcoming = response.card_inputs["next"]
    assert (upcoming["action"], upcoming["checkId"], response.ref) == ("ask", "t1k", "")


def test_a_check_asked_before_teaching_says_so_on_its_response_whatever_the_answer() -> None:
    """``first`` is the policy's: an unaided right answer to a check asked before its
    teaching (check first, or the target check at entry) passes the teaching over, and its
    response says it was asked first, as an acknowledged miss's does. A check asked after
    teaching never says so."""
    state = POLICY.credit(di("t1"), None, [claimed("t1c2k.1", OPENING)])
    right = answer(POLICY, di("t1"), to_check(di("t1"), "t1c2k", state=state), correct())
    assert right.action == "advance" and right.card_inputs["first"] is True
    assert right.state.chunk("t1c2").status == "passed"
    entry = to_check(ra("t3"), "t3k", prefs=Prefs(claimed_known=frozenset({"t3"})))
    assert entry.card_inputs["purpose"] == "entry"
    expert = answer(POLICY, ra("t3"), entry, correct())
    assert expert.action == "advance" and expert.card_inputs["first"] is True
    case = answer(POLICY, di("t1"), to_check(tried(di("t1")), "t1c2k"), correct())
    assert case.action == "advance" and case.card_inputs["first"] is True
    taught = to_check(di("t1"), "t1c2k")
    assert taught.card_inputs["purpose"] == "check"
    after = answer(POLICY, di("t1"), taught, correct())
    assert after.action == "advance" and "first" not in after.card_inputs
    helped = POLICY.credit(di("t1"), None, [claimed("t1c2k.1", OPENING)])
    missed = answer(POLICY, di("t1"), to_check(di("t1"), "t1c2k", state=helped), partial())
    assert missed.action == "acknowledge" and missed.card_inputs["first"] is True


def test_a_chunk_they_showed_part_of_is_checked_first() -> None:
    state = POLICY.credit(di("t1"), None, [shown("t1c2k.1")])
    assert state.chunk("t1c2").status == "unseen" and state.chunk("t1c2").met == ("t1c2k.1",)
    move = to_check(di("t1"), "t1c2k", state=state)
    assert move.card_inputs["purpose"] == "check_first"
    assert move.card_inputs["why"] == "shown"


def test_a_credit_is_idempotent_and_never_crosses_targets() -> None:
    once = POLICY.credit(di("t1"), None, [shown("t1c2k.1"), claimed("t1k.1")])
    twice = POLICY.credit(di("t1"), once, [shown("t1c2k.1"), claimed("t1k.1")])
    assert twice == once
    assert POLICY.credit(di("t1"), None, [shown("t3c1k.1")]) == TargetState("t1")
    # A claim on a criterion already met changes nothing.
    assert POLICY.credit(di("t1"), once, [claimed("t1c2k.1")]) == once


def test_a_credit_for_a_closed_target_is_kept_and_moves_nothing() -> None:
    done = walk(POLICY, di("t1"))[-1].state
    later = POLICY.next_move(di("t1"), done, Evidence.credits([shown("t1k.1")]), CLOCK)
    assert later.action == "close" and later.state.status == done.status
    assert later.state.met == ("t1k.1",)


def test_a_credit_mid_teaching_never_drops_the_chunk_being_taught() -> None:
    move = POLICY.next_move(di("t1"), None, None, CLOCK, TAUGHT)
    move = POLICY.next_move(di("t1"), move.state, Evidence.delivered(move.ref), CLOCK, TAUGHT)
    assert move.ref == "t1c2"
    credited = POLICY.next_move(
        di("t1"), move.state, Evidence.credits([shown("t1c2k.1"), shown("t1c2k.2")]), CLOCK,
        TAUGHT,
    )
    assert credited.ref == "t1c2" and credited.state.chunk("t1c2").status == "unseen"


def test_a_claimed_target_opens_on_its_target_check_and_an_expert_passes_the_chunks() -> None:
    prefs = Prefs(claimed_known=frozenset({"t3"}))
    moves = walk(POLICY, ra("t3"), prefs=prefs)
    # The case the target check is worked on goes up, then the check, then done.
    assert heard(moves) == [("example", "t3kc"), ("ask", "t3k"), ("advance", "")]
    assert moves[1].stage == "entry" and moves[1].card_inputs["purpose"] == "entry"
    assert moves[1].card_inputs["why"] == "claimed"
    end = moves[-1].state
    assert end.flagged("expert") and end.status == "mastered" and not end.chunks


def test_a_claimed_target_answered_wrong_is_taught_and_asked_again_at_mastery() -> None:
    prefs = Prefs(claimed_known=frozenset({"t3"}))
    moves = walk(POLICY, ra("t3"), answers=(partial(),), prefs=prefs)
    assert moves[2].action == "acknowledge" and moves[2].stage == "chunks"
    # The chunks follow, the first taught first.
    assert moves[2].card_inputs["next"]["action"] == "explain" and moves[2].ref == "t3c1"
    assert heard(moves)[-2] == ("advance", "t3k")
    target_check = moves[-1].state.check("t3k")
    assert target_check.asked == 2 and moves[-1].state.status == "mastered"


def test_a_claim_on_the_target_check_opens_the_target_on_it() -> None:
    state = POLICY.credit(di("t3"), None, [claimed("t3k.1")])
    move = drive(POLICY, di("t3"), state)
    assert (move.action, move.check_id, move.stage) == ("ask", "t3k", "entry")


def test_a_whole_target_claimed_with_no_target_check_has_its_chunks_checked_first() -> None:
    goal = built(chunks=[chunk("q1c1")])
    move = drive(POLICY, goal, prefs=Prefs(claimed_known=frozenset({"q1"})))
    assert (move.action, move.card_inputs["purpose"]) == ("ask", "check_first")


def test_a_target_check_asked_before_teaching_carries_the_true_reason_for_it() -> None:
    # Every target opens on its check (entryCheck when_item): the learner claimed nothing.
    every = to_check(ra("t3"), "t3k", policy=ASK_ENTRY)
    assert (every.stage, every.card_inputs["purpose"]) == ("entry", "entry")
    assert every.card_inputs["why"] == "every"
    # Under when_item a claim is still the reason given, when there is one.
    claimed_too = to_check(ra("t3"), "t3k", prefs=Prefs(claimed_known=frozenset({"t3"})),
                           policy=ASK_ENTRY)
    assert claimed_too.card_inputs["why"] == "claimed"
    # Every criterion of the target check shown in conversation.
    goal = di("t4")
    shown_all = POLICY.credit(goal, None, [shown(c.id) for c in goal.target_check.criteria])
    assert to_check(goal, "t4k", state=shown_all).card_inputs["why"] == "shown"
    # Every target it needs mastered: it may be known already.
    needs = frozenset(goal.needs)
    assert needs, "t4 builds on earlier targets"
    built_on = to_check(goal, "t4k", prefs=Prefs(mastered=needs))
    assert (built_on.stage, built_on.card_inputs["why"]) == ("entry", "needs")
    # A chunk the document sets to be tried first says so; one asked after its teaching
    # carries no reason to come first.
    assert to_check(tried(di("t1")), "t1c2k").card_inputs["why"] == "case"
    assert "why" not in to_check(di("t1"), "t1c2k").card_inputs


def test_teach_first_asks_nothing_before_teaching_and_sets_an_open_entry_check_aside() -> None:
    prefs = Prefs(claimed_known=frozenset({"t3"}), teach_first=True)
    assert drive(POLICY, ra("t3"), prefs=prefs).ref != "t3k"
    open_entry = to_check(ra("t3"), "t3k", prefs=Prefs(claimed_known=frozenset({"t3"})))
    aside = POLICY.next_move(ra("t3"), open_entry.state, Evidence.teach_first(), CLOCK)
    assert (aside.action, aside.ref) == ("explain", "t3c1")
    assert aside.state.flagged("teach_first") and not aside.state.check_id
    # Nothing is checked first after it either.
    state = POLICY.credit(di("t1"), None, [claimed("t1c2k.1")])
    moves = walk(POLICY, di("t1"), state, prefs=Prefs(teach_first=True))
    assert ("explain", "t1c2") in heard(moves)


def test_quiz_me_asks_the_chunk_s_check_now_before_its_teaching_as_a_check_first() -> None:
    first = POLICY.next_move(di("t1"), None, None, CLOCK, TAUGHT)
    teaching = POLICY.next_move(di("t1"), first.state, Evidence.delivered(first.ref), CLOCK,
                                TAUGHT)
    assert (teaching.action, teaching.ref) == ("explain", "t1c2")
    quiz = POLICY.next_move(di("t1"), teaching.state, Evidence.quiz(), CLOCK)
    assert (quiz.action, quiz.check_id) == ("ask", "t1c2k") and quiz.card_inputs["quiz"]
    assert quiz.card_inputs["purpose"] == "check_first" and not quiz.state.pending
    # Asked first because they asked to be quizzed, not because they claimed it.
    assert quiz.card_inputs["why"] == "quiz"
    # The chart it is built on is the engine's to keep in view; right with no help, the
    # chunk is passed and never taught.
    assert quiz.card_inputs["example"]["id"] == "t1c2kc"
    right = answer(POLICY, di("t1"), quiz, correct())
    assert right.card_inputs["first"] is True and right.state.chunk("t1c2").status == "passed"
    assert ("explain", "t1c2") not in heard(walk(POLICY, di("t1"), right.state))


def test_quiz_me_after_the_teaching_asks_the_check_before_its_case_goes_up() -> None:
    first = POLICY.next_move(di("t1"), None, None, CLOCK, TAUGHT)
    taught = POLICY.next_move(di("t1"), first.state, Evidence.delivered(first.ref), CLOCK,
                              TAUGHT)
    shown = POLICY.next_move(di("t1"), taught.state, Evidence.delivered(taught.ref), CLOCK,
                             TAUGHT)
    assert (shown.action, shown.ref) == ("example", "t1c2kc")
    quiz = POLICY.next_move(di("t1"), shown.state, Evidence.quiz(), CLOCK)
    assert (quiz.action, quiz.check_id, quiz.card_inputs["purpose"]) == ("ask", "t1c2k",
                                                                          "check")
    missed = answer(POLICY, di("t1"), quiz, partial(("t1c2k.2",)))
    assert missed.action == "complete" and missed.check_id != "t1c2k"


def test_quiz_me_with_nothing_to_ask_here_leaves_the_target_as_it_is() -> None:
    # Describe Image t2 teaches brief chunks only: nothing of it is checked.
    brief = POLICY.next_move(di("t2"), None, None, CLOCK)
    quiz = POLICY.next_move(di("t2"), brief.state, Evidence.quiz(), CLOCK)
    assert "quiz" not in quiz.card_inputs and quiz.ref == brief.ref
    # A check already open is what they have: nothing new is asked.
    open_check = to_check(di("t1"), "t1c2k")
    again = POLICY.next_move(di("t1"), open_check.state, Evidence.quiz(), CLOCK)
    assert "quiz" not in again.card_inputs and again.check_id == "t1c2k"
    done = walk(POLICY, di("t1"))[-1].state
    assert "quiz" not in POLICY.next_move(di("t1"), done, Evidence.quiz(), CLOCK).card_inputs


# -- a miss, met once ----------------------------------------------------------------------


@pytest.mark.parametrize(("miss", "focus", "move", "result"), [
    (partial(("t1c2k.2",)), "meaning", "complete", "assisted"),
    (wrong("t1m1"), "meaning", "correct", "shown"),
    (wrong(), "meaning", "correct", "shown"),
    (blank(), "meaning", "correct", "shown"),
    (form_miss(), "form", "correct", "shown"),
])
def test_each_miss_is_met_once_and_the_lesson_goes_on(
    miss: Assessment, focus: str, move: str, result: str,
) -> None:
    """TCY #7, #8 (owner, 12 Nov 2026): no expectation gate. A partial answer is completed
    ("yes, and also"), a wrong one or a blank is set right and taught, and the lesson goes
    on: the check is closed, never asked again."""
    goal = di("t1").model_copy(update={"focus": focus})
    response = answer(POLICY, goal, to_check(goal, "t1c2k"), miss)
    assert response.action == move and response.check_id != "t1c2k"
    assert response.state.check_id != "t1c2k"
    record = response.state.check("t1c2k")
    assert record.result == result and record.asked == 1 and record.help == (move,)
    assert response.state.chunk("t1c2").status == result
    # Never praised, and never counted as mastery.
    assert not response.decision.praise_allowed and response.decision.result == result
    assert response.state.status != "mastered"
    # What it teaches from: the chunk's points, its second angle, the wrong idea.
    remedy = response.card_inputs["remedy"]
    assert remedy["points"] == [p.text for p in goal.chunks[1].points]
    assert remedy["altAngle"] == goal.chunks[1].alt_angle
    if miss.misconception:
        assert remedy["misconception"]["id"] == "t1m1"
    assert response.card_inputs["answer"]["material"] == goal.chunks[1].material.text
    # The lesson goes on in the same turn: the target check.
    upcoming = response.card_inputs["next"]
    assert (upcoming["action"], upcoming["checkId"]) == ("ask", "t1k")


def test_every_miss_class_has_its_one_response_and_no_ladder_is_left() -> None:
    assert set(RESPONSE) == set(MISS_CLASSES)
    assert set(RESPONSE.values()) == {"complete", "correct", "rephrase"}
    assert PEDAGOGY["actions"] == [
        "advance", "complete", "correct", "rephrase", "clarify", "acknowledge",
    ]
    assert "ladder" not in PEDAGOGY and "helpMoves" not in PEDAGOGY["retrieval"]
    assert "remediation_spent" not in PEDAGOGY["flags"]


def test_no_check_is_asked_again_whatever_the_learner_answers() -> None:
    """A weak learner's whole lesson: every check is asked once."""
    for goal in (di("t1"), di("t3"), di("t4"), ra("t2"), ra("t3")):
        moves = walk(POLICY, goal, answers=(blank(), partial(), wrong()) * 4)
        asked_ids = [move.check_id for move in moves if move.action == "ask"]
        asked_ids += [
            str(move.card_inputs["next"].get("checkId"))
            for move in moves if move.card_inputs.get("next", {}).get("action") == "ask"
        ]
        assert len(asked_ids) == len(set(asked_ids)), (goal.id, asked_ids)
        assert all(record.asked == 1 for record in moves[-1].state.checks), goal.id


def test_an_answer_off_the_point_is_rephrased_once_and_spends_nothing() -> None:
    goal = di("t1")
    rephrased = answer(POLICY, goal, to_check(goal, "t1c2k"), off_topic())
    assert (rephrased.action, rephrased.check_id) == ("rephrase", "t1c2k")
    assert rephrased.card_inputs["freshWords"] is True and rephrased.rung == 0
    assert rephrased.state.remediation == () and rephrased.state.check("t1c2k").help == ()
    # Right after it: unaided, the chunk passed.
    assert answer(POLICY, goal, rephrased, correct()).state.chunk("t1c2").status == "passed"
    # A second answer off the point is never rephrased again: it is taught, and on.
    again = answer(POLICY, goal, rephrased, off_topic())
    assert again.action == "correct" and again.check_id != "t1c2k"
    assert again.card_inputs["remedy"]["miss"] == "off_topic"
    assert again.state.check("t1c2k").result == "shown"


def test_a_right_answer_after_a_rephrase_is_unaided_and_no_frame_is_ever_offered() -> None:
    for goal in (di("t1"), di("t3"), di("t4"), ra("t2"), ra("t3")):
        for move in walk(POLICY, goal, answers=(blank(), partial(), wrong())):
            assert "scaffold" not in move.card_inputs, (goal.id, move.action)
            assert move.action not in ("hint", "elicit", "scaffold", "recast")


def test_a_question_or_an_unreadable_answer_is_clarified_and_spends_nothing() -> None:
    move = to_check(di("t1"), "t1c2k")
    for reading in (asked(), Assessment("nonsense", "uncertain")):
        clarified = answer(POLICY, di("t1"), move, reading)
        assert clarified.action == "clarify" and clarified.check_id == "t1c2k"
        assert clarified.state == move.state


def test_moving_on_from_an_open_check_skips_it_and_it_never_comes_back() -> None:
    """A question the learner moved on from (owner, 12 Nov 2026) closes skipped and the
    target goes on; it is never asked again, here or as a retrieval."""
    goal = di("t1")
    skipped = POLICY.next_move(goal, to_check(goal, "t1c2k").state, Evidence.skip(), CLOCK)
    assert (skipped.action, skipped.check_id) == ("ask", "t1k")
    assert skipped.state.check("t1c2k").result == "skipped"
    assert skipped.state.chunk("t1c2").status == "skipped"
    rest = walk(POLICY, goal, skipped.state)
    assert all(move.check_id != "t1c2k" for move in rest)
    assert rest[-1].state.status == "mastered"
    # The deciding check skipped: the target ends skipped, moved on, never retrieved.
    left = POLICY.next_move(goal, to_check(goal, "t1k").state, Evidence.skip(), CLOCK)
    assert left.closes and left.state.status == "skipped"
    assert left.state.flagged("moved_on") and not left.state.flagged("retrieve")
    # With nothing open, a skip puts the target aside.
    teaching = POLICY.next_move(goal, None, None, CLOCK)
    aside = POLICY.next_move(goal, teaching.state, Evidence.skip(), CLOCK)
    assert aside.closes and aside.state.flagged("moved_on")


# -- mastery --------------------------------------------------------------------------------


def test_mastery_only_on_an_unaided_answer_to_the_deciding_check() -> None:
    goal = di("t1")
    # Every chunk check right does not master the target: the target check decides.
    at_mastery = to_check(goal, "t1k")
    assert at_mastery.stage == "mastery" and at_mastery.state.status == "in_progress"
    completed = answer(POLICY, goal, at_mastery, partial())
    # Completed for them: assisted, and the target ends so, flagged for retrieval. The
    # check is not asked again at once: its unaided chance is the retrieval, later.
    assert completed.action == "complete" and completed.decision.result == "assisted"
    assert completed.state.done and completed.state.status == "assisted"
    assert completed.state.flagged("retrieve") and completed.state.check("t1k").asked == 1
    assert completed.state.confirmations == 0
    # A walk with the same answers ends the same way.
    ended = walk(POLICY, goal, answers=(correct(), partial()))[-1].state
    assert ended.status == "assisted" and ended.flagged("retrieve")


def test_an_expert_s_entry_answer_on_the_deciding_check_is_its_mastery() -> None:
    end = walk(ASK_ENTRY, di("t3"))[-1].state
    assert end.status == "mastered" and end.flagged("expert")
    assert end.check("t3k").asked == 1  # never asked twice in a row


def test_a_shown_answer_on_the_deciding_check_ends_the_target_shown() -> None:
    end = walk(POLICY, di("t4"), answers=(correct(), correct(), wrong()))[-1].state
    assert end.status == "shown" and end.flagged("retrieve")


def test_a_task_decides_a_target_that_only_runs_it() -> None:
    for result, status in (("independent", "mastered"), ("assisted", "assisted"),
                           ("shown", "shown")):
        moves = walk(POLICY, di("t10"), task=result)
        assert heard(moves) == [("ask", "T1"), ("close", "")]
        assert moves[0].stage == "practice" and moves[0].card_inputs["task"] == "T1"
        assert moves[-1].state.status == status


def test_credits_never_master_a_target() -> None:
    goal = di("t4")
    every = [shown(c.id) for check in goal.checks() for c in check.criteria]
    state = POLICY.credit(goal, None, every)
    move = drive(POLICY, goal, state)
    # Every chunk credited and the target check shown: it is asked first, never skipped.
    assert (move.check_id, move.stage) == ("t4k", "entry") and move.state.status != "mastered"


def test_moving_on_skips_what_was_left_and_keeps_what_was_shown() -> None:
    goal = di("t1")
    left = POLICY.next_move(goal, to_check(goal, "t1c2k").state, Evidence.move_on(), CLOCK)
    assert left.state.status == "skipped" and left.state.flagged("moved_on")
    assert left.state.chunk("t1c2").status == "skipped"
    assisted = answer(POLICY, goal, to_check(goal, "t1k"), partial())
    assert assisted.state.done and assisted.state.status == "assisted"
    # Asked again later as a retrieval, moving on leaves it as it was decided.
    asked = POLICY.next_move(goal, replace(assisted.state, stage="retrieval"), None, CLOCK)
    assert asked.check_id == "t1k" and asked.card_inputs["purpose"] == "retrieval"
    kept = POLICY.next_move(goal, asked.state, Evidence.move_on(), CLOCK)
    assert kept.state.status == "assisted" and kept.state.retrievals == ("skipped",)


# -- the document's own questions --------------------------------------------------------------


def test_a_document_question_that_checks_a_chunk_is_asked_word_for_word_after_it() -> None:
    goal = built(chunks=[chunk("q1c1", check=False, checked_by="q1q1"), chunk("q1c2")],
                 questions=[question("q1q1", "chunk", chunk_id="q1c1")])
    moves = walk(POLICY, goal, answers=(wrong(),))
    assert heard(moves)[:3] == [("explain", "q1c1"), ("ask", "q1q1"), ("correct", "q1c2")]
    asked_it = moves[1].card_inputs
    assert asked_it["question"] == "The document asks q1q1." and asked_it["document"] is True
    # The document's key is the answer shown, and the lesson goes on.
    assert moves[2].card_inputs["answer"]["expected"] == "The document's answer."
    assert moves[-1].state.chunk("q1c1").status == "shown"
    completed = walk(POLICY, goal, answers=(partial(),))
    assert heard(completed)[2] == ("complete", "q1c2")
    assert completed[-1].state.chunk("q1c1").status == "assisted"


def test_an_ungraded_document_question_is_acknowledged_and_is_never_evidence() -> None:
    goal = built(chunks=[chunk("q1c1", check=False, checked_by="q1q1")],
                 questions=[question("q1q1", "chunk", chunk_id="q1c1", keyed=False)])
    moves = walk(POLICY, goal)
    assert moves[2].action == "acknowledge" and not moves[2].decision.praise_allowed
    end = moves[-1].state
    assert end.check("q1q1").result == "answered" and end.chunk("q1c1").status == "taught"
    assert end.status == "taught"


def test_practice_asks_the_document_s_questions_then_its_tasks_and_mastery_last() -> None:
    task = di("t10").tasks[0].model_dump(by_alias=True)
    goal = built(
        chunks=[chunk("q1c1")],
        questions=[question("q1q2", "mastery"), question("q1q1", "practice"),
                   question("q1q3", "chunk", chunk_id="q1c1")],
        tasks=[task], target_check=intent("q1k"),
    )
    order = [ident for action, ident in heard(walk(POLICY, goal)) if action in ("ask", "advance")]
    assert order == ["q1c1k", "q1q3", "q1q1", "T1", "q1q2", "q1k", ""]


def test_the_last_keyed_mastery_question_decides_a_target_with_no_target_check() -> None:
    goal = built(chunks=[chunk("q1c1")],
                 questions=[question("q1q1", "mastery"), question("q1q2", "mastery")])
    assert walk(POLICY, goal)[-1].state.status == "mastered"
    helped = walk(POLICY, goal, answers=(correct(), correct(), partial()))
    assert helped[-1].state.status == "assisted"


# -- retrieval ------------------------------------------------------------------------------


def _retrieving(goal, status: str = "assisted") -> TargetState:
    done = walk(POLICY, goal)[-1].state
    return replace(done, status=status, stage="retrieval")


def test_retrieval_asks_the_target_check_again_in_a_new_way() -> None:
    goal = di("t1")
    move = POLICY.next_move(goal, _retrieving(goal), None, CLOCK)
    inputs = move.card_inputs
    assert (move.action, move.check_id, move.stage) == ("ask", "t1k", "retrieval")
    assert inputs["purpose"] == "retrieval" and inputs["retry"] is True
    assert inputs["retrieval_of"] == goal.display_title
    right = answer(POLICY, goal, move, correct())
    assert right.state.status == "mastered" and right.state.retrievals == ("independent",)


def test_a_retrieval_miss_is_met_once_and_never_makes_a_target_less() -> None:
    goal = di("t1")
    move = POLICY.next_move(goal, _retrieving(goal, "mastered"), None, CLOCK)
    completed = answer(POLICY, goal, move, partial())
    assert completed.action == "complete" and completed.closes
    assert completed.state.status == "mastered"
    assert completed.state.retrievals == ("assisted",)
    shown_it = answer(POLICY, goal, move, wrong())
    assert shown_it.action == "correct" and shown_it.closes
    assert shown_it.state.status == "mastered" and shown_it.state.retrievals == ("shown",)
    # An answer off the point is rephrased once, on the same retrieval.
    rephrased = answer(POLICY, goal, move, off_topic())
    assert (rephrased.action, rephrased.check_id) == ("rephrase", "t1k")
    from_assisted = POLICY.next_move(goal, _retrieving(goal, "assisted"), None, CLOCK)
    assert answer(POLICY, goal, from_assisted, wrong()).state.status == "assisted"


def test_a_target_with_no_target_check_has_nothing_to_retrieve() -> None:
    move = POLICY.next_move(di("t2"), _retrieving(di("t2")), None, CLOCK)
    assert move.action == "close" and move.state.done


# -- what is open to credit -------------------------------------------------------------------


def test_open_criteria_are_the_current_and_next_targets_undecided_ones() -> None:
    targets = list(plan("describe-image").targets)
    states = {"t1": walk(POLICY, di("t1"))[-1].state}
    states["t3"] = POLICY.credit(di("t3"), None, [shown("t3c1k.1")])
    found = POLICY.open_criteria(targets, states, "t3")
    assert {c.target_id for c in found} == {"t3", "t4", "t10"} - {"t10"}
    assert OpenCriterion("t3", "t3c1k", "t3c1", "t3c1k.2", di("t3").chunks[0].check
                         .criteria[1].says) in found
    assert not any(c.criterion_id == "t3c1k.1" for c in found)
    opening = POLICY.open_criteria(targets, {}, None, opening=True)
    assert {c.target_id for c in opening} == {"t1", "t3", "t4"}
    assert POLICY.open_criteria(targets, states, "t1") == POLICY.open_criteria(
        targets, {**states, "t1": TargetState("t1", status="mastered", stage="done")}, "t1")


# -- checkpoints and contracts --------------------------------------------------------------


def test_a_state_mid_target_round_trips_through_its_checkpoint() -> None:
    move = answer(POLICY, di("t1"), to_check(di("t1"), "t1c2k",
                  state=POLICY.credit(di("t1"), None, [shown("t1k.1")])), off_topic())
    assert move.action == "rephrase"
    saved = json.loads(json.dumps(TargetStates({"t1": move.state}).to_json()))
    assert TargetStates.from_json(saved).states == {"t1": move.state}
    assert TargetState.from_json(move.state.heard("t1c2k", "Which bar?").to_json()).check(
        "t1c2k").question_as_heard == "Which bar?"


def test_a_restore_across_policy_versions_refuses_every_state() -> None:
    state = walk(POLICY, di("t1"))[-1].state
    saved = TargetStates({"t1": state}).to_json()
    assert saved["policyVersion"] == PEDAGOGY["policyVersion"]
    for version in ("tcy.tutor.pedagogy.v2", "", None):
        assert TargetStates.from_json({**saved, "policyVersion": version}).states == {}


def test_a_saved_state_claiming_mastery_without_an_unaided_answer_is_refused() -> None:
    state = walk(POLICY, di("t1"), answers=(correct(), partial()))[-1].state
    assert state.status == "assisted"
    forged = replace(state, status="mastered")
    assert TargetState.from_json(forged.to_json()) is None
    with_help = CheckRecord("t1k", "Q?", 1, ("complete",), "independent")
    assert not with_help.valid()
    assert not ChunkRecord("t1c2", status="passed", result="assisted").valid()


def test_evidence_and_moves_refuse_what_the_policy_cannot_act_on() -> None:
    move = to_check(di("t1"), "t1c2k")
    with pytest.raises(ValueError, match="not open"):
        POLICY.next_move(di("t1"), move.state, Evidence.answer("t1k", correct()), CLOCK)
    with pytest.raises(ValueError, match="names the task and a result"):
        Evidence.task("T1", "great")
    with pytest.raises(ValueError, match="not open"):
        POLICY.next_move(di("t10"), TargetState("t10", status="in_progress", stage="practice"),
                         Evidence.task("T1", "independent"), CLOCK)
    task_open = drive(POLICY, di("t10"))
    with pytest.raises(ValueError, match="Evidence.task"):
        POLICY.next_move(di("t10"), task_open.state, Evidence.answer("T1", correct()), CLOCK)
    with pytest.raises(ValueError, match="another target"):
        POLICY.next_move(di("t1"), TargetState("t3"), None, CLOCK)
    with pytest.raises(ValueError, match="unknown stage"):
        Move("guided-ish", None, "ask", {}, TargetState("t1"))
    with pytest.raises(FrozenInstanceError):
        move.action = "close"  # type: ignore[misc]
    with pytest.raises(TypeError):
        move.card_inputs["check"] = {}  # type: ignore[index]


def test_the_policy_never_changes_the_state_it_is_given() -> None:
    move = to_check(di("t1"), "t1c2k")
    before = json.dumps(move.state.to_json(), sort_keys=True)
    for evidence in (Evidence.answer("t1c2k", partial()), Evidence.move_on(), Evidence.skip(),
                     Evidence.credits([shown("t1k.1")]), Evidence.teach_first(), None):
        POLICY.next_move(di("t1"), move.state, evidence, CLOCK)
    assert json.dumps(move.state.to_json(), sort_keys=True) == before


# -- configuration ----------------------------------------------------------------------------


def test_the_config_is_limits_json_s_credits_and_estimates() -> None:
    assert DEFAULT.lookahead_targets == PEDAGOGY["credits"]["lookaheadTargets"]
    assert dict(DEFAULT.move_seconds) == {k: float(v) for k, v in
                                          PEDAGOGY["moveSeconds"].items()}
    assert PEDAGOGY["stages"] == ["entry", "chunks", "practice", "mastery", "retrieval", "done"]
    for gone in ("practiceOrder", "illustrativePractice", "masteryStages", "remediation"):
        assert gone not in PEDAGOGY


@pytest.mark.parametrize("change", [
    {"credits": {"kinds": ["shown", "claimed"], "lookaheadTargets": -1}},
    {"moveSeconds": {"explain": 45, "example": 30, "item": 75}},
    {"entryCheck": "sometimes"},
    {"retrieval": {**PEDAGOGY["retrieval"], "statuses": ["forgotten"]}},
])
def test_a_config_the_rules_cannot_run_on_is_refused_at_start(change: dict) -> None:
    with pytest.raises(ValueError):
        PolicyConfig.from_limits({**PEDAGOGY, **change})

