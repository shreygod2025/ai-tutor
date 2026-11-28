"""A selected support action cannot write the next teaching move's board."""

from support import QUESTION, judgment, start
from support import past_tense_plan as plan
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn


def _with_a_future_target() -> BlueprintV3:
    """The past-tense lesson and a target after it whose first chunk's point writes a
    note."""
    document = plan().model_dump(by_alias=True)
    document["targets"].append({
        "id": "future", "kind": "know", "capability": "Name a future action",
        "evidence": "Says which word makes an action future", "focus": "meaning",
        "displayTitle": "Future actions", "sources": [{"blockId": "P2", "role": "teach"}],
        "chunks": [{
            "id": "futurec1",
            "points": [{
                "id": "futurec1p1", "text": "Tomorrow describes a future action.",
                "cites": ["P2"],
                "board": [{"id": "future-note", "kind": "note", "text": "Future actions"}],
            }],
            "material": {"blockIds": ["P2"], "text": "Tomorrow describes a future action."},
        }],
    })
    document["sections"].append({
        "blockIds": ["P2"], "heading": "Future actions", "treatment": "in_depth",
        "reason": "What the lesson teaches next.", "targetIds": ["future"],
    })
    return BlueprintV3.model_validate(document)


def test_a_rephrase_rejects_a_future_board_note_even_before_the_handover() -> None:
    engine = LessonEngine(_with_a_future_target())
    start(engine)
    proposed = engine.on_learner("He go yesterday.")
    selected = accept_assessment(engine, proposed, judgment(engine, proposed, "incorrect",
                                                            reason="off_topic"))
    assert selected.decision is not None and selected.decision.action == "rephrase"
    assert not any(note.id == "future-note" for note in selected.board)
    finished = finish_turn(
        engine, selected,
        f"TONE: encourage\n[[future-note]] Think of yesterday. [[ask]] {QUESTION}",
    )
    assert "future-note" in finished.rejected_tokens
    assert not any(note.id == "future-note" for note in finished.reveals)
    record = engine.states["past"].check("past-check")
    assert engine.index == 0 and record is not None and record.attempts == 1
    assert engine.floor_open and engine.pending_check == "past-check"
