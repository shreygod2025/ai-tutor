"""What the live tutor is told about how it teaches, writes and speaks (TCY academic team
feedback, 12 Nov 2026, sections B to F; the owner's decisions on each point).

Each test reads the prompt words or a card code builds, never the tutor's speech: the
behaviour is the model's, told in plain words (``tutor-behaviour-fix``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from support import _table_item, _target, blueprint, plan_of, task_plan, to_check
from tutor_agent.lesson.blueprint import BoardItem
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.live import _ink_marks
from tutor_agent.lesson.prompts import (
    JUDGE_MARK,
    KEEP_TO_THE_MEANING,
    TUTOR_SYSTEM,
    WHAT_YOU_JUDGE,
    Move,
    Profile,
    _board_spec,
    _flat,
    board_block,
    plan_profile,
    profile_line,
    self_line,
    session_header,
    task_feedback_card,
    teach_card,
    time_line,
)
from tutor_agent.limits import SESSION


def _flat_system() -> str:
    return " ".join(TUTOR_SYSTEM.split())


# -- B #2, #9: one idea a turn, one question -------------------------------------------------


def test_a_turn_teaches_one_idea_then_one_question_or_a_guided_go() -> None:
    rules = _flat_system()
    assert ("A turn teaches ONE idea, the way a good teacher does: the idea said briefly, its "
            "note going up as you say it; then shown on the material's own example, saying "
            "what to notice in it; then, only where the TURN CARD gives one, ONE question, or "
            "a guided go you do with them that nobody marks.") in rules
    assert "Never two questions in one turn, and never two ideas" in rules
    assert "A guided go is never a quiz and never a yes or no" in rules
    # The system message's own example turns keep to it: never two asks in one turn.
    examples = TUTOR_SYSTEM.split("THREE TURNS FROM ANOTHER LESSON", 1)[1]
    turns = [line for line in examples.splitlines() if line.startswith("<")]
    assert len(turns) == 3
    assert all(turn.count("[[ask") <= 1 for turn in turns)
    assert "before any teaching of it" not in examples


def test_a_check_is_one_question_that_asks_one_thing_never_its_points_listed() -> None:
    # Lab, 12 Nov 2026 (voice-di-tcy): checks were asked as lists of their criteria ("tell me
    # the main feature your eye goes to first, the overall pattern across the year, any month
    # that breaks that pattern, and one thing you would leave out").
    asking = to_check(LessonEngine(blueprint())).beat
    card = " ".join(asking.card.split())
    assert ("one question that asks one thing, whose full answer shows every point above"
            in card)
    assert ("never list them in the question ('tell me X, Y and Z'), and never ask two "
            "questions") in card
    assert ("one question that asks one thing, never the check's points listed one after "
            "another") in _flat_system()


# -- B #11: no silent board line; a table explained by what it shows -------------------------


def test_every_line_that_goes_up_is_talked_about_and_a_table_is_never_read_out() -> None:
    rules = _flat_system()
    assert "Every line that goes up is talked about in the same breath: nothing goes up silent" \
        in rules
    assert "A table is explained by what it shows, never read out" in rules
    assert "Never column by column, never cell by cell, never its layout." in rules
    assert ("The one exception is a table's row: its cells' tokens stand together right "
            "before the one sentence about that row") in rules
    card = _board_spec(_table_item())
    assert "explained by what it shows, row by row" in card
    assert "row 1: [[s1b3.1.1]] [[s1b3.1.2]] [[s1b3.1.3]] (Mother: A;" in card
    assert "cell by cell, each said" not in card


# -- B #29: the voice is a woman's, and the learner's gender is never assumed -----------------


def test_the_tutor_speaks_as_the_voice_it_has_and_never_assumes_the_learners_gender() -> None:
    assert SESSION["providers"]["speechOut"]["speakerGender"] == "female"
    rules = _flat_system()
    assert "You are a woman, and your voice is a woman's" in rules
    assert "'main samjhati hoon', 'main aapko bataungi'" in rules
    assert "'aapne sahi kaha', 'chaliye dekhte hain'" in rules
    assert "never 'aap samajh gaye' or 'aap samajh gayi'" in rules
    # A later build whose voice is a man's sets the gender beside the voice.
    male = self_line("male")
    assert "You are a man" in male and "'main samjhata hoon'" in male
    with pytest.raises(ValueError):
        self_line("robot")


# -- C #12: one statement of what the tutor can judge ----------------------------------------


def test_what_the_tutor_can_judge_is_said_once_and_the_task_feedback_points_to_it() -> None:
    assert TUTOR_SYSTEM.count(WHAT_YOU_JUDGE) == 1
    assert ("You judge what they said: its content, how it is organised, the words they "
            "chose, and anything they left out or changed") in WHAT_YOU_JUDGE
    assert "MEASURED timings" in WHAT_YOU_JUDGE
    plan = task_plan()
    target = plan.targets[1]
    task = next(t for t in target.tasks if t.spoken)
    for measured in (None, {"spokenSeconds": 21.0, "allowedSeconds": 40}):
        card = task_feedback_card(
            target, task, item=0, action="advance", verdict="correct", intent="answer",
            asked=task.instruction, answer="The chart shows three kinds of holiday.",
            measured=measured,
        )
        assert f"Talk about what they said, as {JUDGE_MARK} has it" in card
        assert "Say nothing about how anything sounded." in card
        assert "pronunciation" not in card.casefold()
        assert ("their timing as MEASURED gives it" in card) == bool(measured)


# -- E #14: a disputed fact ------------------------------------------------------------------


def test_a_disputed_fact_is_met_with_what_the_material_states_never_insisted_on() -> None:
    rules = _flat_system()
    assert ("When they question or dispute something you taught (\"that's not right\", \"my "
            "teacher said something else\"), take it seriously in a few words, then say "
            "plainly what today's material states, as what it states") in rules
    assert "never insisting, never saying it again as a rule they must accept" in rules
    # An exam rule the material does not give is never stated (the three-second rule).
    assert ("A fact about the exam or this task (how long they get, how it is scored, how "
            "many items, a rule, what the examiner does)") in rules


# -- G #21: no slash between alternatives -------------------------------------------------------


def test_no_slash_between_alternatives_on_the_board_and_none_on_a_card() -> None:
    assert ("No slash between alternatives in anything you write (a note, an example, a "
            "question's line): one to a line, or joined with 'or'") in _flat_system()
    assert " / " not in _flat("Graph or chart\nRead the title\nThen the axes")
    assert _flat("Graph or chart\nRead the title").splitlines()[1].strip() == "Read the title"


# -- D #15: one continuous board; bridges, never counters ------------------------------------


def test_the_board_is_one_page_and_a_part_is_bridged_into_never_counted() -> None:
    rules = _flat_system()
    assert "The board is one page that grows as you teach, never slides" in rules
    assert "'Now the last piece: the conclusion.'" in rules
    assert "Never ask them about the time, how long is left or what is left" in rules
    card = LessonEngine(blueprint()).opening().card
    assert "step 1 of" not in card and "step 2 of" not in card
    assert "never tell them how long is left or what is left" in time_line(4 * 60, 3)


def test_the_last_parts_first_move_says_it_is_the_last_part() -> None:
    plan = plan_of([_target("s1", "First", chunks=1), _target("s2", "Second", chunks=1)])
    moves = [
        Move(target=target, number=number, total=2, stage="teach", first=True,
             points=tuple(target.chunks[0].points), chunk_id=target.chunks[0].id)
        for number, target in enumerate(plan.targets, start=1)
    ]
    assert "This is the last part of today's lesson." not in teach_card(moves[0])
    assert "This is the last part of today's lesson." in teach_card(moves[1])


# -- F #23: a plan's highlight is lit by the tutor with its reason, never silently ------------


def test_a_plans_highlight_is_named_on_the_card_and_never_drawn_with_the_ink() -> None:
    note = BoardItem(id="s1b1", kind="note", text="Mic opens: 15 seconds to answer",
                     highlight="15 seconds")
    assert note.marks()  # the plan picked it
    assert _ink_marks(note) == []
    assert _board_spec(note) == '[[s1b1]] "Mic opens: 15 seconds to answer". KEY words: ' \
        '"15 seconds".'
    own = BoardItem(id="adhoc1", kind="note", text="Chunks beat single words",
                    highlight="single words")
    assert _ink_marks(own) == own.marks()
    rules = _flat_system()
    assert ("The KEY words a card names for a note are lit the same way, by you, in a "
            "sentence that says why they matter; nothing is lit for you.") in rules
    assert "[[circle: those words]] is for the ONE thing a question turns on" in rules


# -- the document rule (owner, 11 Nov 2026) and the plan's profile ----------------------------


def test_the_tutor_explains_the_material_naturally_and_never_passes_it_off() -> None:
    rules = _flat_system()
    assert ("you explain it naturally from what you know, the way an expert teacher does") in (
        rules
    )
    assert "never passed off as its words" in rules
    # Lab, 12 Nov 2026 (voice-di-because): explaining "what a step is for" led to a reason
    # for the exam's design ("the time is set for a short one"): that stays the material's.
    assert "Why the exam is set, timed or scored as it is stays the material's to say" in rules
    assert "no reason why the exam is set, timed or scored as it is" in " ".join(
        KEEP_TO_THE_MEANING.split())
    assert "If you are not sure the lesson says it, do not say it." not in rules
    assert ("Material with no teaching of its own (a poem, a story, a set of questions) is "
            "taught as a natural teacher teaches it") in rules


def test_a_plans_profile_says_what_the_material_is_and_how_it_is_taught() -> None:
    plan = blueprint()
    assert plan_profile(plan) is None
    assert "THE MATERIAL:" not in session_header(plan, "Asha")
    stored = {"role": "question_set", "kind": "poem",
              "approach": "Read it aloud first, then its meaning, then how it says it."}
    profiled = SimpleNamespace(**{
        name: getattr(plan, name) for name in ("title", "goal", "locale", "targets")
    }, profile=stored)
    assert plan_profile(profiled) == Profile(
        role="question_set", kind="poem",
        approach="Read it aloud first, then its meaning, then how it says it.",
    )
    header = session_header(profiled, "Asha")
    assert ("THE MATERIAL: poem (what the document is: question set). HOW IT IS TAUGHT: Read "
            "it aloud first, then its meaning, then how it says it.") in header
    # A field read from a model, an unknown role dropped, an empty profile as none.
    model = SimpleNamespace(profile=SimpleNamespace(role="novel", kind="story", approach=""))
    assert plan_profile(model) == Profile(kind="story")
    assert plan_profile(SimpleNamespace(profile={"role": "mixed"})) is None
    assert profile_line(None) == ""


# -- a list or a flow with no title: each token before its own line's words -----------------


def _rows_card(item: BoardItem) -> tuple[str, str]:
    """The item as the teaching card (``_board_spec``) and the reveal card (``board_block``)
    list it."""
    return _board_spec(item), board_block([item])


def test_each_line_token_is_listed_with_its_own_lines_words_titled_or_not() -> None:
    # Coordinator, 12 Nov 2026 (found by another lane, on tcy-prod1 too): with no title, the
    # card took the first line for the title, so [[id.1]] carried the second line's words and
    # the pen wrote each line over the next line's sentence (TCY #11, #24).
    lines = ["Read the title first", "Then the axis labels", "Last, the units"]
    titled = BoardItem(id="s1b2", kind="key_points", title="What to read", lines=lines)
    untitled = titled.model_copy(update={"title": ""})
    flow = BoardItem(id="s1b3", kind="flow", title="", steps=["Plan", "Speak", "Check"])
    for item, rows in ((titled, lines), (untitled, lines), (flow, flow.steps)):
        for card in _rows_card(item):
            for n, row in enumerate(rows, start=1):
                assert f'[[{item.id}.{n}]] "{row}"' in card, (item.id, n, card)
            assert f'"{rows[0]}", then' not in card and f'("{rows[0]}")' not in card
    for card in _rows_card(titled):
        assert '"What to read"' in card
    assert ("one with no title has no token of its own, and its first line's token puts it "
            "up") in _flat_system()
    # Written in part, the rest keeps its own numbers.
    rest = _board_spec(untitled, frozenset({"s1b2", "s1b2.1"}))
    assert '[[s1b2.2]] "Then the axis labels"' in rest and "[[s1b2.1]]" not in rest


def test_a_table_with_no_title_lists_every_column() -> None:
    table = _table_item().model_copy(update={"title": ""})
    for card in _rows_card(table):
        assert "its columns: Mother, Daughter, Speciality" in card, card
        assert '"Mother"' not in card


def test_a_picture_not_on_the_board_is_never_talked_about_or_worked_on():
    """Live, 12 Nov 2026, local session 8780da4b on tcy/int: a part with no example and no
    check told the document's own chart in words ("a chart with hotels highest in every
    region and caravans high in one of them"), which was not on the board, and its guided
    go asked the learner to pick two things from "the same chart", the answer its own
    turn had just given. The material's pictures are talked about only while they are up,
    and the guided go works only on what is in front of the learner."""
    from tutor_agent.lesson.prompts import TRY_IT

    rules = _flat(TUTOR_SYSTEM)
    assert "talked about only while it is on the board in front of them" in rules
    assert "never describe, recount or work on one that is not up" in rules
    go = _flat(TRY_IT)
    assert "a case the MATERIAL holds" not in go
    assert "never on a picture, chart, table or passage that is not on the board" in go
    assert "never on anything whose answer this turn has just said" in go


def test_a_check_with_no_case_is_asked_on_words_the_material_holds_never_an_unseen_chart():
    """Live, 12 Nov 2026, local session 8780da4b: t4c1's check had no case, and the tutor
    asked it on "the holiday accommodation chart ... dated 2010", told in words while
    the chart was not on the board, right after saying 2010 takes the past tense."""
    from tutor_agent.lesson.prompts import _instance_words

    move = SimpleNamespace(
        check={"uses": ""}, case=None, instance=None, shows=False, examples=(),
        last_words="",
    )
    words = _instance_words(move)
    assert "written on the board as you ask" in words
    assert "never one of its pictures, charts or tables unless it is on the board now" in words
    assert "never one whose answer this turn has said" in words


def test_a_question_on_a_guided_go_is_answered_and_the_go_never_put_again():
    """Live, 12 Nov 2026, local session on the bare poem (tcy/int): the learner named a
    phrase and asked about it; the tutor answered and put the same go to them again, three
    times in all. A guided go is never graded: their question was their go."""
    from tutor_agent.lesson.prompts import guide_reply_card

    target = LessonEngine(plan_of([_target("t1", "Reading the poem")])).targets[0]
    card = _flat(guide_reply_card(target, asked="Which phrase would you like to understand?",
                                  answer="Lonely as a cloud. Why is a cloud lonely?"))
    assert "never put the guided go to them again" in card
    assert "Ask it again" not in card and "put the question again" not in card
