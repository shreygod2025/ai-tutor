import re

import pytest

from tutor_agent.limits import ENUMS
from tutor_agent.tutor_language import _MESSAGES, response_locale, support_message

DEVANAGARI = re.compile(r"[ऀ-ॿ]")


@pytest.mark.parametrize("locale", ENUMS["locale"])
def test_no_spoken_string_is_written_in_devanagari(locale):
    """The voice cannot read Devanagari, so a Devanagari reply is heard as silence."""
    spoken = [support_message(kind, locale) for kind in _MESSAGES]
    offenders = [text for text in spoken if DEVANAGARI.search(text)]
    assert not offenders, f"Devanagari reaches the voice for locale {locale}: {offenders}"


def test_neutral_option_answer_keeps_active_language():
    assert response_locale("hi", "B") == "hi"
    assert response_locale("mixed", "12") == "mixed"
    assert response_locale("en", "Do not switch to Hindi") == "en"


def test_only_a_request_changes_the_language():
    assert response_locale("en", "Haan sir, samajh gaya") == "en"
    assert response_locale("en", "मुझे समझ नहीं आया") == "en"
    assert response_locale("hi", "I need one more example please") == "hi"


@pytest.mark.parametrize("current,text,expected", [
    ("en", "Hindi mein ek chhota hint do, answer mat batana.", "hi"),
    ("en", "Hindi mein ek hint do answer mat batana", "hi"),
    ("en", "Give me a hint in Hindi, don't reveal the answer.", "hi"),
    ("en", "हिंदी में एक संकेत दो, उत्तर मत बताना।", "hi"),
    ("hi", "Give me a hint in English, do not reveal the answer.", "en"),
    ("hi", "Answer mat batana, English mein hint do.", "en"),
    ("en", "Don't speak in Hindi.", "en"),
    ("en", "Hindi mein mat bolo.", "en"),
    ("en", "हिंदी में मत बोलो।", "en"),
    ("hi", "Do not switch to English.", "hi"),
    ("hi", "English mein mat bolo.", "hi"),
    ("mixed", "Don't use Hinglish.", "mixed"),
    ("hi", "Do not use Hindi; speak English.", "en"),
])
def test_language_negation_is_scoped_to_the_switch_command(current, text, expected):
    assert response_locale(current, text) == expected


@pytest.mark.parametrize("current,text,expected", [
    ("hi", "Please switch back to English and continue the lesson.", "en"),
    ("en", "Please switch back to Hindi.", "hi"),
    ("en", "Do not switch back to Hindi.", "en"),
])
def test_explicit_switch_back_is_persisted_and_negation_is_respected(current, text, expected):
    assert response_locale(current, text) == expected
