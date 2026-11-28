"""A right answer kept for the recap and the notes keeps the question it answered.

Live, 5 Nov 2026 (session c97eccc0): the notes' "In your own words, and right" quoted "The
route, so the order I'll speak in, and my first sentence ready to go." with nothing to say
what it answered; the check it was filed under had been reopened under a question of the
tutor's own about planning, and the sheet showed that check's case and its Option B key.
The learner's words are kept with the question as they heard it (``Echo.asked``), so the
sheet quotes each right answer under its own question.
"""

from __future__ import annotations

import json

from support import ANSWER, answer, blueprint, to_check
from tutor_agent.lesson.engine import LessonEngine


def test_a_kept_answer_carries_the_question_it_answered_through_a_restore() -> None:
    engine = LessonEngine(blueprint())
    to_check(engine)
    asked = engine.pending_question
    assert asked
    answer(engine, "correct")
    echo = engine.echoes[-1]
    assert echo.right and echo.said == ANSWER and echo.asked == asked

    saved = json.loads(json.dumps(engine.snapshot()))
    assert saved["echoes"][-1]["asked"] == asked
    restored = LessonEngine(engine.blueprint)
    restored.restore(saved)
    assert restored.echoes == engine.echoes
    # A checkpoint written before answers kept their question restores with none.
    for kept in saved["echoes"]:
        del kept["asked"]
    older = LessonEngine(engine.blueprint)
    older.restore(saved)
    assert [e.asked for e in older.echoes] == [""] * len(engine.echoes)
