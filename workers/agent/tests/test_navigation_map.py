"""The plan map distinguishes teaching about tests from doing their source tasks, and ranks
the practice from the plan so the lesson's list of parts marks the real one. It reads no
learner word.

A target is the practice by its title (over the document's own question or task), by the
document's tasks, or by asking at least ``practiceMinAsks`` of the document's questions; a
teaching target that closes on one document question is not."""


import pytest

from support import CHECK, _describe_image_plan, blueprint, document_question
from tutor_agent.lesson.blueprint import DocumentQuestion
from tutor_agent.lesson.navigate import (
    RANK_ASKS,
    RANK_TASK,
    RANK_TITLED,
    Destination,
    is_practice,
    locate,
    practice_candidates,
    practice_rank,
    task_ref,
)
from tutor_agent.limits import LESSON

MIN_ASKS = int(LESSON["teach"]["practiceMinAsks"])


def _question(ident: str, block: str = "P1") -> DocumentQuestion:
    """One of the document's own questions, keyed, asked at mastery."""
    return DocumentQuestion.model_validate(document_question(
        ident, CHECK, "Because hesitations and restarts break fluency.", block=block,
    ))


def _asks_twice(plan):
    """``plan`` with its fifth target (theory that closes on the document's own question)
    asking a second of the document's questions: practice by its asks."""
    assert MIN_ASKS == 2
    plan.targets[4].document_questions.append(_question("s5q2", "P5"))
    return plan


@pytest.mark.parametrize(
    "title",
    [
        "Two question types: diagram labelling and flowchart completion",
        "Test strategy and scoring",
        "Task format and instructions",
    ],
)
def test_theory_titles_are_not_practice_destinations(title):
    plan = blueprint(optional=True)
    theory = plan.targets[0]
    theory.display_title = title
    theory.document_questions = []  # it closes on its target check, not on the PDF's question
    assert not is_practice(theory)
    assert practice_candidates(plan, 0)[0] == 3


@pytest.mark.parametrize("title", ["Practice Test1: Pollination", "Test 2", "Your turn"])
def test_explicit_exercise_titles_over_the_documents_question_rank_as_the_practice(title):
    target = blueprint().targets[0]
    assert practice_rank(target) == 0  # one document question alone is not practice
    target.display_title = title
    assert practice_rank(target) == RANK_TITLED and is_practice(target)
    # The title alone is no practice: the target must ask the document's question or task.
    target.document_questions = []
    assert not is_practice(target)


def test_one_of_the_documents_tasks_is_practice_under_a_neutral_title():
    plan = _describe_image_plan(practice_title="Pollination")
    practice = plan.targets[8]
    practice.tasks = practice.tasks[:1]
    assert is_practice(practice)
    # One question of the document's own, with no task, is not.
    target = blueprint().targets[0]
    target.display_title = "Pollination"
    assert len(target.document_questions) == 1 and not target.tasks
    assert not is_practice(target)


def test_a_teaching_target_that_closes_on_one_document_question_is_not_the_practice():
    target = blueprint().targets[0]
    target.display_title = "Source activities"
    assert [question.stage for question in target.document_questions] == ["mastery"]
    assert not is_practice(target)


# -- the practice is ranked: a titled practice part beats a theory part with two asks ----


def test_the_practice_is_ranked_by_title_then_task_then_document_asks():
    assert practice_rank(_describe_image_plan().targets[4]) == 0
    plan = _asks_twice(_describe_image_plan())
    assert practice_rank(plan.targets[8]) == RANK_TITLED
    assert practice_rank(plan.targets[4]) == RANK_ASKS
    assert practice_rank(plan.targets[0]) == 0
    assert is_practice(plan.targets[8]) and is_practice(plan.targets[4])
    assert practice_candidates(plan, 0) == [8, 4]
    # The document's practice tasks make the practice whatever its title says.
    plan = _asks_twice(
        _describe_image_plan(practice_title="Describe image: bar chart, process and map"),
    )
    assert practice_rank(plan.targets[8]) == RANK_TITLED
    # A neutral title over a worked example only is the task tier.
    for task in plan.targets[8].tasks:
        task.role = "worked"
    assert practice_rank(plan.targets[8]) == RANK_TASK
    assert practice_candidates(plan, 0) == [8, 4]


def test_a_plan_with_no_titled_practice_part_still_falls_back_to_the_document_asks():
    plan = _asks_twice(
        _describe_image_plan(practice_title="Describe image: bar chart, process and map"),
    )
    plan.targets[8].tasks = []
    assert not plan.targets[8].document_questions
    assert practice_rank(plan.targets[8]) == 0
    assert practice_candidates(plan, 0) == [4]


def test_within_a_tier_the_practice_at_or_after_the_current_part_comes_first():
    plan = _asks_twice(_describe_image_plan())
    timing = plan.targets[2]
    timing.display_title = "Practice: timing drill"
    timing.document_questions = [_question("s3q1", "P3")]
    assert practice_rank(timing) == RANK_TITLED
    assert practice_candidates(plan, 0) == [2, 8, 4]
    assert practice_candidates(plan, 5) == [8, 2, 4]


def test_the_map_reads_no_request_from_the_learners_words():
    """Whether the learner asked to move, and where, is the model's reading (INTENT and
    the id it names); the map only checks that id against the plan. No word of the
    learner's is matched for a request, a number, a title or a kind."""
    from tutor_agent.lesson import navigate

    for name in (
        "asks_for_practice", "requests_practice", "asks_a_question", "about", "task_request",
        "PRACTICE_WORDS", "EXAMPLE_WORDS",
    ):
        assert not hasattr(navigate, name)
    plan = _describe_image_plan()
    for heard in ("I practise every morning", "just the questions", "the worked examples"):
        assert locate(plan, heard) is None
    assert locate(plan, "s9") == Destination(8)
    # A task is named by its target's id and its own: ``task_ref``.
    practice = plan.targets[8]
    assert task_ref(practice, practice.tasks[1]) == "s9:T2"
    assert locate(plan, "s9:T2") == Destination(8, 1)
    assert locate(plan, "s9:T9") is None and locate(plan, "s5:T1") is None
