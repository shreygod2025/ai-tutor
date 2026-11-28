"""Prepared variation is selected once and survives worker replacement without a call."""

from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from support import _state, blueprint, describe, select
from support import task_plan as plan
from tutor_agent.checkpoint import lesson_digest, lesson_snapshot, restore_lesson
from tutor_agent.lesson.blueprint import BlueprintV3, OpeningVariant
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.opening import opening_variant_problems, without_unsafe_openings
from tutor_agent.lesson.turns import select_opening
from tutor_agent.limits import LESSON


def variants():
    return [
        OpeningVariant(
            id="experience", approach=LESSON["opening"]["approaches"][0],
            introduction="Hello {name}. We are giving a written passage a voice today.",
            question="Have you tried reading aloud before?",
        ),
        OpeningVariant(
            id="difficulty", approach=LESSON["opening"]["approaches"][1],
            introduction="Hello {name}. Today the words on the page get their turn to speak.",
            question="What feels difficult when you read aloud?",
        ),
    ]


def prepared():
    return blueprint().model_copy(update={"opening_variants": variants()})


def test_selection_varies_and_excludes_previous_when_an_alternative_exists():
    lesson = prepared()
    choices = {select_opening(lesson, session_id=str(n)).variant_id for n in range(20)}
    assert choices == {item.id for item in lesson.opening_variants}
    first = select_opening(lesson, "Asha", session_id="session-a")
    assert first == select_opening(lesson, "Asha", session_id="session-a")
    second = select_opening(lesson, "Asha", session_id="session-a", previous_id=first.variant_id)
    assert first.variant_id != second.variant_id
    single = lesson.model_copy(update={"opening_variants": [variants()[0]]})
    assert select_opening(single, previous_id="experience").variant_id == "experience"


def test_explicit_lab_choice_uses_the_same_paired_name_resolved_selection():
    selected = select_opening(prepared(), "Asha", variant_id="difficulty")
    assert selected.introduction.startswith("Hello Asha.")
    assert selected.question == variants()[1].question
    assert selected.utterance == f"{selected.introduction} {selected.question}"
    assert "{name}" not in select_opening(prepared(), variant_id="experience").utterance
    with pytest.raises(ValueError, match="unavailable"):
        select_opening(prepared(), variant_id="missing")


@pytest.mark.parametrize("field", ["introduction", "question"])
@pytest.mark.parametrize("unsafe", ["PRIVATE MODEL", "[[s1b1]]", "<tool_call>"])
def test_each_variant_field_is_checked_even_when_it_would_not_be_selected(field, unsafe):
    task = describe()
    task["modelResponse"] = "PRIVATE MODEL"
    entries = variants()
    entries[1] = entries[1].model_copy(update={field: unsafe})
    lesson = plan([task]).model_copy(update={"opening_variants": entries})
    assert opening_variant_problems(lesson)
    with pytest.raises(ValueError, match="content safety"):
        select_opening(lesson, variant_id="experience")


def test_references_duplicates_and_misconception_sources_are_structural_requirements():
    entry = variants()[0].model_copy(update={"paragraph_ids": ["missing"]})
    lesson = prepared().model_copy(update={"opening_variants": [entry, entry]})
    problems = opening_variant_problems(lesson, source_ids={"P1"})
    assert any("duplicate" in problem for problem in problems)
    assert any("paragraph" in problem for problem in problems)
    entry = entry.model_copy(update={"approach": "misconception", "paragraph_ids": []})
    assert opening_variant_problems(lesson.model_copy(update={"opening_variants": [entry]}))


def test_an_unsafe_alternative_is_dropped_and_the_defaults_follow_the_first_kept_one():
    task = describe()
    task["modelResponse"] = "PRIVATE MODEL"
    entries = variants()
    entries[0] = entries[0].model_copy(update={"question": "Ready for the PRIVATE MODEL?"})
    lesson = plan([task]).model_copy(update={
        "opening_variants": entries,
        "opening": entries[0].introduction, "opening_question": entries[0].question,
    })
    kept, dropped = without_unsafe_openings(lesson)
    assert [item.id for item in kept.opening_variants] == ["difficulty"]
    assert (kept.opening, kept.opening_question) == (entries[1].introduction, entries[1].question)
    assert dropped == ["opening experience: contains control syntax or private task content"]
    assert not opening_variant_problems(kept)
    assert select_opening(kept, session_id="any").variant_id == "difficulty"


def test_with_every_alternative_dropped_the_lesson_opens_with_the_plain_welcome():
    task = describe()
    entries = [item.model_copy(update={"question": "Shall we [[s1b1]]?"}) for item in variants()]
    lesson = plan([task]).model_copy(update={
        "opening_variants": entries,
        "opening": entries[0].introduction, "opening_question": entries[0].question,
    })
    kept, dropped = without_unsafe_openings(lesson)
    assert kept.opening_variants == [] and len(dropped) == 2
    selected = select_opening(kept, "Asha")
    assert selected.variant_id == ""
    assert selected.introduction.startswith("Hi Asha! Today we're working on")
    assert "[[" not in selected.question and selected.question.endswith("?")


def test_a_safe_bank_is_returned_unchanged():
    lesson = prepared()
    assert without_unsafe_openings(lesson) == (lesson, [])


def test_a_public_answer_label_does_not_forbid_an_article_in_a_valid_introduction():
    task = select()
    task["key"] = "A"
    entry = variants()[0].model_copy(update={
        "introduction": "Hello {name}. Today we read a passage and choose the best answer.",
        "question": "What feels harder when you read?",
    })
    lesson = plan([task]).model_copy(update={"opening_variants": [entry]})
    assert not opening_variant_problems(lesson)


def test_legacy_blueprint_digest_is_unchanged_but_variants_are_fingerprinted():
    legacy = blueprint()
    payload = legacy.model_dump(mode="json", by_alias=True)
    payload.pop("openingVariants")
    before = hashlib.sha256(json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    assert lesson_digest(legacy) == before
    assert lesson_digest(prepared()) != before


def test_exact_selected_pair_is_checkpointed_before_playback_and_restored():
    async def start_reply(_card):
        raise AssertionError("opening selection and playback must not call the model")

    def live(state, previous_id=""):
        result = LiveLesson(
            prepared(), state=state, learner_name="Asha", session_seconds=None,
            start_reply=start_reply, schedule=lambda _work: None, session_id="same-session",
            previous_opening_id=previous_id,
        )
        state.live_lesson = result
        return result

    state = _state()
    first = live(state)
    saved = lesson_snapshot(state)
    assert not first.started
    assert saved["lesson"]["openingSelection"] == first.opening_selection.snapshot()
    other_state = _state()
    other = live(other_state, first.opening_selection.variant_id)
    assert other.opening_selection.variant_id != first.opening_selection.variant_id
    restore_lesson(other_state, saved)
    assert other.greeting() == first.greeting()
    asyncio.run(other.start())
    assert other.engine.pending_question == first.opening_selection.question
    assert other.engine.greeting == first.opening_selection.introduction


#: Session c63a6205 (6 Nov 2026) and the c10ba45 compile of Describe Image (9 Nov): the
#: scenario approach's welcome asked the learner to imagine a friend.
IMAGINED = "Imagine a friend shows you a chart on their phone and asks what it's about."
RETIRED = LESSON["opening"]["retiredApproaches"][0]


def _stored_with_scenario(*, legacy_is_scenario: bool) -> dict:
    stored = prepared().model_dump(by_alias=True)
    scenario = {"id": "welcome-scenario", "approach": RETIRED, "paragraphIds": [],
                "introduction": "Hello {name}. Charts are today's story.", "question": IMAGINED}
    stored["openingVariants"] = [scenario, *stored["openingVariants"]]
    legacy = scenario if legacy_is_scenario else stored["openingVariants"][2]
    stored["opening"], stored["openingQuestion"] = legacy["introduction"], legacy["question"]
    return stored


def test_a_retired_approach_is_no_approach_a_compile_may_write():
    assert RETIRED not in LESSON["opening"]["approaches"]
    with pytest.raises(ValueError, match="unknown opening approach"):
        OpeningVariant(id="s", approach=RETIRED, introduction="Hi.", question="Imagine?")


def test_a_stored_welcome_of_a_retired_approach_is_read_as_absent_and_the_default_follows():
    lesson = BlueprintV3.model_validate(_stored_with_scenario(legacy_is_scenario=True))
    assert [item.id for item in lesson.opening_variants] == ["experience", "difficulty"]
    assert (lesson.opening, lesson.opening_question) == (
        variants()[0].introduction, variants()[0].question)
    assert all(IMAGINED != select_opening(lesson, session_id=str(n)).question for n in range(20))


def test_a_default_that_was_not_the_retired_welcome_is_kept():
    lesson = BlueprintV3.model_validate(_stored_with_scenario(legacy_is_scenario=False))
    assert [item.id for item in lesson.opening_variants] == ["experience", "difficulty"]
    assert lesson.opening_question == variants()[1].question


def test_a_bank_of_only_retired_welcomes_opens_with_the_plain_welcome():
    stored = _stored_with_scenario(legacy_is_scenario=True)
    stored["openingVariants"] = stored["openingVariants"][:1]
    lesson = BlueprintV3.model_validate(stored)
    assert lesson.opening_variants == [] and lesson.opening_question == ""
    selected = select_opening(lesson, "Asha")
    assert selected.variant_id == "" and IMAGINED not in selected.utterance
