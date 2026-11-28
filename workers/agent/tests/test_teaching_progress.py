"""Teaching and writing continue from the current position, including after recovery.

A move whose board was left part-written is taught again with only the pieces still to
write; a move that was heard is over, and its unwritten pieces never come back on the next
move's card; content already up under another id is not listed again.
"""

import asyncio

import pytest

from support import (
    _stream,
    _table_item,
    _target,
    answer,
    blueprint,
    plan_of,
    present_speech,
    repeat,
    speak,
    taught_task_plan,
    to_tasks,
)
from support import _tone_live as _live
from tutor_agent.lesson.blueprint import BlueprintV3, BoardItem
from tutor_agent.lesson.board_speech import written_aliases
from tutor_agent.lesson.engine import TRY, Beat, LessonEngine
from tutor_agent.lesson.pedagogy import Evidence
from tutor_agent.lesson.prompts import _board_spec


def _method(
    lines: list[str] | None = None, extra: list[dict] | None = None, chunks: int = 2,
) -> BlueprintV3:
    """The two-target lesson whose first chunk's point carries a note, a list (``lines``)
    and any ``extra`` board items; the first target has ``chunks`` chunks."""
    first = _target("s1", "Method", chunks=chunks)
    board = first["chunks"][0]["points"][0]["board"]
    if lines is not None:
        board[1]["lines"] = lines
    board.extend(extra or [])
    return plan_of([first, _target("s2", "Thought groups")], stated=False)


def _current(engine: LessonEngine, index: int = 0):
    """The card move at the lesson's position now: the move in flight, taught again."""
    return engine._card_move(index, engine._policy_move(index, None, peek=True))


def _again(engine: LessonEngine, index: int = 0) -> Beat:
    """The turn that teaches the move in flight again."""
    return engine._teach_beat(index, engine._policy_move(index, None, peek=True))


def _restored(engine: LessonEngine) -> LessonEngine:
    other = LessonEngine(engine.blueprint)
    other.restore(engine.snapshot())
    return other


def test_a_list_left_part_written_continues_with_only_its_unwritten_rows():
    """Rows 1-3 of a five-row list went up; the move taught again lists rows 4 and 5 only,
    no title, none of rows 1-3, says what is up is not said again and says none of its
    idea again, and the same holds across a checkpoint. The list is s1c1's, a chunk said
    in passing before s1c2 is taught."""
    engine = LessonEngine(_method([f"Pointer {n}" for n in range(1, 6)]))
    beat = engine.opening()
    assert [item.id for item in beat.board] == ["s1b1", "s1b2"]
    assert engine.reveal(beat, "s1b2") is not None
    for number in (1, 2, 3):
        assert engine.reveal(beat, f"s1b2.{number}") is not None
    for engine in (engine, _restored(engine)):
        move = _current(engine)
        assert [item.id for item in move.board] == ["s1b1", "s1b2"]
        card = _again(engine).card
        assert "[[s1b2]]" not in card and '"Three things"' not in card
        assert "already up, still to write:" in card
        assert "say none of it again" in card
        for number in (1, 2, 3):
            assert f"[[s1b2.{number}]]" not in card and f'"Pointer {number}"' not in card
        for number in (4, 5):
            assert f'[[s1b2.{number}]] "Pointer {number}"' in card
        assert move.point not in card
        later = _again(engine)
        assert engine.reveal(later, "s1b2.4") is not None
        assert engine.reveal(later, "s1b2.5") is not None
        assert "s1b2" not in {item.id for item in _current(engine).board}


def test_a_move_that_was_heard_never_requeues_its_unwritten_rows():
    """The policy owns progression: a move heard is over, and its unwritten rows are
    neither a reason to stay nor on the next move's card."""
    engine = LessonEngine(_method([f"Pointer {n}" for n in range(1, 6)]))
    beat = engine.opening()
    for token in ("s1b2", "s1b2.1", "s1b2.2", "s1b2.3"):
        assert engine.reveal(beat, token) is not None
    # Heard: s1c1 taught whole with rows 4 and 5 unwritten. It has no check of its own, so
    # its turn hands the floor back on a question that has them use it; their words are
    # met, then s1c2 is taught and its check opens.
    turn = speak(engine, beat)
    assert turn.next_beat is None and engine.pending_kind == TRY
    reply = engine.on_learner("I would start with the first pointer.")
    turn = speak(engine, reply, "INTENT: answer\nTONE: warm\nYes, start there.")
    assert turn.next_beat is not None and "s1b2" not in {i.id for i in turn.next_beat.board}
    speak(engine, turn.next_beat)
    following, _turn = answer(engine, "correct")
    assert following.then is not None and following.then.check_id == "s1q1"
    assert "s1b2" not in {item.id for item in following.board}
    card = following.card
    assert "[[s1b2" not in card and "Pointer 4" not in card and "still to write" not in card


def _several_visuals() -> LessonEngine:
    """Five visuals on the first target's one chunk, which has its check."""
    return LessonEngine(_method([f"First pointer {n}" for n in range(1, 8)], [
        {"id": "s1b3", "kind": "table", "title": "Worked comparison",
         "headers": ["Word", "Meaning"],
         "rows": [[f"Word {n}", f"Meaning {n}"] for n in range(1, 5)]},
        {"id": "s1b4", "kind": "note", "text": "Check the whole context."},
        {"id": "s1b5", "kind": "key_points", "title": "Finish", "lines": ["Check meaning"]},
    ], chunks=1))


def test_every_visual_of_a_move_is_on_its_one_card_whole_and_in_order():
    engine = _several_visuals()
    beat = engine.opening()
    assert [item.id for item in beat.board] == ["s1b1", "s1b2", "s1b3", "s1b4", "s1b5"]
    assert "one of their own" not in beat.card and "next turn" not in beat.card
    for item in beat.board:
        assert engine.reveal(beat, item.id) is not None
        for piece in range(1, item.pieces() + 1):
            assert engine.reveal(beat, f"{item.id}.{item.piece_token(piece)}") is not None
    assert not _current(engine).board
    assert not _current(_restored(engine)).board


def test_out_of_order_visible_rows_are_not_listed_again_and_hide_no_later_visual():
    engine = _several_visuals()
    engine.opening()
    item = engine.blueprint.targets[0].chunks[0].points[0].board[1]
    # A prior answer showed rows 4-6 first. The card lists only the rows still to write
    # and the visuals after the list keep their place.
    earlier = Beat("reply", "", "s1", board=(item,))
    for number in (4, 5, 6):
        assert engine.reveal(earlier, f"s1b2.{number}") is not None
    move = _current(engine)
    assert [item.id for item in move.board] == ["s1b1", "s1b2", "s1b3", "s1b4", "s1b5"]
    card = _again(engine).card
    for number in (4, 5, 6):
        assert f"[[s1b2.{number}]]" not in card
    for number in (1, 2, 3, 7):
        assert f'[[s1b2.{number}]] "First pointer {number}"' in card
    assert "[[s1b3.1.1]]" in card and "[[s1b5.1]]" in card


def test_a_question_the_learner_asked_for_carries_no_teaching_board():
    engine = _several_visuals()
    engine.opening()
    quiz = engine._quiz_here()
    # "Quiz me" while the chunk is taught: its check is asked now, with nothing of its
    # teaching board around it.
    assert quiz is not None and quiz.kind == "quiz" and quiz.then.check_id == "s1c1k"
    assert quiz.board == () and quiz.auto_reveal == () and not quiz.then.points


def test_duplicate_visual_ids_continue_only_the_content_not_already_visible():
    first = _target("s1", "Method")
    method = {"kind": "key_points", "title": "Method", "lines": ["First", "Next"]}
    first["chunks"][0]["points"][0]["board"] = [{"id": "s1b1", **method}]
    first["chunks"][1]["points"][0]["board"] = [{"id": "s1b2", **method}]
    engine = LessonEngine(plan_of([first, _target("s2", "Thought groups")], stated=False))
    engine.reveal(engine.opening(), "s1b1.1")
    recovered = _restored(engine)
    # s1c1 is taught in depth with nothing to check: its guided go comes first, then s1c2.
    go = recovered._policy_move(0, Evidence.delivered("s1c1"), peek=True)
    assert go.action == "guide" and go.ref == "s1c1:go"
    move = recovered._policy_move(0, Evidence.delivered(go.ref), peek=True, state=go.state)
    assert move.action == "explain" and move.ref == "s1c2"
    second = recovered._card_move(0, move)
    assert "s1b2.1" in second.written and "s1b2" in second.written
    assert "s1b2.1" not in recovered.revealed  # aliases need no extra checkpoint state
    card = recovered._teach_beat(0, move).card
    assert "[[s1b2.1]]" not in card and "[[s1b2.2]]" in card
    recovered.reveal(recovered._teach_beat(0, move), "s1b2.2")
    assert not recovered._card_move(0, move).board


def test_aliases_preserve_distinct_language_examples_and_different_table_grids():
    notes = [BoardItem(id="n1", kind="note", text="US"),
             BoardItem(id="n2", kind="note", text="us"),
             BoardItem(id="n3", kind="note", text="US")]
    first = _table_item()
    duplicate = first.model_copy(update={"id": "t2", "title": first.title.upper()})
    different = first.model_copy(update={"id": "t3", "headers": ["Parent", "Child", "Skill"]})
    lower = BoardItem(id="v1", kind="key_points", title="Word", lines=["US"])
    upper = lower.model_copy(update={"id": "v2", "lines": ["us"]})
    aliases = written_aliases(
        [*notes, first, duplicate, different, lower, upper],
        {"n1", first.id, f"{first.id}.1.1", lower.id, f"{lower.id}.1"},
    )
    assert "n3" in aliases and "n2" not in aliases
    assert duplicate.id in aliases and f"{duplicate.id}.1.1" in aliases
    assert different.id not in aliases and f"{different.id}.1.1" not in aliases
    assert upper.id not in aliases and f"{upper.id}.1" not in aliases


def test_a_list_title_never_hides_its_unwritten_pointers():
    engine = LessonEngine(blueprint(stated=False))
    beat = engine.opening()
    assert engine.reveal(beat, "s1b2") is not None
    assert engine.reveal(beat, "s1b2.1") is not None
    move = _current(engine)
    assert [item.id for item in move.board] == ["s1b1", "s1b2"]
    card = _again(engine).card
    assert "[[s1b2.1]]" not in card and "[[s1b2.2]]" in card
    assert "still to write" in card and move.point not in card


def test_a_table_left_part_written_lists_only_its_unwritten_cells():
    item = _table_item()
    written = frozenset({item.id, f"{item.id}.1.1", f"{item.id}.1.2"})
    card = _board_spec(item, written)
    assert "[[s1b3.1.1]]" not in card and "[[s1b3.1.2]]" not in card
    assert "[[s1b3.1.3]]" in card and "[[s1b3.2.1]]" in card
    # The grid and its headers are up: they are kept, not listed to write again.
    assert "already up, still to write:" in card and "(columns:" not in card


def test_a_live_turn_on_a_part_written_list_says_nothing_for_rows_not_reached():
    live = _live([])
    engine = live.engine
    beat = _again(engine)
    engine.reveal(beat, "s1b2")
    engine.reveal(beat, "s1b2.1")
    live.current = _again(engine)
    out = _stream(live, [
        "[[s1b2.2]] Pronunciation is the next point. ",
        "[[ask]] Which one would you practise?",
    ])
    assert "Content" not in out and "[[s1b2.1]]" not in out
    assert "[[s1b2.3]]" not in out and "Fluency" not in out  # the next card lists the row


def test_a_new_point_does_not_reteach_old_points_to_complete_the_board():
    engine = LessonEngine(blueprint(stated=False))
    speak(engine, engine.opening(), "This is the first idea. Here is why. What do you think?")
    following, _turn = answer(engine, "correct")
    assert "s1b1" not in {item.id for item in following.board}
    assert "[[s1b1]]" not in following.card
    # The first turn taught s1b1 and never wrote it: it went up whole when that turn ended,
    # so the card lists it as on the board, never as a note to write.
    assert "s1b1" in engine.revealed
    board_now = next(line for line in following.card.splitlines() if "ON THE BOARD NOW" in line)
    assert "Fluency = steady pace, not speed" in board_now


def test_piece_only_markers_commit_the_implicit_title_and_survive_recovery():
    engine = LessonEngine(blueprint(stated=False))
    beat = engine.opening()
    for number in range(1, 4):
        assert engine.reveal(beat, f"s1b2.{number}") is not None
    assert "s1b2" in engine.revealed
    assert [item.id for item in _current(_restored(engine)).board] == ["s1b1"]


def test_a_stale_line_marker_cannot_manufacture_repeated_speech():
    live = _live([])
    engine = live.engine
    engine.reveal(_again(engine), "s1b2.1")
    live.current = _again(engine)
    out = _stream(live, [
        "[[s1b2.1]] Continue. [[s1b2.2]] Pronunciation. [[ask]] Which is hardest?",
    ])
    # Nothing is said for the stale token; the board refuses it when its words play.
    assert "Content" not in out and "Continue." in out
    assert engine.reveal(live.current, "s1b2.1") is None


def test_equivalent_content_under_another_item_id_does_not_repeat_in_the_live_stream():
    live = _live([])
    engine = live.engine
    engine.reveal(_again(engine), "s1b2.1")
    # The next target's list has the same content with another compiler id.
    live.current = _again(engine, 1)
    assert "[[s2b2.1]]" not in live.current.card
    out = _stream(live, [
        "[[s2b2.1]] Continue. [[s2b2.2]] Pronunciation. [[ask]] Which is hardest?",
    ])
    assert "Content" not in out and "Continue." in out


@pytest.mark.parametrize("chunks", [
    ["[[ask]] Which is hardest? "],
    ["[[ask]] Which is hardest?", " "],
    ["[[ask]] Which is hardest?"],
    ["Which is hardest? "],
])
def test_rows_the_turn_never_reached_are_not_said_by_code(chunks):
    live = _live([])
    live.current = _again(live.engine)
    out = _stream(live, ["[[s1b2]] Three things. [[s1b2.1]] Content. ", *chunks])
    assert "Pronunciation" not in out and "Fluency" not in out
    assert out.rstrip().endswith("Which is hardest?")


def test_a_question_inside_the_turn_is_spoken_in_its_place_not_held_to_the_end():
    """A rhetorical question followed by more speech is spoken where it came, so it never
    holds the rest of the turn back."""
    live = _live([])
    live.current = _again(live.engine)
    out = _stream(live, [
        "[[s1b2]] Three things. [[s1b2.1]] Content. Why does it matter? ",
        "Because the listener needs it. [[s1b2.2]] Pronunciation. Which is hardest?",
    ])
    assert out.index("Why does it matter?") < out.index("Because the listener")
    assert out.index("Because the listener") < out.index("[[s1b2.2]] Pronunciation.")
    assert "Fluency" not in out and out.rstrip().endswith("Which is hardest?")


def test_a_stale_item_callback_generates_no_turn(monkeypatch):
    """An old listener callback for an item already past is not a turn: no card, no
    generation, nothing spoken."""
    live = _live([])
    started: list[str] = []

    async def start(card, **_kw):
        started.append(card)

    monkeypatch.setattr(live, "_start_reply", start)
    monkeypatch.setattr(live, "_engine_call", lambda _name, _text, item=None: None)
    before = live.current
    asyncio.run(live._finish_attempt("the library will be closed", "on_item_answer", item=0))
    assert started == [] and live.current is before and live._answering is None


def test_a_part_written_move_never_repeats_its_example_or_other_angle():
    """The chunk left part-written is the one that shows the document's example, which went
    up and was talked through with its teaching: taught again, its card gives neither its
    other angle nor its example, and the turn ends on its check."""
    engine = LessonEngine(_method(chunks=1))
    first = engine.opening()
    assert "EXAMPLE (" in first.card and "[[s1x1]]" in first.card
    engine.reveal(first, "s1b2.1")
    again = _again(engine)
    assert "train that never stops" not in again.card
    assert "IF IT DOES NOT LAND" not in again.card
    assert "EXAMPLE" not in again.card and again.then.instance is None
    speak(engine, again)
    assert engine.floor_open and engine.pending_check == "s1c1k"
    assert "s1x1" in engine.states["s1"].delivered


def test_a_failed_board_publish_does_not_commit_the_piece_or_its_implicit_title():
    from tutor_agent.continuous_board import ContinuousBoard

    async def run():
        class Publisher:
            def __init__(self):
                self.calls = 0

            async def publish_board(self, _commands, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise OSError("temporary transport failure")

        publisher = Publisher()
        live = _live([], blueprint(stated=False))
        live.state.document = ContinuousBoard(publisher)
        live._headed.add("s1")
        live.current = _again(live.engine)
        await live.board_token("s1b2.1")
        assert not live.state.document.commands
        assert "s1b2" not in live.engine.revealed and "s1b2.1" not in live.engine.revealed
        assert "[[s1b2.1]]" in _again(live.engine).card
        await live.board_token("s1b2.1")
        assert publisher.calls == 2 and live.state.document.commands
        assert {"s1b2", "s1b2.1"} <= live.engine.revealed

    asyncio.run(run())


def test_live_feedback_keeps_future_items_hidden_while_allowing_the_submitted_item():
    from support import feedback

    engine = LessonEngine(taught_task_plan([repeat()]))
    present = to_tasks(engine)
    turn = speak(engine, present, present_speech(present))
    speak(engine, turn.next_beat, "Press play and repeat.")
    selected, _turn = feedback(engine, "the library will be closed for repairs")
    live = _live([])
    live.engine, live.current = engine, selected
    task = selected.task
    assert live._withholds(task.items[1].key, whole=True)
    assert not live._withholds(task.items[0].key, whole=True)
