"""The lesson's language, owned by code: it changes only when the learner asks for a
language. Which mix of English and Hindi a learner just spoke is the model's reading, turn
by turn, never a word count (user decision, 18 Oct 2026)."""

from __future__ import annotations

import re

from tutor_agent.limits import ENUMS

_LANGUAGE = r"(?:english|angrezi|hindi|hinglish|हिंदी|हिन्दी|अंग्रेज़?ी|हिंग्लिश|हिंगलिश)"
_COMMAND = (
    r"(?:switch|speak|use|talk|respond|reply|explain|translate|bolo|bolna|samjhao|batao|"
    r"बोलो|बोलना|समझाओ|बताओ)"
)
#: Naming a language to say it is hard ("English mein thoda mushkil lag raha hai") is the
#: reason for a switch, not a request for that language: those words are set aside.
_TROUBLE = re.compile(
    _LANGUAGE + r"(?:\s+(?!" + _LANGUAGE + "|" + _COMMAND + r")\S+){0,3}?\s+"
    r"(?:mushkil|difficult|hard|tough|dikkat|kamzor|weak|samajh\s+nahin?|nahin?\s+samajh|"
    r"मुश्किल|दिक्कत|समझ\s+नहीं)"
)


def response_locale(current: str, text: str) -> str:
    """The language to teach in after the learner said ``text``: the one they asked for, or
    ``current``. Only a request changes it: an answer with a Hindi word in it, or an English
    phrase from a learner who asked for Hindi, leaves the lesson in the language it is in."""
    if current not in ENUMS["locale"]:
        raise ValueError("unsupported response locale")
    value = text.casefold().strip()
    # Negating answer disclosure is independent of choosing a response language:
    # "Hindi mein hint do, answer mat batana" explicitly requests Hindi.
    # Recognize negation around the language command, not anywhere in the message.
    negative = r"(?:\b(?:don't|don’t|do not|never|not|nahi|nahin|mat)\b|नहीं|मत)"
    negated_language = (
        negative + r"\s+(?:please\s+)?(?:" + _COMMAND + r"\s+)?"
        r"(?:back\s+)?(?:(?:to|in|into)\s+)?" + _LANGUAGE + r"|"
        + _LANGUAGE + r"\s+(?:(?:mein|me|में)\s+)?(?:" + _COMMAND + r"\s+)?" + negative
    )
    for clause in re.split(r"[,;.!?।]|\bbut\b|\blekin\b|लेकिन", value):
        clause = _TROUBLE.sub(" ", clause).strip()
        if re.search(negated_language, clause):
            continue
        if re.search(
            r"\bhinglish\b|हिंग्लिश|हिंगलिश|(?:hindi.*english|english.*hindi).*mix", clause
        ):
            return "mixed"
        if re.search(
            r"(?:in|speak|use|switch(?:\s+back)?\s+to)\s+(?:english|angrezi)\b|"
            r"(?:english|angrezi)\s+(?:please|mein|me|में)\b|अंग्रेज़?ी\s+में", clause
        ) or clause in {"english", "angrezi"}:
            return "en"
        if re.search(
            r"(?:in|speak|use|switch(?:\s+back)?\s+to)\s+hindi\b|hindi\s+(?:please|mein|me|में)\b|"
            r"हिन्दी\s+में|हिंदी\s+में", clause
        ) or clause == "hindi":
            return "hi"
    return current


#: Hindi is spoken, never written in Devanagari: the voice cannot read that script, so a
#: Devanagari string here is silence. `hi` is Hindi in Latin letters, `mixed` is Hinglish.
_MESSAGES = {
    "correct": {
        "en": "That is correct.",
        "hi": "Yeh uttar sahi hai.",
        "mixed": "Yeh answer sahi hai.",
    },
    "incorrect": {
        "en": "Not quite. Let’s check the evidence together.",
        "hi": "Yeh uttar sahi uttar se mel nahi khata.",
        "mixed": "Yeh answer sahi answer se match nahi karta.",
    },
    "clarify": {
        "en": "Please say just your answer or option choices so I can check them fairly.",
        "hi": "Kripya keval apna uttar ya chune hue vikalp bataiye, taaki main unhe jaanch sakun.",
        "mixed": "Sirf apna answer ya selected options batao, taaki main unhe check kar sakun.",
    },
    "defer": {
        "en": "We can leave this item for later. It is recorded as deferred.",
        "hi": "Is prashn ko baad ke liye chhod dete hain. Ise abhi poora nahi maana jayega.",
        "mixed": (
            "Is question ko baad ke liye chhod dete hain. Yeh abhi complete nahi maana jayega."
        ),
    },
    "choices": {
        "en": "You can also ask for an explanation or skip this item.",
        "hi": "Aap iska uttar samjhane ke liye keh sakte hain, ya yeh prashn chhod sakte hain.",
        "mixed": "Aap explanation maang sakte ho, ya yeh question skip kar sakte ho.",
    },
    "reading_upload": {
        "en": "Let me take a look at this.",
        "hi": "Ek second, ise dekhte hain.",
        "mixed": "Ek second, yeh file dekhte hain.",
    },
    "answer": {
        "en": "The answer is {answer}.",
        "hi": "Sahi uttar hai: {answer}.",
        "mixed": "Sahi answer hai: {answer}.",
    },
    # Presence (``LiveLesson.acknowledge_presence``): said while a question is open, which
    # stays open and is never asked again by these.
    "presence": {
        "en": "I'm here. Take your time.",
        "hi": "Main yahin hoon. Aaram se sochiye.",
        "mixed": "Main yahin hoon. Take your time.",
    },
    "presence_board": {
        "en": "I'm here. Take your time; the question is on the board.",
        "hi": "Main yahin hoon. Aaram se sochiye, sawaal board par likha hai.",
        "mixed": "Main yahin hoon. Take your time, question board pe likha hai.",
    },
    "presence_more": {
        "en": "Go on.",
        "hi": "Haan, aage boliye.",
        "mixed": "Haan, aage boliye.",
    },
    "presence_listening": {
        "en": "I'm listening whenever you're ready.",
        "hi": "Jab aap taiyaar hon, boliye.",
        "mixed": "Jab aap ready hon, boliye.",
    },
}


def support_message(kind: str, locale: str) -> str:
    if locale not in ENUMS["locale"]:
        raise ValueError("unsupported response locale")
    return _MESSAGES[kind][locale]
