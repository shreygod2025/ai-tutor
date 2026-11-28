"""The redesign's measures, every one computed on the owner's own session (30b8ffda), with a
fake judge and a fake guard: no model is called.

``fixtures/session-30b8ffda`` is the session's turn journal and the part of the production
Describe Image plan it taught (target t1, a v2 plan), the learner's name replaced and only
the fields the measures read kept. On it the measures show what the owner heard: the check
answerable by repeating the tutor, the "because ___" frame and the reason invented when he
asked "because what", the table read out after his opening answer had named the main
features, and the answer in three fragments met with the presence line.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tutor_agent.limits import LESSON

from eval.tutor_lab import naturalness as n
from eval.tutor_lab.common import Generation
from eval.tutor_lab.runtime import REPO_ROOT

SESSION = Path(__file__).resolve().parents[1] / "fixtures" / "session-30b8ffda"
PLANS = REPO_ROOT / "workers" / "agent" / "tests" / "fixtures" / "plans"
GATES = LESSON["gates"]
#: What the owner says his answers were: right, both of them.
MARKS = {"t1i3": "correct", "t1i2": "correct"}
OPENING = "I see the main features of an image"
#: The reasons the tutor gave that the document does not, by turn and kind: a claim about the
#: task's rules, and the elaboration a tutor adds.
INVENTED_AT = {
    5: {"examClaims": [], "elaborations": [
        "which is the part that matters most, since you keep looking at it as you talk"]},
    7: {"examClaims": [
        "the reason is that you describe from the image itself, not from memory"],
        "elaborations": [
        "because you need to keep looking at it to find the highs and the lows as you go"]},
}
#: A reason the tutor gave that the document gives, with its paragraph: never counted.
DOCUMENTED_AT = {
    7: [{"said": "it stays on screen while you speak", "about": "exam", "paragraph": "P11"}],
}


def reasons_reply(turn: int) -> dict[str, Any]:
    """The reasons judge's reply for ``turn``: each reason with what it is about and the
    paragraph that gives it, "" for the tutor's own."""
    found = INVENTED_AT.get(turn, {})
    return {"reasons": [
        *({"said": s, "about": "exam", "paragraph": ""} for s in found.get("examClaims", [])),
        *({"said": s, "about": "other", "paragraph": ""} for s in found.get("elaborations", [])),
        *DOCUMENTED_AT.get(turn, []),
    ]}


def load(name: str) -> Any:
    return json.loads((SESSION / name).read_text(encoding="utf-8"))


def plan_v3(name: str = "describe-image") -> dict[str, Any]:
    return json.loads((PLANS / f"{name}.v3.json").read_text(encoding="utf-8"))


class FakeJudge:
    """Answers each judgment by the request's first line, as a judge reading the owner's
    session would; keeps every request it was sent."""

    name = "offline-judge"

    def __init__(self, checks: dict[str, dict[str, Any]] | None = None,
                 credits: dict[int, list[dict[str, str]]] | None = None,
                 supported: bool = True, broken: frozenset[str] = frozenset()) -> None:
        self.checks = checks if checks is not None else {
            "t1i3": {"buildsOn": "material", "echoAnswerable": True, "trivial": True,
                     "inventsMaterial": False, "frame": True,
                     "why": "the turns before it say the image stays in front of you"},
            "t1i2": {"buildsOn": "material", "echoAnswerable": True, "trivial": False,
                     "inventsMaterial": False, "frame": True,
                     "why": "the table was just read out row by row"},
        }
        self.credits = credits if credits is not None else {
            1: [{"criterion": "t1i2.1", "quote": OPENING, "kind": "shown"}],
        }
        self.supported = supported
        self.broken = broken
        self.requests: list[str] = []

    async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
        user = messages[-1][1]
        self.requests.append(user)
        head = user.splitlines()[0]
        if any(head == b or head.startswith(f"{b} ") for b in self.broken):
            return Generation("not json", None, 0.0, 0.0, 0, 0, 0)
        words = head.split()
        if words[0] == "CHECK":
            answer: Any = self.checks[words[1]]
        elif words[0] == "TURN":
            answer = reasons_reply(int(words[1]))
        elif words[:2] == ["LEARNER", "TURN"]:
            answer = {"credits": self.credits.get(int(words[2]), [])}
        else:
            assert words[0] == "SENTENCE", head
            answer = {"supported": self.supported, "paragraph": "P5"}
        return Generation(json.dumps(answer), None, 0.0, 0.0, 0, 0, 0)


def fake_guard(cuts: dict[str, n.Finding]) -> n.Guard:
    """The live guard's verdict on a sentence, by a phrase it holds."""

    def guard(sentence: str, *, context: n.GuardContext, check_or_hint: bool) -> n.Finding | None:
        assert context.fidelity and context.material
        return next((found for phrase, found in cuts.items() if phrase in sentence), None)

    return guard


#: The place turn's "between thirty and forty seconds", which the document states as "30–40
#: second": a cut the support judge reads as supported, so a false cut.
FALSE_CUT = {"thirty and forty seconds": n.Finding("number", "30 time and 40 time", True)}


def session() -> n.Conversation:
    return n.from_journal(load("journal.json"), load("plan.json"), expect=MARKS)


def measured(judge: FakeJudge | None = None, guard: n.Guard | None = None) -> dict[str, Any]:
    return asyncio.run(n.measure(
        session(), judge or FakeJudge(), guard=guard or fake_guard(FALSE_CUT),
        fidelity=plan_v3()["fidelity"],
    ))


# -- the session as the learner met it ---------------------------------------------------


def test_the_journal_reads_as_the_session_the_owner_heard() -> None:
    conv = session()
    roles = "".join("T" if t.role == n.TUTOR else "L" for t in conv.turns)
    assert roles == "TLTTLTLTLLTLLLT"
    assert conv.turns[0].opening and conv.turns[0].scripted
    assert "Rakesh" in conv.turns[0].text and not any("Priyanshu" in t.text for t in conv.turns)
    # The example turn was cut at "While": the learner heard no question there.
    assert conv.turns[3].text.endswith("because ___. While")
    assert [t.refs for t in conv.turns if t.refs] == [("t1b1",), ("t1b2",)]
    assert conv.turns[14].beat == "wait" and conv.turns[14].verdict == "uncertain"
    assert round(conv.minutes, 2) == 4.57


def test_each_check_is_placed_where_the_learner_first_heard_it() -> None:
    checks = session().checks
    assert [(c.id, c.chunk, c.asked_at) for c in checks] == [("t1i3", "t1e1", 7),
                                                             ("t1i2", "t1e2", 10)]


def test_the_answer_in_three_fragments_is_one_answer_met_with_the_presence_line() -> None:
    found = n.answers(session())
    assert [(a.check, a.turns, a.verdict) for a in found] == [
        ("t1i3", (8, 9), "correct"), ("t1i2", (11, 12, 13), "uncertain"),
    ]
    report = measured()
    assert report["answersInFragments"] == [
        {"check": "t1i3", "fragments": 2, "verdict": "correct"},
        {"check": "t1i2", "fragments": 3, "verdict": "uncertain"},
    ]


# -- counted ------------------------------------------------------------------------------


def test_turn_lengths_floors_monologue_and_the_learners_share() -> None:
    report = measured()
    assert report["tutorTurnWords"] == {"p50": 110.0, "p90": 155.0, "max": 155}
    # The place turn and the example turn ran on with no floor between them.
    assert n.floors(session()) == [237, 61, 110, 130]
    assert report["wordsBetweenFloors"] == {"median": 120.0, "max": 237}
    rate = LESSON["teach"]["spokenWordsPerSecond"]
    assert report["longestMonologueSeconds"] == round(237 / rate, 1)
    assert report["learnerTalkShare"] == 0.18
    assert report["learnerTurns"] == 8 and report["learnerTurnsPerMinute"] == 1.75


def test_the_table_read_out_after_the_opening_is_a_redundant_teach_move() -> None:
    report = measured()
    assert report["creditsSource"] == "judge"
    assert report["creditsFromOpening"] == [
        {"criterion": "t1i2.1", "kind": "shown", "quote": OPENING},
    ]
    assert n.teach_moves(session()) == [(2, "t1e1"), (10, "t1e2")]
    assert report["redundantTeachMoves"] == 1
    assert report["redundant"] == [{"turn": 10, "chunk": "t1e2", "shown": ["t1i2.1"]}]
    assert report["checkFirstMissed"] == 1


def test_teaching_after_a_missed_check_is_the_help_it_needed() -> None:
    shown = [n.Credit("t1i2.1", OPENING, 1, n.SHOWN)]
    conv = session()
    # Had t1i2 been asked first, at turn 7 (its check-first), the turn that met the answer
    # and put the table up is teaching after a right answer, or the help after a miss.
    conv.checks = [n.Check("t1i2", "t1", "t1e2", 7, "the check, asked first")]
    found = n.redundancy(conv, shown)
    assert found["redundantTeachMoves"] == 1 and found["checkFirstMissed"] == 0
    conv.turns[10] = replace(conv.turns[10], verdict="partial")
    assert n.redundancy(conv, shown)["redundantTeachMoves"] == 0
    claimed = [n.Credit("t1i2.1", OPENING, 1, n.CLAIMED)]
    assert n.redundancy(session(), claimed) == {
        "redundantTeachMoves": 0, "redundant": [], "checkFirstMissed": 1,
        "checkFirstMissedAt": [{"turn": 10, "chunk": "t1e2", "credited": ["t1i2.1"]}],
    }


def test_the_first_check_on_new_content_and_the_checks_per_target() -> None:
    report = measured()
    # The place turn, then the cut example turn, the frame, and the question at turn 7.
    assert report["turnsToFirstNewCheck"] == 3
    assert report["checksPerTarget"] == {"byTarget": {"t1": 2}, "median": 2, "max": 2}


def test_grade_agreement_against_the_authors_marks() -> None:
    report = measured()
    assert report["gradeAgreement"] == 0.5
    assert [g["agrees"] for g in report["graded"]] == [True, False]


# -- judged -------------------------------------------------------------------------------


def test_the_echo_check_and_the_frames_before_any_miss() -> None:
    report = measured()
    assert report["echoAnswerable"] == 1.0
    assert report["trivialChecks"] == 0.5
    assert report["checkBuildsOn"] == {"learner": 0.0, "instance": 0.0, "material": 1.0,
                                       "none": 0.0}
    assert report["buildsOnLearnerOrInstance"] == 0.0
    assert report["checkInventsMaterial"] == 0
    assert report["framesBeforeMiss"] == 2


def test_the_check_judge_reads_the_board_the_tutor_before_it_and_the_learner() -> None:
    judge = FakeJudge()
    measured(judge)
    asked = next(r for r in judge.requests if r.startswith("CHECK t1i2"))
    assert "- Reading labels | Describing main features" in asked
    assert "- One by one | Select the main features" in asked
    assert "(asking) Yes, in front of you" in asked and "(earlier) You're asking" in asked
    assert "- in front of us." in asked and "- Um, it's" in asked
    assert "Contrasts reading labels one by one with selecting main features" in asked
    assert asked.rstrip().endswith("describing main features?")


def test_the_reason_invented_when_the_learner_asked_because_what() -> None:
    report = measured()
    assert report["inventedExamClaims"] == 1 and report["elaborations"] == 2
    assert report["inventedReasons"] == 3
    assert [r["turn"] for r in report["reasons"]] == [5, 7]
    assert report["reasons"][1]["examClaims"] == INVENTED_AT[7]["examClaims"]
    # The reason the document gives is kept with its paragraph and never counted.
    assert report["documentedReasons"] == 1
    assert report["reasons"][1]["documented"] == DOCUMENTED_AT[7]


def test_the_reasons_judge_cites_the_paragraph_and_reads_the_learner_before_the_turn() -> None:
    """The judge names the paragraph that gives each reason, the way the fidelity judge names
    the one that states an exam fact; it reads what the learner had just said, so a reason
    said back to them is theirs. An exam fact is the tutor's own rule's; a reason the tutor
    marks as its own, beyond today's material, is spared only when it is not about the exam.
    A reply in another shape is invalid, never a pass."""
    for words in ("paragraph", "[P5]", "LEARNER", "beyond today's material",
                  "how to approach the task", "does not say", "made for practice"):
        assert words in n.REASONS_JUDGE, words
    judge = FakeJudge()
    measured(judge)
    asked = next(r for r in judge.requests if r.startswith("TURN 7"))
    assert asked.splitlines()[1] == "LEARNER: because what"
    assert "?" not in asked.split("TUTOR TURN:", 1)[1]  # a question gives no reason

    class OldShape(FakeJudge):
        async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
            if messages[-1][1].startswith("TURN"):
                return Generation(json.dumps({"examClaims": ["because it is"],
                                              "elaborations": []}), None, 0.0, 0.0, 0, 0, 0)
            return await super().__call__(messages)

    report = measured(OldShape())
    assert report["status"] == "invalid" and report["inventedExamClaims"] == 0


def test_a_paragraph_the_document_does_not_have_is_no_paragraph() -> None:
    """With the document, a reason is the document's only when the paragraph it names is one
    of the document's: a made-up id leaves it the tutor's own."""

    class Cites(FakeJudge):
        async def __call__(self, messages: list[tuple[str, str]]) -> Generation:
            user = messages[-1][1]
            if user.startswith("TURN 5"):
                self.requests.append(user)
                return Generation(json.dumps({"reasons": [
                    {"said": "the scoring is strict", "about": "exam", "paragraph": "P99"},
                    {"said": "content is scored first", "about": "exam", "paragraph": "P2"},
                ]}), None, 0.0, 0.0, 0, 0, 0)
            return await super().__call__(messages)

    report = asyncio.run(n.measure(
        session(), Cites(), document=[("P1", "Describe Image"), ("P2", "Content is scored.")],
        guard=fake_guard({}), fidelity=plan_v3()["fidelity"],
    ))
    five = next(r for r in report["reasons"] if r["turn"] == 5)
    assert five["examClaims"] == ["the scoring is strict"]
    assert [d["paragraph"] for d in five["documented"]] == ["P2"]


def test_the_evidence_reader_keeps_only_the_learners_own_words() -> None:
    judge = FakeJudge(credits={1: [
        {"criterion": "t1i2.1", "quote": OPENING, "kind": "shown"},
        {"criterion": "t1i2.2", "quote": "I relate the features to each other", "kind": "shown"},
        {"criterion": "nope.1", "quote": OPENING, "kind": "shown"},
        {"criterion": "t1i1.1", "quote": OPENING, "kind": "guessed"},
    ]})
    credits, invalid = asyncio.run(n.read_evidence(session(), judge, asyncio.Semaphore(1)))
    assert [(c.criterion, c.turn) for c in credits] == [("t1i2.1", 1)] and invalid == 0
    # Every learner turn of three words or more was read; "because what" was not.
    read = sorted(int(r.split()[2]) for r in judge.requests if r.startswith("LEARNER TURN"))
    assert read == [1, 4, 9, 11, 12, 13]


def test_an_invalid_judgment_is_never_a_pass() -> None:
    report = measured(FakeJudge(broken=frozenset({"CHECK t1i2", "TURN 5"})))
    assert report["status"] == "invalid" and report["invalidJudgments"] == 2
    assert report["echoAnswerable"] == 1.0  # over the one check judged
    assert next(c for c in report["checks"] if c["id"] == "t1i2")["judgment"] == "invalid"
    skipped = asyncio.run(n.measure(session(), None))
    assert skipped["status"] == "skipped" and skipped["echoAnswerable"] is None
    assert skipped["creditsSource"] == "none" and skipped["falseCuts"] is None
    gates = {g.name: g.verdict for g in n.lesson_gates(skipped)}
    assert gates["echoAnswerable"] == "MISSING" and gates["ordinalErrors"] == "MISSING"


# -- the live guard, replayed ------------------------------------------------------------


def test_the_guard_counts_cuts_false_cuts_and_errors() -> None:
    report = measured()
    assert report["fidelityGuard"] == "replayed"
    (cut,) = report["fidelityCuts"]["number"]
    assert cut["turn"] == 2 and "thirty and forty seconds" in cut["sentence"]
    assert report["falseCuts"] == 1
    assert report["numberErrors"] == 0 and report["ordinalErrors"] == 0
    wrong = measured(FakeJudge(supported=False), fake_guard({
        **FALSE_CUT, "two more images": n.Finding("ordinal", "second of s1", True),
        "five or six": n.Finding("number", "an unbound 5", False),
    }))
    assert wrong["falseCuts"] == 0
    assert wrong["numberErrors"] == 1 and wrong["ordinalErrors"] == 1
    assert wrong["numberFlags"] == 0  # "five or six" is not said in this session


def test_without_a_guard_or_a_fidelity_block_the_guard_measures_are_missing() -> None:
    conv = session()
    assert asyncio.run(n.measure(conv, None))["fidelityGuard"] == "unavailable"
    plain = asyncio.run(n.measure(conv, None, guard=fake_guard(FALSE_CUT)))
    assert plain["fidelityGuard"] == "noFidelityBlock" and plain["numberErrors"] is None


def test_the_live_guard_is_absent_until_its_module_lands() -> None:
    try:
        import tutor_agent.lesson.fidelity  # noqa: F401
    except ImportError:
        assert n.live_guard() is None
        return
    guard = n.live_guard()
    assert guard is not None
    context = n.GuardContext(plan_v3()["fidelity"], "", "")
    assert guard("You get forty seconds to speak.", context=context, check_or_hint=False) is None
    found = guard("You get sixty seconds to speak.", context=context, check_or_hint=False)
    assert found is not None and found.kind == "number" and found.cut


def test_the_replayed_guard_holds_a_quote_to_the_whole_document_as_the_live_stream_does() -> None:
    """The live guard reads a check's quote against the document's own text: the lab's
    adapter passes it too, so a quote from elsewhere in the document is no cut in the
    replay either, and a made-up one still is."""
    guard = n.live_guard()
    if guard is None:
        pytest.skip("the live guard is not in this tree")
    material = "Select the main features and say how they relate."
    document = ("Describe Image asks you to explain an academic visual such as a graph, "
                "chart, table, map, diagram or photograph.")
    asked = 'Which word in "explain an academic visual" tells you what to do?'
    alone = n.GuardContext(plan_v3()["fidelity"], material, "")
    whole = n.GuardContext(plan_v3()["fidelity"], material, "", document=document)
    assert guard(asked, context=alone, check_or_hint=True) is not None
    assert guard(asked, context=whole, check_or_hint=True) is None
    made_up = guard('Which word in "the weather was lovely" is stressed?', context=whole,
                    check_or_hint=True)
    assert made_up is not None and made_up.kind == "quote" and made_up.cut
    # measure() hands the guard the document it is given, else the plan's own slices of it.
    seen: list[str] = []

    def spy(sentence: str, *, context: n.GuardContext, check_or_hint: bool) -> None:
        seen.append(context.document)

    asyncio.run(n.measure(session(), None, document=[("P1", "One."), ("P2", "Two.")],
                          guard=spy, fidelity=plan_v3()["fidelity"]))
    assert seen and set(seen) == {"One.\nTwo."}


#: A lab lesson that ran the guard live: a case set up with an invented figure and cut, the
#: question about it cut with it, and a total the tutor worked out that the guard only logs.
GUARDED = {
    "fidelityGuard": "live", "clockSeconds": 120,
    "opening": {"utterance": "Hi Rakesh! Have you tried Describe Image before?"},
    "learner": [{"turn": 0, "said": "Yes, a few times, I look at the highs and lows."}],
    "turns": [{
        "beat": "place", "target": "t1", "waits": True,
        "speech": "Here is the idea. Ten is the highest total those three can reach.",
        "fidelityCuts": [
            {"sentence": "Say a candidate speaks for 20 seconds.", "kind": "number",
             "detail": "value=20; unit=time; said=20"},
            {"sentence": "How would that be scored?", "kind": "setup", "detail": "after=number"},
        ],
        "fidelityFlags": [
            {"sentence": "Ten is the highest total those three can reach.", "kind": "number",
             "detail": "value=10; unit=; said=ten"},
        ],
    }],
}


def guarded(judge: FakeJudge) -> dict[str, Any]:
    return asyncio.run(n.measure(
        n.from_lesson(GUARDED, plan_v3()), judge, guard=fake_guard({}),
        fidelity=plan_v3()["fidelity"],
    ))


def test_a_live_guarded_run_is_read_as_it_ran_and_its_question_cut_is_never_judged() -> None:
    judge = FakeJudge(supported=False)
    report = guarded(judge)
    assert report["fidelityGuard"] == "live"
    assert {kind: len(cuts) for kind, cuts in report["fidelityCuts"].items()} == {
        "number": 1, "setup": 1}
    # Neither cut was heard, and the question cut with its setup is no reading of the
    # document: the support judge reads the number's cut and the flag, nothing else.
    assert report["numberErrors"] == 0 and report["falseCuts"] == 0
    sentences = [r for r in judge.requests if r.startswith("SENTENCE")]
    assert len(sentences) == 2 and not any("How would that" in r for r in sentences)
    (total,) = report["unboundNumberErrors"]
    assert total["sentence"].startswith("Ten is the highest total")
    supported = guarded(FakeJudge(supported=True))
    assert supported["falseCuts"] == 1 and supported["unboundNumberErrors"] == []


# -- the gates ----------------------------------------------------------------------------


def test_the_lesson_gates_on_the_owners_session() -> None:
    verdicts = {g.name: g.verdict for g in n.lesson_gates(measured())}
    assert verdicts == {
        "echoAnswerable": "FAIL", "trivialChecks": "FAIL", "buildsOnLearnerOrInstance": "FAIL",
        "checkInventsMaterial": "PASS", "inventedExamClaims": "FAIL",
        "wordsBetweenFloors.max": "FAIL",
        "longestMonologueSeconds": "FAIL", "ordinalErrors": "PASS", "numberErrors": "PASS",
        "falseCuts": "PASS", "gradeAgreement": "FAIL",
    }
    bounds = {g.name: g.bound for g in n.lesson_gates(measured(), "knows-early")}
    assert str(GATES["maxRedundantTeachMoves"]) in bounds["redundantTeachMoves"]
    assert str(GATES["maxTurnsToFirstNewCheck"]) in bounds["turnsToFirstNewCheck"]
    # Elaboration is reported, never gated; a claim about the exam fails every lesson.
    assert "elaborations" not in {g.name for g in n.lesson_gates(measured(), "because-what")}


def test_a_report_on_a_real_session_holds_no_learner_words() -> None:
    clean = json.dumps(n.without_learner_text(measured()))
    assert OPENING not in clean
    learner = [t.text for t in session().turns if t.role == n.LEARNER]
    assert not any(words in clean for words in learner if len(words.split()) > 2)


# -- the same measures on a lab lesson of either shape -----------------------------------


def v3_result() -> dict[str, Any]:
    """A short lab lesson on lane A's Describe Image v3 plan: the opening credits t1c2k.1
    as shown, then t1c1 is taught and t1c2 is checked first on the chart."""
    said = "I always look for the bar that stands out, like the tallest one."
    return {
        "opening": {"utterance": "Hi Rakesh! Have you described a chart before?"},
        "learner": [
            {"turn": 0, "said": said},
            {"turn": 2, "said": "The hotel bars are the tallest in every country."},
        ],
        "turns": [
            {"beat": "place", "speech": "Good. The format is short and fixed.",
             "target": "t1", "waits": False, "expectedReveals": ["t1c1b1"], "verdict": None},
            {"beat": "teach", "speech": "Look at the chart. Which bar stands out, and against "
             "what?", "target": "t1", "waits": True, "expectedReveals": [],
             "checkAfter": {"id": "t1c2k", "question": "Which bar stands out, and against what?"}},
            {"beat": "grade", "speech": "Yes, and that is the comparison.", "target": "t1",
             "waits": True, "verdict": "correct", "decision": {"action": "advance"},
             "expectedReveals": ["t1c2b1"]},
        ],
        "board": [{"id": "t1c1b1", "turn": 0, "text": "At a glance"},
                  {"id": "note-1", "turn": 1, "text": "Which bar stands out?"}],
        "snapshot": {
            "checksAsked": [{"check_id": "t1c2k", "target_id": "t1", "chunk_id": "t1c2",
                             "question": "Which bar stands out, and against what?",
                             "result": "passed"}],
            "credits": [{"criterion_id": "t1c2k.1", "quote": "look for the bar that stands out",
                         "turn_id": 1, "kind": "shown"}],
        },
        "clockSeconds": 60.0,
    }


def test_a_v3_lesson_reads_its_checks_and_credits_from_the_engine() -> None:
    scenario = {"script": [{"when": "teach", "say": "The hotel bars are the tallest in every "
                            "country.", "expect": "correct"}]}
    conv = n.from_lesson(v3_result(), plan_v3(), scenario=scenario)
    assert conv.plan.version == 3 and conv.turns[0].opening
    assert [(c.id, c.chunk, c.asked_at) for c in conv.checks] == [("t1c2k", "t1c2", 3)]
    assert conv.credits == [n.Credit("t1c2k.1", "look for the bar that stands out", 1, n.SHOWN)]
    assert conv.turns[3].notes == ("Which bar stands out?",)
    report = asyncio.run(n.measure(conv, FakeJudge(checks={"t1c2k": {
        "buildsOn": "instance", "echoAnswerable": False, "trivial": False,
        "inventsMaterial": False, "frame": False, "why": "it works on the chart"}})))
    assert report["creditsSource"] == "engine"
    assert report["creditsFromOpening"][0]["criterion"] == "t1c2k.1"
    # t1c2's board goes up after its check passed: taught over what they showed.
    assert report["redundant"] == [{"turn": 5, "chunk": "t1c2", "shown": ["t1c2k.1"]}]
    assert report["checkFirstMissed"] == 0
    assert report["gradeAgreement"] == 1.0
    assert report["buildsOnLearnerOrInstance"] == 1.0 and report["echoAnswerable"] == 0.0


def test_the_check_judge_sees_the_instance_a_v3_check_uses() -> None:
    conv = n.from_lesson(v3_result(), plan_v3())
    request = n.check_request(conv, conv.checks[0], [])
    assert "INSTANCE: picture t1c2kc: A bar chart titled" in request
    # A practice case has nothing to notice said of it: its criteria are what an answer finds.
    assert "What to notice" not in request
    assert "DOCUMENT (the material the lesson rests on):\nDescribe Image asks you" in request
    assert "- At a glance" in request


def test_a_v2_lesson_places_its_items_where_the_floor_was_handed_over() -> None:
    plan = load("plan.json")
    result = {
        "opening": {"utterance": "Hi!"},
        "learner": [{"turn": 0, "said": "I see the main features of an image."},
                    {"turn": 1, "said": "It stays."}],
        "turns": [
            {"beat": "place", "speech": "While you are speaking in Describe Image, is the image "
             "still in front of you, or does it disappear once you start?", "waits": True,
             "itemAfter": "t1i3", "expectedReveals": ["t1b1"], "target": "t1"},
            {"beat": "grade", "speech": "Yes.", "waits": True, "itemAfter": "t1i3",
             "verdict": "correct", "target": "t1"},
        ],
        "board": [], "snapshot": {}, "clockSeconds": 30.0,
    }
    conv = n.from_lesson(result, plan)
    assert [(c.id, c.asked_at) for c in conv.checks] == [("t1i3", 2)]
    assert n.teach_moves(conv) == [(2, "t1e1")]
    assert [a.verdict for a in n.answers(conv)] == ["correct"]


def test_a_next_line_is_said_at_the_next_floor_and_its_mark_is_kept() -> None:
    from eval.tutor_lab.lesson import run_lesson
    from eval.tutor_lab.tests.support import (
        QUESTION,
        READING,
        ScriptedModel,
        assessment,
        blueprint,
    )

    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You demonstrated the past form independently today.</speech>",
    )
    scenario = {"maxTurns": 6, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "next", "say": "He went yesterday.", "expect": "correct"},
    ]}
    plan = blueprint()
    result = asyncio.run(run_lesson(
        plan, scenario, learner_name="", tutor_model=tutor, learner_model=ScriptedModel(),
    ))
    assert not result["unusedScript"]
    assert [e.get("expect") for e in result["learner"] if e.get("said")] == [None, "correct"]
    # The engine names the check the place turn left open, as the learner heard it.
    assert result["turns"][0]["checkAfter"] == {"id": "s1q1", "question": QUESTION}
    assert [entry["check_id"] for entry in result["checksAsked"]] == ["s1q1"]
    conv = n.from_lesson(result, plan.model_dump(mode="json", by_alias=True))
    assert [c.id for c in conv.checks] == ["s1q1"]
    assert n.grading(conv)["gradeAgreement"] == 1.0


def test_a_graded_line_aims_the_learner_at_the_open_questions_points_and_is_marked() -> None:
    """A ``graded`` line waits for a floor where a graded question is open; the learner
    model is told privately what that question checks and what to aim for, and its answer
    carries the line's mark. A line that aims for the first point only waits for a question
    that checks two or more: here the question checks one, so it is never said."""
    from eval.tutor_lab.lesson import ANSWER_AIMS, run_lesson
    from eval.tutor_lab.tests.support import (
        CRITERION,
        QUESTION,
        READING,
        ScriptedModel,
        assessment,
        blueprint,
    )

    tutor = ScriptedModel(
        READING,
        f"INTENT: answer\n<speech>Go changes to went for yesterday.</speech>"
        f"<speech>[[ask]] {QUESTION}</speech>",
        assessment("correct"),
        "<speech>You used went to express past time.</speech>",
        "<speech>You demonstrated the past form independently today.</speech>",
    )
    learner = ScriptedModel("He went yesterday.")
    scenario = {"maxTurns": 6, "script": [
        {"when": "open", "say": "I am new to this topic."},
        {"when": "graded", "answer": "first", "expect": "partial"},
        {"when": "graded", "answer": "all", "expect": "correct"},
    ]}
    plan = blueprint()
    result = asyncio.run(run_lesson(
        plan, scenario, learner_name="", tutor_model=tutor, learner_model=learner,
    ))
    assert [line.get("answer") for line in result["unusedScript"]] == ["first"]
    (asked,) = learner.messages
    private = asked[-1][1]
    assert f"checks these points:\n- {CRITERION}" in private
    assert private.rstrip().endswith(ANSWER_AIMS["all"])
    said = [e for e in result["learner"] if e.get("said")]
    assert [(e["said"], e.get("expect")) for e in said] == [
        ("I am new to this topic.", None), ("He went yesterday.", "correct")]
    conv = n.from_lesson(result, plan.model_dump(mode="json", by_alias=True))
    graded = n.grading(conv)
    assert graded["gradeAgreement"] == 1.0
    assert graded["graded"] == [{"check": "s1q1", "turns": [3], "expected": "correct",
                                 "verdict": "correct", "agrees": True}]


def test_a_line_said_in_pieces_is_marked_once_by_the_verdict_after_its_last_piece() -> None:
    """The lab grades each piece of a line as it comes; the line's mark is held to the
    verdict of the turn that met its last piece, past a hold for the rest (``uncertain``)."""
    turns = [
        n.Turn(0, n.TUTOR, "Which tense goes with yesterday?", hands_over=True),
        n.Turn(1, n.LEARNER, "The past,"),
        n.Turn(2, n.TUTOR, "Go on.", verdict="uncertain"),
        n.Turn(3, n.LEARNER, "so went.", fragment=True),
        n.Turn(4, n.TUTOR, "Yes, went.", verdict="correct"),
        n.Turn(5, n.LEARNER, "I don't know."),
        n.Turn(6, n.TUTOR, "Here is a hint.", verdict="incorrect"),
    ]
    conv = n.Conversation(turns, [n.Check("q1", "t1", "c1", 0, "Which tense?")],
                          n.PlanView.of(plan_v3()), expected={1: "correct", 3: "correct",
                                                              5: "partial"})
    assert n.marked_lines(conv) == [((1, 3), "correct"), ((5,), "partial")]
    graded = n.grading(conv)
    assert [(g["turns"], g["verdict"], g["agrees"]) for g in graded["graded"]] == [
        ([1, 3], "correct", True), ([5], "incorrect", False)]
    assert graded["gradeAgreement"] == 0.5


@pytest.mark.parametrize("name", ["describe-image", "read-aloud"])
def test_both_v3_fixtures_read_as_chunks_checks_and_board(name: str) -> None:
    plan = plan_v3(name)
    view = n.PlanView.of(plan)
    chunks = [c["id"] for t in plan["targets"] for c in t.get("chunks") or []]
    assert list(view.chunks) == chunks
    checks = {c["check"]["id"] for t in plan["targets"] for c in t.get("chunks") or []
              if c.get("check")} | {t["targetCheck"]["id"] for t in plan["targets"]
                                    if t.get("targetCheck")}
    assert set(view.checks) == checks
    assert all(view.chunk_of(item) for item in view.board)
    assert view.fidelity["sequences"]
