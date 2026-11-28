"""The words the voice would misread, respelt for the voice alone (TCY #28; 1 Oct 2026:
"Read Aloud" was said "Red Aloud", "DE" as the Hindi word)."""

from __future__ import annotations

from tutor_agent.config import PROVIDERS
from tutor_agent.speech_units import VoiceSpelling

SPELL = VoiceSpelling(PROVIDERS["speechOut"])


def test_an_exam_acronym_is_spelt_letter_by_letter_for_the_voice():
    assert SPELL("PTE is scored by a machine.") == "P T E is scored by a machine."
    assert SPELL("In PTE Academic you speak first.") == "In P T E Academic you speak first."
    assert SPELL("The letters DE come next.") == "The letters D E come next."
    assert SPELL("Your PTE's speaking part.") == "Your P T E's speaking part."
    assert SPELL("Aapko PTE mein yeh karna hai.") == "Aapko P T E mein yeh karna hai."


def test_an_acronym_said_as_a_word_is_left_for_the_voice_to_say():
    words = PROVIDERS["speechOut"]["acronyms"]["saidAsWords"]
    assert "IELTS" in words and "TOEFL" in words
    assert SPELL("IELTS and TOEFL are different.") == "IELTS and TOEFL are different."
    assert SPELL("PTE or IELTS?") == "P T E or IELTS?"


def test_ordinary_words_headings_and_hindi_are_left_alone():
    # One capital, a word longer than an acronym, a heading in capitals, a contraction.
    assert SPELL("I think A is the answer.") == "I think A is the answer."
    assert SPELL("The ACADEMIC module.") == "The ACADEMIC module."
    assert SPELL("Mujhe de do. Read the GRAPH TITLE first.") == (
        "Mujhe de do. Read the GRAPH TITLE first."
    )
    assert SPELL("You CAN'T skip it.") == "You CAN'T skip it."
    assert SPELL("कुल 55 छात्र हैं।") == "कुल 55 छात्र हैं।"


def test_a_one_off_respelling_is_matched_in_any_case_and_keeps_its_case():
    assert SPELL("Read Aloud is one task.") == "Reed Aloud is one task."
    assert SPELL("Read aloud, once.") == "Reed aloud, once."
    assert SPELL("You read aloud, once.") == "You reed aloud, once."
    # A heading in capitals keeps its capitals and is not spelt out.
    assert SPELL("READ ALOUD comes first.") == "REED ALOUD comes first."
    # Whole words only.
    assert SPELL("I have read it. Already.") == "I have read it. Already."


def test_no_respelling_without_its_limits():
    plain = VoiceSpelling({})
    assert plain("PTE and Read Aloud.") == "PTE and Read Aloud."


def test_the_tutor_is_told_the_voice_spells_a_word_in_capitals():
    from tutor_agent.lesson.prompts import TUTOR_SYSTEM

    flat = " ".join(TUTOR_SYSTEM.split())
    assert ("No word in capitals for emphasis: the voice spells a word in capitals letter by "
            "letter, the way it says an abbreviation.") in flat
    # A formula is read aloud as a teacher reads it; the board holds it as written.
    assert "a formula or a symbol the way a teacher reads it aloud" in flat
