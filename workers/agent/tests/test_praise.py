from tutor_agent.praise import compute_praise_allowed, strip_praise


def test_correct_on_topic_allows_praise() -> None:
    assert compute_praise_allowed("correct", "on_topic", "complete") is True


def test_wrong_answer_cannot_be_praised() -> None:
    assert compute_praise_allowed("incorrect", "on_topic", "complete") is False


def test_off_topic_correctness_still_blocks_praise() -> None:
    assert compute_praise_allowed("correct", "off_topic", "complete") is False


def test_strip_praise_removes_copy() -> None:
    assert strip_praise("Well done. The answer is Paris.") == "The answer is Paris."
    assert strip_praise("That's right! Great job. The answer is Paris.") == "The answer is Paris."


def test_only_a_sentence_that_is_nothing_but_praise_goes() -> None:
    assert strip_praise("Well done!") == ""
    assert strip_praise("Excellent.") == ""
    assert strip_praise("Great job, Priya!", name="Priya") == ""
    assert strip_praise("Exactly, Rakesh.", name="Rakesh") == ""
    # The learner's name is not a content word; any other word is (an opening praise
    # clause goes, and what follows it stays).
    assert strip_praise("Great job, Priya!") == "Priya!"
    assert strip_praise("Well done! The present perfect is the tense here.", name="Priya") == (
        "The present perfect is the tense here."
    )
    kept = "Hold it for exactly forty seconds, with a brilliant hook."
    assert strip_praise(kept) == kept
    assert strip_praise("Perfect. The present perfect is the tense.") == (
        "The present perfect is the tense."
    )
    # A board marker in a dropped sentence stays for the board.
    assert strip_praise("[[s1b1]] Excellent. Next idea.") == "[[s1b1]] Next idea."
    assert strip_praise("शाबाश! अब अगला वाक्य।") == "अब अगला वाक्य।"


def test_exactly_is_praise_only_as_a_verdict() -> None:
    from tutor_agent.praise import praise_only, strip_praise

    assert praise_only("Exactly!") and praise_only("Yes, exactly.")
    assert not praise_only("You select exactly one of them.")
    kept = "You select exactly one of them. Exactly. The text comes second."
    assert strip_praise(kept) == "You select exactly one of them. The text comes second."


def test_perfect_is_praise_only_as_a_verdict() -> None:
    # A/B ab-confirm1, 5 Nov 2026 (Describe Image, expert, turn 19): "Present perfect is
    # about an action reaching into now" on an incorrect answer read as praise to the lab's
    # gate. The grammar term and the adjective are words of the subject; "Perfect." is praise.
    import re

    from tutor_agent.praise import PRAISE_PATTERNS, praise_only, strip_praise

    vocabulary = re.compile("|".join(PRAISE_PATTERNS), re.IGNORECASE)
    for subject in ("Present perfect is about an action reaching into now.",
                    "You don't need a perfect answer to earn marks.",
                    "The past perfect comes before another past event."):
        assert vocabulary.search(subject) is None, subject
        assert strip_praise(subject) == subject
    assert praise_only("Perfect!") and praise_only("Yes, perfect.")
    assert praise_only("That's perfect.") and praise_only("That was perfect, Priya.",
                                                          name="Priya")
    assert strip_praise("Yes, perfect, went is the past of go.") == "Went is the past of go."


def test_an_opening_praise_clause_goes_and_the_sentence_after_it_stays() -> None:
    # 3 Nov 2026 lab (Read Aloud, weak learner, turn 26): a clarify that may not praise
    # opened "That's right, a slash is only a small pause". The clause goes; the
    # explanation is said.
    from tutor_agent.praise import strip_praise

    said = "That's right, a slash is only a small pause, and not a full stop."
    assert strip_praise(said) == "A slash is only a small pause, and not a full stop."
    assert strip_praise("Yes, that's exactly it: marks are taken away.") == (
        "Marks are taken away."
    )
    assert strip_praise("That's right, Rakesh, a slash is short.", name="Rakesh") == (
        "A slash is short."
    )
    # A clause not closed by punctuation, or praise words elsewhere, are not an opening.
    assert strip_praise("That's right where the pause goes.") == (
        "That's right where the pause goes."
    )
    assert strip_praise("You select exactly one of them.") == "You select exactly one of them."


def test_the_board_note_is_cleaned_like_the_speech() -> None:
    from tutor_agent.praise import strip_praise

    assert strip_praise("[[note: Well done]] A slash is short.") == "A slash is short."
    assert strip_praise("[[note: Perfect, slash = short pause]] It is short.") == (
        "[[note: Slash = short pause]] It is short."
    )


def test_a_dash_or_a_note_label_is_never_a_praise_clause():
    # Re-review N5, 3 Nov: a bare hyphen closed a praise clause, so "Perfect-tense verbs"
    # lost its first word, and a note's own label naming the grammar was stripped.
    from tutor_agent.praise import strip_praise

    for kept in ("Perfect-tense verbs take have.", "Perfect - continuous forms use been."):
        assert strip_praise(kept) == kept
    label = "[[note: Perfect: have + past participle]] It takes have."
    assert strip_praise(label) == label
    # A whole praise phrase closed by a sentence break or a comma still goes, in a note too.
    assert strip_praise("[[note: Perfect, slash = short pause]] It is short.") == (
        "[[note: Slash = short pause]] It is short."
    )


def test_a_note_is_cleaned_before_the_speech_is_split_at_its_full_stops():
    # Re-review N5: the speech was split first, cutting the note at its own full stop, so
    # "Well done" stayed on the board.
    from tutor_agent.praise import strip_praise

    assert strip_praise("Perfect! [[note: Well done. Next is B]]") == "[[note: Next is B]]"
    assert strip_praise("[[note: Slash = pause. Use it.]] Good timing.") == (
        "[[note: Slash = pause. Use it.]] Good timing."
    )
