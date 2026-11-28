"""Some text is shown before the tutor talks about it (TCY A6 and A7, 23 Oct 2026; try
first is kept, ADR-048). After a task attempt closes, the feedback says what was good and
what to fix and promises a model answer; the next beat (``task_model``) puts the
document's answer up whole and the tutor then walks through it, sentence by sentence. An
example of the tutor's own (``[[example: ...]]``) goes up once the words before it are
heard, the sentence after it waiting ``canvas.showLeadMs``. Each is written over
``canvas.showRevealMs``. A step's example is offered for its token and written as the line
that points to it is heard, as a case is. Everything else is written as it is said
(ADR-049)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from types import SimpleNamespace
from typing import Any

import pytest

from support import (
    BRAIN,
    MODEL,
    PUBLISH_BUDGET_SECONDS,
    TRANSCRIPT,
    WHY,
    InkPublisher,
    Word,
    _Document,
    _lines,
    _timeline,
    assessed,
    describe,
    essay,
    present_speech,
    select,
    speak,
    to_tasks,
    worked,
)
from support import taught_task_plan as plan
from tutor_agent.continuous_board import OWN_NOTE_INK, ContinuousBoard
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.prompts import EXAMPLE_TOKEN, task_present_card
from tutor_agent.lesson.response import accept_assessment, task_hidden_secrets
from tutor_agent.lesson.turns import agent_instructions, finish_turn
from tutor_agent.limits import CANVAS
from tutor_agent.livekit_session import SessionTaskOwner, TutorCaptionOutput
from tutor_agent.speech_markers import SpeechMarkerTimeline
from tutor_agent.voice_pauses import PAUSES, VoicePauses

SHOW_REVEAL_MS = int(CANVAS["showRevealMs"])
SHOW_LEAD_MS = int(CANVAS["showLeadMs"])
#: A practice task with a key, the words they heard and a model response.
MODEL_C = "C is right because the speaker says that writing notes by hand helps you recall them."
EXAMPLE = "I have lived in Pune since 2019."


def modelled_select() -> dict[str, Any]:
    return {**select(), "modelResponse": MODEL_C}


def worked_tried_first() -> dict[str, Any]:
    """A worked example the document sets to be tried first: attempted, then its model
    answer shown. Every other worked example is demonstrated, never attempted."""
    return {**worked(), "tryFirst": True}


def _attempted(engine: LessonEngine, said: str = TRANSCRIPT) -> tuple[list[str], Any]:
    """The task is put and attempted: the beats the learner went through, and the grade."""
    present = to_tasks(engine)
    kinds = [present.kind]
    turn = speak(engine, present, present_speech(present))
    if turn.next_beat is not None:
        kinds.append(turn.next_beat.kind)
        go = engine.prepare_window_ended(reason="window")
        if go is not None:
            kinds.append(go.kind)
            speak(engine, go, "Your time starts now.")
    beat = engine.on_performance(said)
    kinds.append(beat.kind)
    return kinds, beat


def _rows(commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [command for command in commands if command["op"] == "text"]


def _example_beat(engine: LessonEngine) -> Any:
    """The first target taught up to the turn that shows its last chunk's example, with
    that chunk's teaching: the document's own passage, offered for its own token."""
    beat = engine.opening()
    while not beat.examples:
        beat = speak(engine, beat).next_beat
    assert beat.then is not None and beat.then.examples
    example = beat.then.examples[0]
    assert [(item.id, item.text) for item in beat.examples] == [(example.id, example.text)]
    assert not beat.auto_reveal
    return beat


def _live(lesson: Any) -> tuple[LiveLesson, InkPublisher]:
    """A live lesson writing on a real board, its batches recorded."""
    publisher = InkPublisher()
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    live = LiveLesson(
        lesson, state=state, learner_name="Rakesh", session_seconds=None,
        start_reply=nothing, schedule=lambda coro: coro.close(), session_id="test",
        on_complete=nothing, known=[],
    )
    return live, publisher


async def _said(live: LiveLesson, text: str) -> str:
    async def chunks():
        yield text

    return "".join([piece async for piece in live.stream(chunks())])


# -- a task: the attempt, the feedback, then the model answer shown and walked through ----


def test_a_worked_task_set_to_be_tried_first_runs_feedback_then_its_model_answer_then_moves_on(
    caplog,
):
    caplog.set_level(logging.INFO, logger=BRAIN)
    engine = LessonEngine(plan([worked_tried_first(), describe()]))
    kinds, beat = _attempted(engine)
    selected = accept_assessment(engine, beat, assessed(
        TRANSCRIPT, good="you named the start", fix="name the end",
    ))
    # The closing feedback carries no model text, and its beat draws nothing.
    assert selected.decision.action == "advance" and selected.answer_follows
    assert MODEL not in selected.card and WHY not in selected.card
    assert not selected.board and not selected.auto_reveal
    turn = finish_turn(
        engine, selected,
        "TONE: warm\nGood. You named the start. Name the end next time. Here is a model answer.",
    )
    model = turn.next_beat
    assert model is not None and model.kind == "task_model"
    # Up whole before the turn: the answer is in auto_reveal, nothing for the tutor to write.
    assert [item.id for item in model.auto_reveal] == ["t-workedm"] and model.show_first
    assert model.auto_reveal[0].text == MODEL and not model.board
    assert model.task_phase == "grade" and engine.task_phase == "grade"
    assert model.decision is selected.decision and not model.attempt_recorded
    # Walked through: each sentence lit and read as written, one sentence on what it does.
    assert MODEL in model.card and WHY in model.card and "[[highlight:" in model.card
    assert "EXACTLY as written" in model.card and "[[answered]]" in model.card
    assert "Board to reveal" not in model.card and "never the note read out" not in model.card
    # No praise in it, whatever the verdict was.
    assert not model.allows_praise
    done = finish_turn(
        engine, model,
        f"TONE: warm\nWell done! It is up there. [[highlight: The process begins]] {MODEL} "
        "It names the start and the end. [[answered]]",
    )
    assert done.result.praise_allowed is False and "Well done" not in done.speech
    # Then the lesson goes on exactly as before: a worked example moves to the next task.
    following = done.next_beat
    kinds += [model.kind, following.kind]
    assert kinds == [
        "task_present", "task_prepare", "task_perform", "task_grade", "task_model",
        "task_present",
    ]
    assert following.task.id == "t-describe"
    record = engine.learning_evidence.questions["s2:task:t-worked"]
    assert record.verdicts == ("correct",) and record.attempts == 1
    events = [line["event"] for line in _lines(caplog, "task_model")]
    assert events == ["task_model"]


def test_a_practice_tasks_choice_comes_after_its_model_answer():
    engine = LessonEngine(plan([modelled_select()]))
    present = to_tasks(engine)
    speak(engine, present, present_speech(present))
    selected = accept_assessment(engine, engine.on_learner("C"), assessed("C"))
    choice = "another go at this kind of task, or on to what comes next"
    # The key and the words they heard wait with the model answer.
    assert selected.answer_follows and not selected.board and choice not in selected.card
    assert "the key as printed" not in selected.card
    model = finish_turn(engine, selected, "TONE: warm\nYes. Here is a model answer.").next_beat
    assert model.kind == "task_model"
    assert [item.id for item in model.auto_reveal] == ["t-selectk", "t-selecth", "t-selectm"]
    assert choice in model.card and "code moves on" not in model.card
    turn = finish_turn(engine, model, f"TONE: warm\nIt is up. {MODEL_C} Another, or on?")
    # The choice is theirs, exactly as when the feedback offered it.
    assert turn.next_beat is None and engine.task_phase == "choice" and engine.floor_open
    assert engine.on_learner("let's go on").kind == "task_choice"


def test_nothing_of_the_answer_is_drawn_before_the_attempt_closes():
    engine = LessonEngine(plan([modelled_select()]))
    present = to_tasks(engine)
    task = present.task
    drawn = list(present.auto_reveal)
    speak(engine, present, present_speech(present))
    # While the attempt is open everything is withheld.
    secrets = task_hidden_secrets(task, phase="grade", answered_items={0}, clarifying=True)
    assert MODEL_C in secrets and "C" in secrets
    first = accept_assessment(engine, engine.on_learner("B"), assessed("B", verdict="incorrect"))
    # A miss is met once: corrected, with the model answer to follow, never asked again
    # (owner, 12 Nov 2026; TCY #7).
    assert first.decision.action == "correct" and first.answer_follows and not first.board
    drawn += [*first.board, *first.auto_reveal]
    shown = " ".join(" ".join(item.texts()) for item in drawn)
    assert MODEL_C not in shown and "Key" not in shown
    assert task.stimulus.hidden_text not in shown
    # Closed, but not drawn yet: the order guard holds it back; drawn, it is free.
    assert MODEL_C in task_hidden_secrets(task, phase="grade", answered_items={0}, shown=False)
    assert not task_hidden_secrets(task, phase="grade", answered_items={0})
    model = finish_turn(engine, first, "TONE: warm\nNot this time. Here is a model answer.")
    assert model.next_beat.kind == "task_model"
    assert engine.learning_evidence.questions["s2:task:t-select"].result == "shown"


def test_the_model_answers_words_wait_for_the_board_and_are_read_in_task_model(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> tuple[str, str, list[dict[str, Any]]]:
        live, publisher = _live(plan([worked_tried_first(), describe()]))
        engine = live.engine
        _kinds, beat = _attempted(engine)
        live.current = accept_assessment(engine, beat, assessed(TRANSCRIPT))
        feedback = await _said(
            live, f"TONE: warm\nGood work there. {MODEL} Let me show you a model answer."
        )
        _result, model = engine.after_tutor(
            live.current, "Good work there. Let me show you a model answer."
        )
        assert model.kind == "task_model"
        await live.begin(model)
        [batch] = [
            commands for _at, commands in publisher.boards
            if any(command.get("text", "") in MODEL for command in _rows(commands))
        ]
        walked = await _said(
            live,
            f"TONE: warm\nIt is up there. [[highlight: The process begins]] {MODEL} "
            "It names the start and the end.",
        )
        return feedback, walked, batch

    feedback, walked, batch = asyncio.run(run())
    assert MODEL not in feedback and "Let me show you a model answer." in feedback
    assert MODEL in walked
    [dropped] = [line for line in _lines(caplog, "withheld") if line.get("where") == "speech"]
    assert dropped["reason"] == "not on the board yet" and MODEL in dropped["text"]
    # Put up whole before the turn: written over showRevealMs, split across its rows.
    rows = _rows(batch)
    assert abs(sum(row["revealMs"] for row in rows) - SHOW_REVEAL_MS) <= len(rows)


def test_a_learner_who_speaks_over_the_model_answer_is_met_and_it_carries_on():
    engine = LessonEngine(plan([worked_tried_first(), describe()]))
    _kinds, beat = _attempted(engine)
    selected = accept_assessment(engine, beat, assessed(TRANSCRIPT))
    model = finish_turn(engine, selected, "TONE: warm\nGood. A model answer now.").next_beat
    cut = finish_turn(engine, model, "TONE: warm\nIt is up there.", interrupted=True)
    assert cut.next_beat is None and engine.floor_open and engine.task_phase == "grade"
    again = engine.on_learner("what does grouped mean?")
    # Met and carried on: never graded as another attempt.
    assert again.kind == "task_model" and again.listens and not again.grades
    assert "what does grouped mean?" in again.card and not again.auto_reveal
    assert engine.learning_evidence.questions["s2:task:t-worked"].attempts == 1
    # A restarted worker inside the walk-through shows it again, never re-grades.
    saved = json.loads(json.dumps(engine.snapshot()))
    other = LessonEngine(plan([worked_tried_first(), describe()]))
    other.restore(saved)
    resumed = other.resume_beat()
    assert resumed.kind == "task_model" and not resumed.grades


def test_the_present_card_explains_the_question_and_gives_none_of_the_answer():
    engine = LessonEngine(plan([worked(), describe()]))
    present = to_tasks(engine)
    card = present.card
    assert "explain the question in plain words" in card
    assert "how this kind of task works" in card
    assert "give no part of the answer" in card and "say NOTHING of what the image shows" in card
    assert MODEL not in card and WHY not in card
    assert "already on the board" in card
    # The instruction is still the document's, word for word, and code draws it first.
    assert present.task.instruction in card and present.auto_reveal
    lines = card.splitlines()
    assert lines.index(next(line for line in lines if "explain the question" in line)) > (
        lines.index(next(line for line in lines if present.task.instruction in line))
    )
    assert "no explanation of the task type" not in task_present_card(
        engine.target, present.task, number=2, total=2,
    )


# -- the step's example and the tutor's own example ----------------------------------------


def test_a_steps_example_goes_up_with_the_line_that_points_to_it_not_before_the_turn():
    """Live, 5 Nov 2026 (session e4a587d2): an example put up at the turn's start was never
    mentioned and stood right above the case the question asked on."""
    async def run() -> tuple[bool, list[list[dict[str, Any]]]]:
        live, publisher = _live(plan([worked()]))
        beat = _example_beat(live.engine)
        quote = beat.examples[0].text
        await live.begin(beat)
        before = any(
            quote.startswith(row.get("text", "")) for _at, batch in publisher.boards
            for row in _rows(batch) if row.get("text")
        )
        await live.board_token(beat.examples[0].id)
        drawn = [
            batch for _at, batch in publisher.boards
            if any(quote.startswith(row.get("text", "")) for row in _rows(batch) if row.get("text"))
        ]
        return before, drawn

    before, drawn = asyncio.run(run())
    assert not before and len(drawn) == 1
    # Written as it is said, never shown whole over the show span.
    assert all(row.get("revealMs") != SHOW_REVEAL_MS for row in _rows(drawn[0]))


def test_the_task_present_board_is_not_shown_first():
    async def run() -> list[list[dict[str, Any]]]:
        live, publisher = _live(plan([essay()]))
        present = to_tasks(live.engine)
        assert present.auto_reveal and not present.show_first
        await live.begin(present)
        return [commands for _at, commands in publisher.boards]

    batches = asyncio.run(run())
    assert batches and all("revealMs" not in row for batch in batches for row in _rows(batch))


#: When the learner hears "Sure." and the sentence after the marker, in seconds of audio.
LEAD = 0.1
SECOND = (0.8, 1.2)  # the sentence after it starts after its pause, 0.8 s in


async def _drawn(marker: str) -> tuple[float, list[dict[str, Any]]]:
    """``marker`` between "Sure." and the sentence after it, heard on a real board: when its
    ink was published, in seconds from the start of the audio, and its text rows."""
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)

    async def write(token: str) -> None:
        name, _colon, value = token.partition(":")
        await board.write(value.strip() if name.strip() in (EXAMPLE_TOKEN, "note") else token)

    ink = SessionTaskOwner()
    output = TutorCaptionOutput(
        publisher, ink.enqueue, write_board=write, speak_notes=False,
        board_schedule=ink.enqueue, playout_lead_s=LEAD,
    )
    output.set_timeline(
        _timeline(f"Sure. [[{marker}]] It is up there now.", [(0.0, 0.3), SECOND])
    )
    started = time.monotonic()
    await output.capture_text(Word("Sure. ", 0.0))
    await asyncio.sleep(SECOND[0] + LEAD + 0.1)
    await output.capture_text(Word("It ", time.monotonic() - started))
    await output.capture_text(Word("is up there now.", time.monotonic() - started))
    output.flush()
    await ink.after(asyncio.sleep(0))
    (at, commands), = publisher.boards
    return at - started, _rows(commands)


def test_an_example_of_the_tutors_own_is_drawn_once_the_words_before_it_are_heard(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    shown_at, rows = asyncio.run(_drawn(f"{EXAMPLE_TOKEN}: {EXAMPLE}"))
    # Once "Sure." is heard, never held for the sentence about it; written over the show span.
    assert shown_at < LEAD + PUBLISH_BUDGET_SECONDS
    assert abs(sum(row["revealMs"] for row in rows) - SHOW_REVEAL_MS) <= len(rows)
    [heard] = _lines(caplog, "ink_heard")
    assert heard["shown"] == "yes" and "sentence" not in heard
    [ran] = _lines(caplog, "ink_run")
    assert ran["reveal"] == "shown" and ran["reveal_ms"] == str(SHOW_REVEAL_MS)


@pytest.mark.parametrize("marker", [
    "note: Steady pace beats speed", "s1b1", "s1b2.1", "s1b3.2.1", "ask", "ask: Why steady?",
    "s1x1",
])
def test_notes_rows_cells_and_questions_are_still_written_as_they_are_said(marker, caplog):
    """Pinned as A1 left it (ADR-049): held for the sentence after the marker, written over
    what is left of it."""
    caplog.set_level(logging.INFO, logger=BRAIN)
    drawn_at, rows = asyncio.run(_drawn(marker))
    assert drawn_at >= SECOND[0] + LEAD - 0.01
    span_ms = round((SECOND[1] - SECOND[0]) * 1000)
    assert rows and abs(sum(row["revealMs"] for row in rows) - span_ms) <= len(rows)
    [heard] = _lines(caplog, "ink_heard")
    assert "shown" not in heard and heard["sentence"] == "1"
    [ran] = _lines(caplog, "ink_run")
    assert ran["reveal"] == "measured"


def test_the_timeline_reaches_an_example_after_the_words_before_it():
    timeline = SpeechMarkerTimeline()
    timeline.feed(f"Sure. [[{EXAMPLE_TOKEN}: {EXAMPLE}]] It is up. [[note: x]] Then this.")
    timeline.finish()
    # The example fires when "Sure." is heard; the note waits for the word after it.
    assert [m.text for m in timeline.heard("Sure. ")] == [f"{EXAMPLE_TOKEN}: {EXAMPLE}"]
    assert timeline.heard("It is up. ") == []
    assert [m.text for m in timeline.heard("Then")] == ["note: x"]
    # At the very start of a turn it goes up with the first word.
    opening = SpeechMarkerTimeline()
    opening.feed(f"[[{EXAMPLE_TOKEN}: {EXAMPLE}]] It is up there.")
    opening.finish()
    assert [m.text for m in opening.heard("It ")] == [f"{EXAMPLE_TOKEN}: {EXAMPLE}"]


def test_the_sentence_after_an_example_is_owed_the_show_lead_and_a_note_is_not():
    async def run(text: str) -> list[tuple[str, int | None]]:
        PAUSES.clear()
        live, _publisher = _live(plan([worked()]))
        live.current = live.engine.opening()
        await _said(live, text)
        return [(key, ms) for key, _at, ms in PAUSES._owed]

    owed = asyncio.run(run(f"TONE: warm\nSure. [[{EXAMPLE_TOKEN}: {EXAMPLE}]] It is up there now."))
    assert owed == [("it is up there", SHOW_LEAD_MS)]
    assert asyncio.run(run("TONE: warm\nSure. [[note: Steady pace]] It is up there now.")) == []
    # Inside a sentence it owes nothing: the voice pauses only between sentences.
    assert asyncio.run(run(f"TONE: warm\nSure, one: [[{EXAMPLE_TOKEN}: {EXAMPLE}]] see.")) == []
    PAUSES.clear()


def test_the_voice_plays_the_lead_it_was_asked_for():
    pauses = VoicePauses()
    pauses.before(f"[[{EXAMPLE_TOKEN}: {EXAMPLE}]] It is up there now.", ms=SHOW_LEAD_MS)
    pauses.before("[[ask]] What matters most to you?")
    assert pauses.take("It is up there now.", default=500) == SHOW_LEAD_MS
    assert pauses.take("What matters most to you?", default=500) == 500
    assert pauses.take("What matters most to you?", default=500) == 0  # taken once


def test_the_voice_plugin_takes_the_lead_length():
    from support import make_tts

    PAUSES.clear()
    engine = make_tts()
    PAUSES.before(f"[[{EXAMPLE_TOKEN}: {EXAMPLE}]] It is up there now.", ms=SHOW_LEAD_MS)
    assert engine._pause_ms("It is up there now.") == SHOW_LEAD_MS
    PAUSES.before("[[ask]] What matters most to you?")
    assert engine._pause_ms("What matters most to you?") == engine.silences().pause_ms
    PAUSES.clear()


def test_an_example_of_the_tutors_own_is_written_in_its_own_ink():
    async def run() -> list[tuple[str, str, Any]]:
        state = SimpleNamespace(
            speak_in=lambda locale: None, paused=False, document=_Document(),
            lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
        )

        async def nothing(*_args: Any, **_kwargs: Any) -> None:
            return None

        live = LiveLesson(
            plan([worked()]), state=state, learner_name="Rakesh", session_seconds=None,
            start_reply=nothing, schedule=lambda coro: coro.close(), session_id="test",
            on_complete=nothing, known=[],
        )
        live.current = live.engine.opening()
        await live.board_token(f"{EXAMPLE_TOKEN}: {EXAMPLE}")
        return state.document.inks

    assert asyncio.run(run()) == [(EXAMPLE, OWN_NOTE_INK, [])]


def test_the_lesson_asks_for_the_example_on_the_board_before_the_words_about_it():
    """The example rule is the system message's, said once for the lesson; the card of a
    step's example offers it for its token, which begins the sentence that points to it."""
    engine = LessonEngine(plan([worked()]))
    system = agent_instructions(engine.blueprint, "Rakesh")
    assert f"[[{EXAMPLE_TOKEN}: the example itself]]" in system
    assert "before any word about it" in system and "[[highlight:" in system
    beat = _example_beat(engine)
    example = beat.examples[0]
    assert f"begin that sentence with [[{example.id}]]" in beat.card
    assert "never say it is up there before that token" in beat.card
    assert "EXAMPLE, up on the board now, whole" not in beat.card
    assert "never read it all aloud" in beat.card


def test_a_tasks_passage_goes_up_before_its_instruction():
    """The material comes before the question in every task (owner, 12 Nov 2026; TCY
    #19): a passage the task is about is written first, then the instruction line. Live,
    12 Nov 2026, local session 08b15347 on tcy/int: the worked Read Aloud's instruction went
    up before its passage."""
    engine = LessonEngine(plan([essay()]))
    present = to_tasks(engine)
    ids = [item.id for item in present.auto_reveal]
    passage = f"{present.task.id}p"
    assert passage in ids
    asked = [item.id for item in present.auto_reveal if item.id != passage]
    assert asked and ids.index(passage) < ids.index(asked[0])
