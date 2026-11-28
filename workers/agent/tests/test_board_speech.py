from tutor_agent.lesson.blueprint import BoardItem
from tutor_agent.lesson.board_speech import (
    asked_text,
    board_words,
    following,
    note_report,
    owed_words,
    said_as_written,
    spoken_share,
    window,
)

NOTE = BoardItem(id="s1b1", kind="note", text="Read Aloud is not a race")
POINTS = BoardItem(
    id="s1b2", kind="key_points", title="Three scoring areas", lines=["Content", "Fluency"]
)


def test_owed_words_is_the_note_text_or_the_list_title_and_lines():
    assert owed_words(NOTE) == "Read Aloud is not a race"
    assert owed_words(POINTS) == "Three scoring areas Content Fluency"
    assert window(NOTE) == 2
    assert window(POINTS) == 4


def test_following_takes_two_sentences_after_the_marker_and_stops_at_the_next():
    text = (
        "Here we go. [[s1b1]] Read Aloud is not a race. Slow and clear wins. Third one. "
        "[[s1b2]] Three scoring areas."
    )
    assert following(text, "s1b1") == "Read Aloud is not a race. Slow and clear wins."
    assert following(text, "s1b2") == "Three scoring areas."
    assert following(text, "s9b9") == ""


def test_a_note_said_then_explained_scores_full():
    text = "[[s1b1]] Read Aloud is not a race. Rushing costs you fluency marks, so slow down."
    report = note_report(NOTE, text)
    assert report["share"] == 1.0
    assert report["asWritten"] is True


def test_a_paraphrase_that_drops_the_note_words_scores_low():
    text = "[[s1b1]] Take it slow and steady and you'll pick up more marks."
    after = following(text, "s1b1")
    assert spoken_share(NOTE, after) == 0.0
    assert said_as_written(NOTE, after) is False


def test_the_note_words_in_a_different_order_count_as_spoken_but_not_as_written():
    text = "[[s1b1]] A race this is not, Read Aloud."
    after = following(text, "s1b1")
    assert spoken_share(NOTE, after) == 1.0
    assert said_as_written(NOTE, after) is False


def test_a_list_owes_its_title_and_every_line():
    text = "[[s1b2]] Three scoring areas. Content, that is the words. Fluency, that is the flow."
    report = note_report(POINTS, text)
    assert report["share"] == 1.0
    assert report["asWritten"] is True


def test_a_list_explained_without_naming_its_title_is_not_as_written():
    text = "[[s1b2]] You get marked on content and on fluency. Both matter."
    report = note_report(POINTS, text)
    assert report["share"] == 0.4
    assert report["asWritten"] is False


def test_a_long_list_gets_a_wider_window_than_a_note():
    text = (
        "[[s1b2]] Three scoring areas. Content is the words. And then. Fluency is the flow. Extra."
    )
    assert "Fluency" not in following(text, "s1b2")
    assert note_report(POINTS, text)["share"] == 1.0


def test_a_figure_on_the_board_is_spoken_as_a_number_word():
    note = BoardItem(id="s2b2", kind="note", text="30-40 seconds to prepare")
    text = "[[s2b2]] You get thirty to forty seconds to prepare. Use them."
    assert spoken_share(note, following(text, "s2b2")) == 1.0


def test_board_words_counts_every_phrase_the_voice_owes():
    assert board_words(()) == 0
    assert board_words((NOTE, POINTS)) == 6 + 5


def test_a_note_the_tutor_wrote_itself_is_measured_by_its_words():
    from tutor_agent.lesson.board_speech import marker_of

    adhoc = BoardItem(id="adhoc1", kind="note", text="Fluency is flow, not speed")
    assert marker_of(adhoc) == "note: Fluency is flow, not speed"
    text = "[[note: Fluency is flow, not speed]] Fluency is flow, not speed. Keep going."
    report = note_report(adhoc, text)
    assert report["share"] == 1.0 and report["asWritten"] is True


#: A made case of session 9f706d84 (t1c1kc), and a turn that read it aloud after its mark.
CASE = (
    "Two learners describe the same chart. Learner A says: 'England, Scotland, Wales, "
    "Northern Ireland; self-catering, caravan, camping, hotel.' Learner B says: 'Hotels were "
    "the most popular choice in three of the four regions, while caravan was lowest in "
    "England.'"
)
QUESTIONS = (
    "Which learner is doing what Describe Image asks for, and why? What is the other one "
    "doing wrong?"
)


def test_the_asking_runs_from_the_mark_to_its_last_question() -> None:
    assert asked_text("Here it is. [[ask]] Which one? And why? Take your time.") == (
        "Which one? And why?"
    )
    assert asked_text("Look. [[ask]] Tell me which one, and why.") == (
        "Tell me which one, and why."
    )
    assert asked_text("No mark here. Which one?") == ""
    # A pen mark inside the question keeps its words, as the voice says them.
    assert asked_text("[[ask]] Is [[highlight: the main feature]] the tallest bar?") == (
        "Is the main feature the tallest bar?"
    )


def test_a_case_read_aloud_after_the_mark_is_the_case_never_the_question() -> None:
    said = f"[[t1c1kc]] Here is a case. [[ask]] {CASE} {QUESTIONS}"
    assert asked_text(said, [CASE]) == QUESTIONS
    assert asked_text(said).startswith("Two learners describe")  # no case: as before
    # Part of the case read, sentence by sentence, is left out the same way.
    assert asked_text(f"[[ask]] Two learners describe the same chart. {QUESTIONS}",
                      [CASE]) == QUESTIONS
    # A sentence of the question that shares some of the case's words is the question's.
    assert asked_text("[[ask]] Which of the two learners describe the same chart better?",
                      [CASE]) == "Which of the two learners describe the same chart better?"
    # A turn that only reads the case keeps it: something was asked.
    assert asked_text(f"[[ask]] {CASE}", [CASE]).startswith("Two learners describe")


def test_the_asking_starts_after_the_last_sentence_that_reads_the_case() -> None:
    """Session c1011c5e, ledger 10.1: the case's own question read aloud, after a sentence
    that only sets it up, before the instruction that is the asking."""
    case = ("An imaginary friend is about to take Describe Image for the first time and asks "
            "you two things: what is it marked on, and what does a really good answer do?")
    said = ("[[ask]] In it, an imaginary friend is about to take Describe Image for the first "
            "time and asks you two things. What is it marked on, and what does a really good "
            "answer do? Answer both of those for your friend.")
    assert asked_text(said, [case]) == "Answer both of those for your friend."
