"""The task reader against TCY's lesson PDFs as the web reader extracts them.

``fixtures/documents`` holds each PDF's pages as the lesson row stores them (``documents``
says how they are made). Each lesson yields the tasks ``docs/reference/task-catalogue.md``
lists, with their kinds; the spot checks read the instruction word for word, the clock,
the items, the options grouped per gap, the word box and its spares, the reveal labels,
the masked checking questions and the keys printed on a later page. The shapes below
them are the reader's rules on pages written for the test.
"""

from __future__ import annotations

import pytest

from documents import NAMES, READINGS, source
from tutor_agent.lesson.blueprint import Task
from tutor_agent.lesson.source import HEADING_MARK, LessonSource, from_sources
from tutor_agent.lesson.task_extract import (
    ExtractedTask,
    checking_questions,
    extract_tasks,
    reading_problems,
    task_paragraph_ids,
    task_report,
)

#: What the catalogue states per file: the kinds of the worked example and the practice
#: tasks, in the document's order, and how many "Checking Questions" the chapter asks.
CATALOGUE: dict[str, tuple[list[str], int]] = {
    "PTE_Academic_Read_Aloud_Lesson": (["read_aloud"] * 3, 0),
    "PTE_Academic_Repeat_Sentence_Lesson": (["reproduce"] * 3, 0),
    "PTE_Answer_Short_Question_Lesson_2026": (["short_answer"] * 3, 0),
    "PTE_Describe_Image_Lesson_2026": (["speak_about"] * 3, 0),
    "PTE_Retell_Lecture_Lesson_2026": (["speak_about"] * 3, 0),
    "PTE_Respond_to_Situation": (["speak_about"] * 3, 0),
    "PTE_Summarize_Group_Discussion": (["speak_about"] * 3, 0),
    "PTE_Summarize_Written_Text": (["write_text"] * 3, 0),
    "PTE_Write_Essay_Lesson_1": (["write_text", "short_answer", "speak_about"], 2),
    "PTE_Write_Essay_Lesson_2": (["write_text"] * 3, 2),
    "PTE_Write_Essay_Lesson_3": (["write_text", "find_in_text", "write_text"], 3),
    "PTE_Listening_Fill_in_the_Blanks_Chapter": (["fill_blanks"] * 3, 3),
    "PTE_Listening_Highlight_Correct_Summary_Chapter": (["select_one"] * 3, 3),
    "PTE_Listening_Highlight_Incorrect_Words_Chapter": (["find_in_text"] * 3, 3),
    "PTE_Listening_Multiple_Choice_Multiple_Answers_Chapter": (["select_many"] * 3, 3),
    "PTE_Listening_Multiple_Choice_Single_Answer_Chapter": (["select_one"] * 3, 3),
    "PTE_Listening_Select_Missing_Word_Chapter": (["select_one"] * 3, 3),
    "PTE_Listening_Summarize_Spoken_Text_Chapter": (["write_text"] * 3, 3),
    "PTE_Listening_Write_from_Dictation_Chapter": (["reproduce"] * 2, 3),
    "PTE_Reading_Fill_in_the_Blanks_Drag_and_Drop_Chapter": (["fill_blanks"] * 3, 3),
    "PTE_Reading_Fill_in_the_Blanks_Dropdown_Chapter": (["fill_blanks"] * 3, 3),
    "PTE_Reading_Multiple_Choice_Multiple_Answers_Chapter": (["select_many"] * 3, 3),
    "PTE_Reading_Multiple_Choice_Single_Answer_Chapter": (["select_one"] * 3, 3),
    "PTE_Reading_Reorder_Paragraph_Chapter": (["reorder"] * 3, 3),
}
#: The two concise chapters TCY publishes beside them (``content/tcy``).
CONCISE = ("PTE_Read_Aloud_Concise_Chapter-3", "PTE_Repeat_Sentence_Concise_Chapter")


@pytest.fixture(params=READINGS)
def reading(request: pytest.FixtureRequest) -> str:
    """Every check holds on the document read from its pages' text and from its blocks."""
    return str(request.param)


def tasks_of(name: str, reading: str = "text") -> list[Task]:
    found = extract_tasks(source(name, reading))
    assert all(item.task is not None for item in found), [i.problems for i in found]
    return [item.task for item in found if item.task is not None]


def test_the_fixtures_are_the_26_pdfs() -> None:
    assert sorted(NAMES) == sorted([*CATALOGUE, *CONCISE])


@pytest.mark.parametrize("name", sorted(CATALOGUE))
def test_each_pdf_yields_the_tasks_the_catalogue_states(name: str, reading: str) -> None:
    kinds, questions = CATALOGUE[name]
    src = source(name, reading)
    found = extract_tasks(src)
    assert reading_problems(src, found) == []
    tasks = [i.task for i in found if i.task is not None]
    assert [t.kind for t in tasks] == kinds
    assert [t.role for t in tasks] == ["worked"] + ["practice"] * (len(kinds) - 1)
    assert "worked example" in tasks[0].heading.lower()
    assert len({t.id for t in tasks}) == len(tasks)
    for task in tasks:
        assert task.instruction.strip() and task.paragraph_ids
        assert task.response_mode and task.reveal
        # No mark the page drew around an option or a cell reaches what is shown.
        shown = [task.stimulus.text, *task.stimulus.options, *task.stimulus.word_box]
        assert not any(mark in text for text in shown for mark in ("○", "☐", " | ", ""))
    assert len(checking_questions(src)) == questions
    known = {p.id for p in src.paragraphs}
    assert task_paragraph_ids(found) <= known


def test_task_paragraphs_run_in_the_documents_order_and_cover_each_block_whole(
    reading: str,
) -> None:
    src = source("PTE_Academic_Read_Aloud_Lesson", reading)
    order = {p.id: n for n, p in enumerate(src.paragraphs)}
    found = extract_tasks(src)
    for item in found:
        positions = [order[pid] for pid in item.paragraph_ids]
        assert positions == sorted(positions)
    worked, first, second = found
    assert order[worked.paragraph_ids[-1]] < order[first.paragraph_ids[0]]
    assert order[first.paragraph_ids[-1]] < order[second.paragraph_ids[0]]
    # "Avoid preventable losses" teaches between the worked example and the practice.
    by_id = src.by_id()
    gap = [p for p in src.paragraphs if order[worked.paragraph_ids[-1]] < order[p.id]
           < order[first.paragraph_ids[0]]]
    assert any("Avoid preventable losses" in by_id[p.id].text for p in gap)


# -- lesson family -----------------------------------------------------------------------


def test_read_aloud_asks_the_task_sentence_verbatim_and_keeps_its_preparation_time(
    reading: str,
) -> None:
    worked, first, second = tasks_of("PTE_Academic_Read_Aloud_Lesson", reading)
    assert first.instruction == (
        "Look at the text below. In 40 seconds, you must read this text aloud as naturally "
        "and clearly as possible. You have 40 seconds to read aloud."
    )
    # "In 40 seconds, you must read" is the wait before reading: the preparation.
    assert first.timing.prepare_seconds == 40 and first.timing.respond_seconds == 40
    assert worked.timing.prepare_seconds == 35 and worked.timing.respond_seconds == 35
    assert first.stimulus.kind == "passage" and first.stimulus.text.startswith("The price")
    assert first.key == first.stimulus.text
    assert "Prepare the reading" not in worked.stimulus.text
    assert len(first.focus) == 3 and first.focus[0].startswith("Preserve the endings")
    assert first.reflection.startswith("Find one phrase that was less clear")
    assert second.reflection.startswith("Explain one phrasing choice")
    assert worked.model_response and "Seeds can remain inactive / until" in worked.model_response
    assert worked.why_it_works.startswith("The passage explains how growing conditions differ.")
    assert "Every word is retained" in worked.why_it_works
    assert worked.response_mode == "spoken_monologue"
    assert worked.clock().prepare_seconds == 35


def test_repeat_sentence_hides_the_script_until_the_response(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Academic_Repeat_Sentence_Lesson", reading)
    script = "The results of the survey will be discussed at the meeting tomorrow."
    assert first.stimulus.kind == "recording" and first.stimulus.text == ""
    assert first.stimulus.hidden_text == script and first.key == script
    assert first.instruction == (
        "Listen once and repeat exactly what you hear. You have up to 15 seconds to respond."
    )
    assert first.procedure.startswith("At each Play Audio cue")
    assert first.reveal == "after_attempt" and first.timing.respond_seconds == 15
    assert first.response_mode == "spoken_short"
    assert worked.key == (
        "Students must submit their research proposals before the end of the semester."
    )
    assert worked.model_response.startswith("Students must submit")
    assert worked.response_mode == "spoken_short"
    assert second.stimulus.hidden_text.startswith("Although the equipment is expensive")
    assert first.kind == "reproduce"


def test_answer_short_question_keys_come_from_the_feedback_key_after_task_two(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Answer_Short_Question_Lesson_2026", reading)
    assert worked.model_response == "Root"
    assert worked.stimulus.hidden_text.startswith("What do we call the part of a plant")
    assert first.key == "Windshield or Windscreen"
    assert second.key == "Applause"
    assert first.reveal == second.reveal == "after_attempt"
    assert "Accept a grammatically natural article" in first.feedback_hint
    assert first.stimulus.text == "" and first.stimulus.kind == "recording"
    # One line of focus points set apart by bullets inside it.
    assert first.focus == [
        "identify the required category (car part)",
        "use the function clues “piece of glass at the front” and “the driver look through”",
        "answer with the part name only",
    ]
    assert worked.clock().respond_seconds > 0


def test_describe_image_shows_an_image_with_the_studying_and_speaking_clock(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Describe_Image_Lesson_2026", reading)
    assert worked.instruction.startswith("Look at the graph below. In 25 seconds")
    assert first.instruction.startswith("Look at the image below. In 25 seconds")
    for task in (worked, first, second):
        assert task.stimulus.kind == "image" and task.stimulus.media
        assert task.timing.prepare_seconds == 25 and task.timing.respond_seconds == 40
    assert worked.model_response.startswith("The bar chart compares")
    assert len(first.focus) == 3
    assert first.focus[0] == "identify the raw materials and final product"
    # The self-check is a table whose first column is three bullets: the questions only.
    assert second.checklist == [
        "Did I describe the main features and relationships?",
        "Did every sentence fit this image?",
        "Did I speak smoothly enough for the listener to follow without effort?",
    ]
    assert first.key == ""


def test_retell_lecture_holds_the_transcript_under_its_gate(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Retell_Lecture_Lesson_2026", reading)
    assert worked.timing.prepare_seconds == 10 and worked.timing.respond_seconds == 40
    assert worked.stimulus.hidden_text.startswith("Today I'd like to look at")
    assert first.stimulus.hidden_text.startswith("When we think about cloud formation")
    assert second.stimulus.hidden_text.startswith("Female: Are you going to focus")
    assert worked.reveal == first.reveal == "after_attempt"
    assert worked.model_response.startswith("London coffeehouses")
    assert "information move quickly" in worked.model_response  # across the page break
    assert second.checklist and "Content Fluency Pronunciation" in second.checklist[0]


def test_respond_to_a_situation_is_voiced_not_played(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Respond_to_Situation", reading)
    assert first.stimulus.kind == "situation" and first.stimulus.media == []
    assert first.stimulus.text.endswith("What would you say to your flatmate?")
    assert second.stimulus.text.endswith("What would you say to your lecturer?")
    assert first.timing.prepare_seconds == 10 and first.timing.respond_seconds == 40
    assert worked.model_response.startswith("Hi, have you got a minute?")
    assert first.focus[1] == (
        "Include the key facts accurately: late at night, trouble sleeping, until Friday"
    )


def test_summarize_group_discussion_scripts_open_with_narration(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Summarize_Group_Discussion", reading)
    for task in (worked, first, second):
        assert task.timing.prepare_seconds == 10 and task.timing.respond_seconds == 120
        assert task.stimulus.hidden_text.startswith("Narration:")
        assert "Speaker 1" in task.stimulus.hidden_text
    assert worked.model_response.startswith("The three teachers discussed")
    # One line of rubric points set apart by bullets: one point each.
    assert second.checklist == [
        "accurate speaker attribution", "synthesis of viewpoints", "logical organization",
        "natural fluency and clear pronunciation",
    ]


def test_summarize_written_text_is_one_typed_sentence_in_ten_minutes(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Summarize_Written_Text", reading)
    for task in (worked, first, second):
        assert task.timing.total_minutes == 10 and task.timing.sentence_limit == 1
        assert task.stimulus.kind == "passage" and task.response_mode == "typed_text"
    assert worked.model_response.startswith("Trials of a four-day working week")
    assert first.stimulus.text.startswith("Citizen science")
    assert worked.clock().max_words > 0  # the exam's word range from limits.json


def test_essay_lessons_carry_their_items_and_samples(reading: str) -> None:
    worked, identify, plan = tasks_of("PTE_Write_Essay_Lesson_1", reading)
    assert worked.timing.total_minutes == 20
    assert (worked.timing.min_words, worked.timing.max_words) == (200, 300)
    assert worked.heading == "7. Worked Example: Planning an Essay"
    assert worked.model_response.startswith("POSITION: charges justified")
    assert "Why It Works" not in worked.model_response
    assert identify.heading == "8. Practice Task 1: Identify the Essay Type"
    assert identify.instruction == (
        "The student reads each prompt and types, in one line per prompt, (a) the essay "
        "type and (b) every part the essay must cover."
    )
    assert len(identify.items) == 4 and all(item.key for item in identify.items)
    assert identify.items[0].prompt.startswith("Some people think that high schools")
    assert identify.items[0].key.startswith("To what extent")
    assert identify.response_mode == "typed_text"
    assert plan.kind == "speak_about" and plan.timing.total_minutes == 5
    assert plan.model_response.startswith("POSITION: largely agree")

    _worked, upgrade, body = tasks_of("PTE_Write_Essay_Lesson_2", reading)
    assert len(upgrade.items) == 3
    assert upgrade.items[2].prompt == "Support: “For example, my cousin.”"
    assert upgrade.items[2].key.startswith("My cousin, for example")
    assert (body.timing.min_words, body.timing.max_words) == (70, 90)
    assert body.stimulus.text.startswith("Topic sentence: Teaching financial skills")
    assert body.checklist == [
        "explanation present before the example",
        "example specific and relevant",
        "link sentence returns to the claim",
    ]

    _worked, hunt, timed = tasks_of("PTE_Write_Essay_Lesson_3", reading)
    assert hunt.kind == "find_in_text" and 10 <= len(hunt.items) <= 12
    assert ("argues", "argue") in [(i.prompt, i.key) for i in hunt.items]
    assert ("london", "London") in [(i.prompt, i.key) for i in hunt.items]
    assert hunt.key.startswith("Verbs:") and hunt.model_response.startswith("Supporters argue")
    assert hunt.feedback_hint.startswith("if the student finds fewer than eight errors")
    assert timed.timing.total_minutes == 11
    assert (timed.timing.min_words, timed.timing.max_words) == (100, 120)
    assert len(timed.checklist) == 4


# -- chapter family ----------------------------------------------------------------------


def test_listening_fill_in_the_blanks_reads_the_key_off_the_filled_transcript(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Listening_Fill_in_the_Blanks_Chapter", reading)
    assert worked.instruction == "You will hear a recording. Type the missing words in each blank."
    assert [i.key for i in worked.items] == [
        "digitise", "access", "substitute", "physically", "reluctant", "stimulate",
    ]
    assert worked.reveal == "after_answers"  # "show once the answers are provided"
    assert worked.stimulus.text.count("________") == 6
    assert "(1) digitise" in worked.stimulus.hidden_text
    assert [i.key for i in first.items] == [
        "adapt", "physical", "consequences", "evaluate", "regulations",
    ]
    assert first.items[0].prompt.startswith("In this module, we’ll be looking at how cities (1)")
    assert first.procedure.startswith("Show the gapped text and ask the student")
    assert first.key == "(1) adapt (2) physical (3) consequences (4) evaluate (5) regulations"
    assert first.feedback_hint.startswith("if the student says consequence")
    assert len(second.items) == 6 and second.response_mode == "blanks"


def test_highlight_correct_summary_options_are_paragraphs(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Listening_Highlight_Correct_Summary_Chapter", reading)
    assert [t.key for t in (worked, first, second)] == ["C", "D", "B"]
    for task in (worked, first, second):
        assert [o[0] for o in task.stimulus.options] == ["A", "B", "C", "D"]
        assert all(len(o) > 100 for o in task.stimulus.options)
        assert task.stimulus.kind == "recording" and task.stimulus.hidden_text
    assert first.model_response.startswith("Journals prefer positive results")
    assert first.timing.preview_seconds == 10 and second.timing.respond_seconds == 60
    # "Play audio 3." inside the procedure is prose, never a cue that cuts it.
    assert "Play audio 3." in second.procedure


def test_highlight_incorrect_words_pairs_the_shown_word_with_the_spoken_one(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Listening_Highlight_Incorrect_Words_Chapter", reading)
    assert worked.instruction.startswith("You will hear a recording. Below is a transcription")
    assert worked.instruction.endswith("Please click on the words that are different.")
    assert [(i.prompt, i.key) for i in worked.items] == [
        ("extensive", "expensive"), ("drastically", "dramatically"),
        ("calculating", "circulating"), ("adequately", "accurately"), ("contain", "control"),
    ]
    # The transcript ends where the page sets a table under its own title: "The five
    # swaps" and the scoring table after it are the walkthrough, not what was said.
    assert worked.stimulus.hidden_text.endswith("control the spread of ideas.")
    assert "The five swaps" in worked.why_it_works
    assert [(i.prompt, i.key) for i in first.items][:2] == [
        ("nuance", "nuisance"), ("extract", "subtract"),
    ]
    assert len(second.items) == 6
    assert first.stimulus.text.startswith("The placebo effect") and "nuance" in first.stimulus.text
    assert "nuisance" in first.stimulus.hidden_text
    assert first.timing.preview_seconds == 10 and "+1 for each correct word" in first.scoring


def test_multiple_choice_keys_are_letter_sets(reading: str) -> None:
    name = "PTE_Listening_Multiple_Choice_Multiple_Answers_Chapter"
    worked, first, second = tasks_of(name, reading)
    assert [t.key for t in (worked, first, second)] == ["A and C", "B and D", "A, B and F"]
    assert [len(t.stimulus.options) for t in (worked, first, second)] == [5, 5, 6]
    assert worked.stimulus.text == (
        "According to the speaker, what were effects of the bicycle in the late nineteenth "
        "century?"
    )
    assert worked.stimulus.options[0] == "A It allowed women to travel independently."
    assert worked.scoring == "Score: 2."
    worked, first, second = tasks_of("PTE_Listening_Multiple_Choice_Single_Answer_Chapter", reading)
    assert [t.key for t in (worked, first, second)] == ["B", "C", "A"]
    assert second.timing.preview_seconds == 5
    assert first.stimulus.options[2].startswith("C cautiously supportive")
    name = "PTE_Reading_Multiple_Choice_Multiple_Answers_Chapter"
    worked, first, second = tasks_of(name, reading)
    assert [t.key for t in (worked, first, second)] == ["B and D", "A and C", "A, C and D"]
    assert worked.stimulus.text.startswith("How Honeybees Share Directions")
    assert worked.stimulus.text.endswith("are supported by the text?")
    assert worked.procedure.startswith("Present the passage, question and options")
    assert second.timing.total_minutes == 3 and len(second.stimulus.options) == 6
    worked, first, second = tasks_of("PTE_Reading_Multiple_Choice_Single_Answer_Chapter", reading)
    assert [t.key for t in (worked, first, second)] == ["B", "D", "C"]
    assert second.timing.respond_seconds == 90
    assert second.stimulus.text.endswith("Which of the following can be inferred from the text?")
    assert second.stimulus.options[0] == (
        "A The canal was built at sea level so that locks would not be needed."
    )


def test_select_missing_word_keeps_the_topic_phrase_and_the_key_words(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Listening_Select_Missing_Word_Chapter", reading)
    assert "about animal intelligence" in first.instruction
    assert [t.key for t in (worked, first, second)] == ["C", "D (mind)", "B (greener construction)"]
    # The options are a table whose cells carry a drawn circle: the letter and the words.
    assert first.stimulus.options == ["A shell", "B maze", "C ancestor", "D mind"]
    assert first.stimulus.text == ""
    assert len(second.stimulus.options) == 5 and second.timing.preview_seconds == 7
    assert worked.stimulus.hidden_text.endswith("[BEEP]")


def test_summarize_spoken_text_takes_the_procedures_shorter_clock(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Listening_Summarize_Spoken_Text_Chapter", reading)
    for task in (worked, first, second):
        assert (task.timing.min_words, task.timing.max_words) == (50, 70)
    assert worked.timing.total_minutes == 10
    assert first.timing.total_minutes == 8 and first.timing.prepare_seconds == 15
    assert second.timing.total_minutes == 7
    assert first.procedure.startswith("Play audio 2. Then give the student 15 seconds")
    assert first.key.startswith("Key points to check: (1) about 7,000 languages")
    assert "Compress:" in first.key
    assert first.model_response.startswith("Although around seven thousand languages exist")
    assert worked.model_response.startswith("The lecture explained the spacing effect")


def test_write_from_dictation_runs_three_sentences_under_the_exams_words(reading: str) -> None:
    worked, practice = tasks_of("PTE_Listening_Write_from_Dictation_Chapter", reading)
    assert worked.key == (
        "Students who submit their essays late will lose marks unless they have an extension."
    )
    assert practice.instruction == worked.instruction  # the exam's words for this item type
    assert practice.procedure.startswith("Play each sentence audio once.")
    assert [i.key for i in practice.items] == [
        "The library will be closed for repairs during the summer vacation.",
        "Most of the participants completed the questionnaire within twenty minutes.",
        "Climate scientists have collected data from hundreds of weather stations.",
    ]
    # The notes come from the table's numbered rows, never its header.
    assert practice.items[0].prompt == "th lib wl b clsd f repairs dur th summer vac"
    assert practice.reveal == "after_each_item" and practice.timing.respond_seconds == 20
    assert practice.response_mode == "typed_text"
    assert practice.stimulus.text == ""  # the notes are handed out after a miss


def test_drag_and_drop_reads_its_word_box_from_the_table_under_the_text(reading: str) -> None:
    name = "PTE_Reading_Fill_in_the_Blanks_Drag_and_Drop_Chapter"
    worked, first, second = tasks_of(name, reading)
    assert worked.stimulus.kind == "word_box"
    assert worked.stimulus.word_box == [
        "recession", "support", "bleached", "quickly", "supporting", "recovery", "bleaching",
    ]
    assert [i.key for i in worked.items] == ["support", "bleaching", "quickly", "recovery"]
    assert worked.stimulus.spares == ["supporting", "bleached", "recession"]
    assert worked.scoring == "Score: 4 out of 4."
    assert first.stimulus.word_box == [
        "weaken", "conscious", "clear", "strengthen", "consciously", "mixed",
    ]
    assert [i.key for i in first.items] == ["conscious", "strengthen", "mixed"]
    assert first.stimulus.spares == ["weaken", "clear", "consciously"]
    assert "________" in first.stimulus.text and "weaken" not in first.stimulus.text
    assert [i.key for i in second.items] == [
        "established", "access", "educate", "argued", "adopted",
    ]
    assert len(second.stimulus.word_box) == 8 and second.timing.total_minutes == 2
    assert second.items[2].prompt.startswith("Supporters hoped that free (2)")
    assert second.items[4].prompt == (
        "Within fifty years, hundreds of towns had (5) ________ the Act."
    )


def test_dropdown_options_are_grouped_per_gap_with_the_key_inside(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Reading_Fill_in_the_Blanks_Dropdown_Chapter", reading)
    assert [i.key for i in worked.items] == [
        "overturned", "underpin", "significantly", "sleepless", "sparked",
    ]
    # One row of the table per gap, in the order the page prints them.
    assert first.items[0].options == ["emit", "absorb", "extract", "deflect"]
    assert first.items[1].options == ["exacerbate", "generate", "mitigate", "tolerate"]
    assert [i.key for i in first.items] == ["absorb", "mitigate", "evaporates", "treeless"]
    for task in (worked, first, second):
        for item in task.items:
            assert len(item.options) == 4 and item.key in item.options
    assert first.procedure.startswith("Now, (a) skim and state the topic")
    assert first.instruction.startswith("Below is a text with blanks.")
    assert second.items[3].options[1] == "while" and second.timing.total_minutes == 3


def test_reorder_boxes_and_the_letter_order(reading: str) -> None:
    worked, first, second = tasks_of("PTE_Reading_Reorder_Paragraph_Chapter", reading)
    assert [t.key for t in (worked, first, second)] == ["E C B A D", "B E D A C", "C E A D B"]
    for task in (worked, first, second):
        assert task.stimulus.kind == "options"
        assert [o[0] for o in task.stimulus.options] == ["A", "B", "C", "D", "E"]
        assert task.response_mode == "ordering"
    assert worked.stimulus.options[0].startswith("A However, Fleming was unable")
    assert worked.scoring == "Score: 4 out of 4."
    assert first.procedure.startswith("Present the five boxes.") and first.timing.total_minutes == 3
    assert first.focus == [
        "Box D says this period. Which box is the only one that names a period of time?",
        "Box C says again. What must already have been described?",
    ]


def test_checking_questions_keep_the_question_and_mask_the_answer(reading: str) -> None:
    src = source("PTE_Listening_Fill_in_the_Blanks_Chapter", reading)
    found = checking_questions(src)
    assert [q.question for q in found] == [
        "You type ‘enviroment’. Is it worth a point?",
        "The gap follows ‘the… that are’. Which ending should you check for?",
        "You missed a word completely. What do you do?",
    ]
    assert found[0].answer == "No. A misspelled word scores zero."
    assert found[1].answer == "A plural -s."
    by_id = src.by_id()
    for question in found:
        assert question.answer in by_id[question.paragraph_id].text
    assert not {q.paragraph_id for q in found} & task_paragraph_ids(extract_tasks(src))


# -- the concise chapters ----------------------------------------------------------------


def test_repeat_sentence_concise_prepares_its_practice_under_the_sections_instruction(
    reading: str,
) -> None:
    """The chapter sets its items as table rows ("Practice 1 <the sentence> | Play Audio
    4") under one instruction for the section; it used to refuse the whole lesson."""
    src = source("PTE_Repeat_Sentence_Concise_Chapter", reading)
    found = extract_tasks(src)
    assert reading_problems(src, found) == []
    first, second, check = (item.task for item in found)
    instruction = (
        "Treat each item like the real task: imagine you hear it once, hold the sentence in "
        "meaning groups, and repeat it in one smooth attempt."
    )
    assert [first.heading, second.heading, check.heading] == [
        "Practice 1", "Practice 2", "Quick Check",
    ]
    for task, script in (
        (first, "A lot of students struggle to deal with the pressures that come with "
                "deadlines and exam halls."),
        (second, "Teenagers more than most age groups feel strong pressure to conform."),
    ):
        assert task.kind == "reproduce" and task.role == "practice"
        assert task.instruction == instruction
        assert task.stimulus.kind == "recording" and task.stimulus.text == ""
        assert task.stimulus.hidden_text == script and task.key == script
        assert len(task.focus) == 1
    # Practice 2 ends at the "Quick Check" heading, which is a question of its own.
    assert not any("Quick Check" in pid_text for pid_text in src.text(found[1].paragraph_ids)
                   .splitlines())
    assert check.kind == "select_one" and check.key == "B"
    assert check.instruction == (
        "If you remember only part of a difficult sentence, which response is more useful?"
    )
    assert [o[:7] for o in check.stimulus.options] == ["A Pause", "B Begin"]
    assert "Final self-check" not in src.text(found[2].paragraph_ids)


def test_read_aloud_concise_sets_its_quick_practice_as_a_read_aloud_task(reading: str) -> None:
    """The chapter's Quick Practice is one task under no task heading of its own: the
    passage, the questions that prepare the reading, "Now read it once." and the questions
    the learner checks the reading against. Its worked example walks through the Vikings
    passage with no instruction, and stays coaching for the plan."""
    src = source("PTE_Read_Aloud_Concise_Chapter-3", reading)
    found = extract_tasks(src)
    assert reading_problems(src, found) == []
    [practice] = found
    task = practice.task
    assert task is not None and (task.id, task.kind, task.role) == ("T1", "read_aloud",
                                                                    "practice")
    assert task.heading == "Quick Practice"
    assert task.instruction == ("Now read it once. Do not restart. Then evaluate your "
                                "response using the three questions below.")
    assert task.stimulus.kind == "passage" and task.key == task.stimulus.text
    assert task.key.startswith("Renewable energy technologies have developed rapidly")
    assert task.focus == ["Before you read: Which words might slow you down?",
                          "Where would you take one quick breath?",
                          "Which phrase will you use to establish your opening rhythm?"]
    assert [line.split()[0] for line in task.checklist] == [
        "Content", "Pronunciation", "Fluency",
    ]
    # The task ends at its self-check: what the section says after it teaches again.
    said = src.text(practice.paragraph_ids)
    assert "Remember:" not in said and "Scoring reference" not in said
    assert src.by_id()[practice.paragraph_ids[0]].text == "Quick Practice"
    assert task.clock().respond_seconds > 0  # the kind's clock where the document sets none


def test_a_practice_section_is_one_task_only_in_the_read_aloud_shape() -> None:
    passage = ("The museum opened a new wing last spring, and visitors have filled its\n"
               "galleries every weekend since then.")
    prepare = "Before you read: Which word might slow you down? Where would you breathe?\n"
    one = page(f"## Quick Practice\n{passage}\n{prepare}Now read it once. Do not restart.\n"
               "Rhythm | Did I keep a natural rhythm?\n## Next part\nThe lesson goes on here.\n")
    [found] = extract_tasks(one)
    assert found.task is not None and found.task.kind == "read_aloud"
    assert found.task.key == " ".join(passage.split())
    assert found.task.focus == ["Before you read: Which word might slow you down?",
                                "Where would you breathe?"]
    assert found.task.checklist == ["Rhythm Did I keep a natural rhythm?"]
    assert "The lesson goes on here." not in one.text(found.paragraph_ids)
    # Questions with no instruction to read are the document's questions, not a task.
    asked = page(f"## Quick Practice\n{passage}\n{prepare}")
    assert extract_tasks(asked) == []
    # An instruction to do something else, or with nothing set before it, is no task here.
    other = page(f"## Quick Practice\n{passage}\nNow underline the verbs in it.\n")
    assert extract_tasks(other) == []
    bare = page("## Quick Practice\nNow read it once. Do not restart.\n")
    assert extract_tasks(bare) == []


# -- shapes that are not tasks, and blocks that cannot be prepared ------------------------


def page(text: str, media: list[dict[str, str]] | None = None) -> LessonSource:
    source: dict[str, object] = {"id": "page-1", "text": text}
    if media is not None:
        source["media"] = media
    return from_sources([source], title="Test", locale="en")


def test_a_worked_example_heading_with_nothing_set_under_it_is_a_heading() -> None:
    source = page(
        "Repeat Sentence\nYou hear one sentence once and repeat it.\n"
        "Worked example {{media:A1}}\nMany students are offered part-time jobs.\n"
        "Possible chunking: Many students / are offered part-time jobs.\n",
        [{"id": "A1", "kind": "audio", "title": "Audio 1", "about": "Many students"}],
    )
    assert extract_tasks(source) == []


def test_a_coached_worked_passage_does_not_turn_its_walkthrough_into_a_task_instruction():
    source = page(
        f"{HEADING_MARK}Worked Example\n"
        "Passage: The sailors travelled between several countries.\n"
        "Step 1 - Spot possible problem words: travelled, several.\n"
        "Step 2 - Find the flow: The sailors / travelled between several countries.\n"
        "Step 3 - Read once without restarting. If one word feels imperfect, continue.\n"
        f"{HEADING_MARK}A Simple Preparation Method\n"
        "Use preparation time to remove surprises.\n"
        f"{HEADING_MARK}Quick Practice\n"
        "Renewable energy technologies have developed rapidly.\n"
        "Before you read: Which words might slow you down?\n"
    )
    # The source's coaching and later exercise remain regular compiler material.
    assert extract_tasks(source) == []
    assert not task_paragraph_ids(extract_tasks(source))
    assert "Step 3 - Read once without restarting." in source.text()
    assert "Which words might slow you down?" in source.text()


def test_a_source_heading_ends_the_task_without_extending_its_key_or_walkthrough():
    passage = "The sailors travelled between several countries."
    source = page(
        f"{HEADING_MARK}Worked Example\nTask: Read the passage aloud.\n"
        f"{HEADING_MARK}PASSAGE\n{passage}\n"
        "Step 1 - Mark the groups in the passage.\n"
        "Step 2 - Read it with a natural rhythm.\n"
        f"{HEADING_MARK}Focus for this attempt\nKeep the same words.\n"
        f"{HEADING_MARK}A New Preparation Approach\n"
        "Start with the first phrase and keep moving forward.\n"
    )
    (found,) = extract_tasks(source)
    assert not found.problems and found.task is not None
    assert found.task.instruction == "Read the passage aloud."
    assert found.task.key == passage and found.task.stimulus.text == passage
    assert found.task.focus == ["Keep the same words"]
    assert "Mark the groups in the passage." in found.task.why_it_works
    heading = next(p for p in source.paragraphs if p.text == "A New Preparation Approach")
    assert heading.id not in found.paragraph_ids
    assert "Start with the first phrase" not in found.task.why_it_works


def test_a_worked_example_is_tried_first_only_where_the_document_says_so() -> None:
    """A worked example is a demonstration (TCY #19); one whose heading, instruction or
    tutor note has the learner try it before the model is marked tryFirst. A passage's own
    words never count."""
    passage = "The sailors travelled between several countries."

    def worked(tutor: str, shown: str = passage) -> Task:
        source = page(
            f"{HEADING_MARK}Worked Example\nTask: Read the passage aloud.\n"
            + (f"Tutor: {tutor}\n" if tutor else "")
            + f"{HEADING_MARK}PASSAGE\n{shown}\n"
            f"{HEADING_MARK}Model reading\n{shown}\n"
        )
        (found,) = extract_tasks(source)
        assert found.task is not None and found.task.role == "worked"
        return found.task

    assert not worked("").try_first
    assert worked("Let the student try it first, then play the model reading.").try_first
    assert not worked("", shown="We could try it first in a few classes.").try_first
    for name in ("PTE_Academic_Read_Aloud_Lesson", "PTE_Describe_Image_Lesson_2026"):
        tasks = [i.task for i in extract_tasks(source(name, "blocks")) if i.task]
        assert not any(t.try_first for t in tasks), name


def test_document_heading_provenance_survives_media_assignment():
    source = page(
        f"{HEADING_MARK}Printed Section",
        [{"id": "A1", "kind": "audio", "title": "Audio 1", "about": "A sentence."}],
    )
    (heading,) = source.paragraphs
    assert heading.kind == "heading" and heading.document_heading
    assert heading.media == ("A1",)
    inferred = page("Root\nThe answer is a short word.").paragraphs[0]
    assert inferred.kind == "heading" and not inferred.document_heading


def test_a_practice_block_with_no_instruction_is_left_out_and_reported_not_refused() -> None:
    """A miss disables that task only: its paragraphs stay the task's (its key is never
    shown), the problem is reported, and the rest of the lesson is prepared."""
    source = page(
        "Practice Task 1\nTutor: Play the recording and wait.\n"
        "What is the speaker's main point?\nA Birds. B Trees. C Rivers. D Roads.\n"
        "Key: B.\n"
    )
    found = extract_tasks(source)
    assert len(found) == 1 and found[0].task is None
    (problem,) = found[0].problems
    assert problem.problem == "Practice Task 1: has a stimulus but no instruction sentence to ask"
    assert not problem.blocking
    assert reading_problems(source, found) == [problem]
    key = next(p for p in source.paragraphs if p.text.startswith("Key:"))
    assert key.id in task_paragraph_ids(found)
    report = task_report(source, found)
    assert report["tasks"][0]["problems"] == [problem.problem]
    assert report["problems"][0]["severity"] == "warning"


def test_what_only_the_tutor_may_read_outside_every_task_stops_the_lesson() -> None:
    """A transcript or an answer guide no task holds would be shown by the plan: the one
    reading problem that blocks."""
    source = page(
        "Listening\nYou will hear a short talk about bees.\n"
        "Item 1\nTRANSCRIPT\nBees dance to show where the flowers are.\n"
    )
    found = extract_tasks(source)
    assert found == []
    (problem,) = reading_problems(source, found)
    assert problem.blocking and "TRANSCRIPT" in problem.problem
    assert task_report(source, found)["problems"][0]["severity"] == "blocking"


def test_a_task_with_no_printed_key_is_still_a_task() -> None:
    """The document prints no key: the task is taught and the attempt judged against the
    document's focus; nothing blocks the lesson and nothing is invented (18 Oct 2026)."""
    source = page(
        "Practice Task 1\nQUESTION / STIMULUS\n"
        "Listen to the recording and answer the multiple-choice question by selecting the "
        "correct response. Only one response is correct.\nPlay Audio 2\n"
        "What is the speaker's main point?\n"
        "A Birds matter.\nB Trees matter.\nC Rivers matter.\nD Roads matter.\n"
        "Student Focus:\n· Listen for the last sentence.\n"
    )
    found = extract_tasks(source)
    assert len(found) == 1 and isinstance(found[0], ExtractedTask)
    task = found[0].task
    assert task is not None and task.kind == "select_one" and task.key == ""
    assert found[0].problems == ()
    assert list(task.focus) == ["Listen for the last sentence"]


def test_a_recording_cue_binds_the_recording_the_document_links() -> None:
    script = "The results of the survey will be discussed at the meeting tomorrow."
    source = page(
        "Practice task 1\nTask: Listen once and repeat exactly what you hear. You have up to 15 "
        f"seconds to respond.\nAudio script for delivery: {script} [Play Audio 2] "
        "{{media:A2}}\n",
        [{"id": "A2", "kind": "audio", "title": "Play Audio 2", "about": script}],
    )
    (found,) = extract_tasks(source)
    assert found.task is not None
    assert found.task.stimulus.media == ["A2"] and found.task.stimulus.kind == "recording"
    assert found.task.stimulus.hidden_text == script and found.task.key == script


@pytest.mark.parametrize("dash", ["-", "–", "—"])
def test_a_task_heading_keeps_its_number_and_subtitle_as_the_document_writes_it(dash) -> None:
    # TCY: a "Process Diagram" heading stayed up while the map was on screen: the
    # extractor kept "Worked Example" and "Practice 2" and dropped what they show.
    instruction = (
        "Look at the image below. In 25 seconds, please speak into the microphone and "
        "describe in detail what the image is showing."
    )
    source = page(
        f"Worked Example 1 {dash} Bar Chart\nQUESTION / STIMULUS\n{instruction}\n"
        "Model response\nThe bar chart compares four types of holiday accommodation.\n"
        f"Worked Example 2 {dash} Process Diagram\nQUESTION / STIMULUS\n{instruction}\n"
        "Model response\nThe diagram shows how glass bottles are made.\n"
        f"Practice 2 {dash} Map\nQUESTION / STIMULUS\n{instruction}\n"
        "Student Focus: compare 1930 with 2010.\n"
    )
    found = extract_tasks(source)
    assert [item.heading for item in found] == [
        f"Worked Example 1 {dash} Bar Chart",
        f"Worked Example 2 {dash} Process Diagram",
        f"Practice 2 {dash} Map",
    ]
    assert all(item.task is not None for item in found)
    worked, process, practice = (item.task for item in found)
    assert worked.role == process.role == "worked" and practice.role == "practice"
    assert all(t.instruction.startswith("Look at the image below.") for t in (worked, practice))


def test_a_heading_dash_followed_by_prose_is_not_a_subtitle() -> None:
    source = page(
        "Practice Task 1 - read this first.\nQUESTION / STIMULUS\nLook at the image below. "
        "In 25 seconds, please speak into the microphone and describe in detail what the "
        "image is showing.\n"
    )
    (found,) = extract_tasks(source)
    assert found.heading == "Practice Task 1"


def test_a_later_mention_of_an_earlier_task_is_prose() -> None:
    source = page(
        "8. Practice Task 1: Identify the Essay Type The student reads each prompt and types, "
        "in one line per prompt, the essay type.\n1. Some people think schools should teach "
        "budgeting. To what extent do you agree?\nAnswer guide for the tutor 1: To what extent "
        "- a clear position.\n9. Practice Task 2: Build a Plan Using prompt 1 from Practice "
        "Task 1 (budgeting), ask the student to speak: a position sentence. Give the student "
        "five minutes to plan.\n"
    )
    found = extract_tasks(source)
    assert [i.heading for i in found] == [
        "8. Practice Task 1: Identify the Essay Type", "9. Practice Task 2: Build a Plan",
    ]
    assert found[1].task is not None and found[1].task.timing.total_minutes == 5
    assert found[1].task.instruction.startswith("Using prompt 1 from Practice Task 1 (budgeting)")


@pytest.mark.parametrize(
    "heading", ["Exercise 2", "Question 2", "Activity 2", "8. Exercise", "Practice Question"],
)
def test_a_task_opens_on_any_word_of_the_vocabulary(heading: str) -> None:
    """The words a task opens with are ``LIMITS.lesson.tasks.labels``, not one
    publisher's: a lone word opens a task only as a heading of its own or with its
    number."""
    source = page(
        f"{HEADING_MARK}{heading}\nQUESTION / STIMULUS\nLook at the image below. In 25 seconds, "
        "please speak into the microphone and describe in detail what the image is showing.\n"
    )
    (found,) = extract_tasks(source)
    assert found.heading == heading and found.task is not None
    assert found.task.kind == "speak_about" and found.task.role == "practice"


def test_a_section_heading_that_merely_names_the_task_opens_nothing() -> None:
    source = page(
        f"{HEADING_MARK}1. Question Type Overview\nYou hear a recording and choose an answer.\n"
        f"{HEADING_MARK}Understand the task\nThe task tests listening.\n"
        "Quick check: is every word heard?\n"
    )
    assert extract_tasks(source) == []
    assert not any(p.practice for p in source.paragraphs)
