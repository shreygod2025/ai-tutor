"""English to Hindi and back without losing the lesson: the language is the lesson's, in code."""

from __future__ import annotations

import random

from support import HANDS_OVER, _live, blueprint, judgment, speak, to_check
from tutor_agent.lesson.engine import LANGUAGE_MARK, Beat, LessonEngine
from tutor_agent.lesson.latin import Romaniser, romanise
from tutor_agent.lesson.prompts import MIRROR_RULE
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import agent_instructions, finish_turn
from tutor_agent.tutor_language import response_locale

ASKS_FOR_HINDI = "Mujhe Hindi mein samjhao please, English mein thoda mushkil lag raha hai."


def _asked(engine: LessonEngine) -> None:
    """Taught up to the first check, which is open."""
    to_check(engine)


def _read_as_a_question(engine: LessonEngine, beat: Beat) -> Beat:
    """Their words, assessed as a question back: the check stays open."""
    selected = accept_assessment(
        engine, beat, judgment(engine, beat, "question", intent="question", reason="question"),
    )
    assert selected.decision.action == "clarify"
    return selected


def test_hindi_words_do_not_flip_the_lesson_and_the_mirror_rule_holds_for_every_card():
    # User decision, 18 Oct 2026: no word of the learner's changes the lesson's language;
    # the card states the lesson's language once and the model mirrors the learner's mix,
    # by the rule the system message states once for every card (REDESIGN 5.1).
    engine = LessonEngine(blueprint())
    assert agent_instructions(engine.blueprint, "").count(MIRROR_RULE) == 1
    opening = engine.opening()
    assert engine.locale == "en" and "LANGUAGE: English" in opening.card
    assert MIRROR_RULE not in opening.card and opening.card.count(LANGUAGE_MARK) == 1
    speak(engine, opening)
    for heard in (
        "Haan, a steady pace",
        "Mujhe lagta hai steady pace zyada accha hai",
        "यह वाला हिस्सा फिर से समझाओ",
    ):
        beat = engine.on_learner(heard)
        assert engine.locale == "en", heard
        assert "LANGUAGE: English" in beat.card and MIRROR_RULE not in beat.card, heard
        assert beat.card.count(LANGUAGE_MARK) == 1, heard
        engine.floor_open = True


def test_a_language_asked_for_by_name_holds_whatever_they_speak_next():
    engine = LessonEngine(blueprint())
    speak(engine, engine.opening())
    engine.on_learner(ASKS_FOR_HINDI)
    assert engine.locale == "hi"
    engine.on_learner("I think the steady pace is better for the listener")
    assert engine.locale == "hi"
    other = LessonEngine(blueprint())
    other.restore(engine.snapshot())
    other.on_learner("I think the steady pace is better for the listener")
    assert other.locale == "hi"


def test_a_request_for_hindi_holds_for_every_later_turn_and_the_lesson_keeps_its_place():
    engine = LessonEngine(blueprint())
    _asked(engine)
    place = (engine.index, engine.stage, engine.pending_check, engine.pending_question)
    beat = engine.on_learner(ASKS_FOR_HINDI)
    assert engine.locale == "hi"
    assert "LANGUAGE: Hindi, typed in Latin letters" in beat.card
    beat = _read_as_a_question(engine, beat)
    assert "LANGUAGE: Hindi, typed in Latin letters" in beat.card
    # They carry on in English words: the lesson stays in the language they asked for.
    finished = finish_turn(engine, beat, f"VERDICT: question\n{HANDS_OVER}")
    assert (engine.index, engine.stage, engine.pending_check, engine.pending_question) == place
    later = finished.next_beat or engine.on_learner("can you give me an example of that")
    assert engine.locale == "hi" and "LANGUAGE: Hindi" in later.card
    assert later.card.count(LANGUAGE_MARK) == 1


def test_a_question_asked_in_hindi_is_the_hand_over_and_is_not_asked_twice():
    engine = LessonEngine(blueprint())
    beat = engine.opening()
    while beat.then is None or not beat.then.asks:
        beat = speak(engine, beat).next_beat
    # The check is written live: an instruction in Hindi, with no question mark, is the
    # question as the learner heard it, and nothing asks it again.
    asked = "Ab mujhe batao, sabse zaroori cheez kaunsi lagi."
    finished = finish_turn(engine, beat, f"Yeh idea hai. [[ask]] {asked}")
    assert finished.next_beat is None and engine.floor_open
    assert engine.open_check is not None and engine.open_check.question == asked


def test_switching_back_to_english_is_named_on_the_card_too():
    engine = LessonEngine(blueprint())
    _asked(engine)
    engine.on_learner(ASKS_FOR_HINDI)
    beat = engine.on_learner("Please switch back to English now.")
    assert engine.locale == "en" and "LANGUAGE: English" in beat.card


def test_the_language_survives_a_restart():
    engine = LessonEngine(blueprint())
    _asked(engine)
    engine.on_learner("Hinglish mein bolo")
    other = LessonEngine(blueprint())
    other.restore(engine.snapshot())
    assert other.locale == "mixed"
    resumed = other.resume_beat() or other.on_learner("ok")
    assert "LANGUAGE: Hinglish" in resumed.card


def test_the_session_voice_follows_the_lesson_language():
    live, state, _waits = _live()
    heard: list[str] = []
    state.speak_in = heard.append
    live.engine.opening()
    card = live.user_turn(ASKS_FOR_HINDI)
    assert heard == ["hi"] and "LANGUAGE: Hindi" in card


def test_saying_a_language_is_hard_is_not_asking_for_it():
    assert response_locale("en", ASKS_FOR_HINDI) == "hi"
    assert response_locale("en", "English mein samajh nahi aa raha Hindi mein bolo") == "hi"
    assert response_locale("hi", "English mein thoda mushkil lag raha hai") == "hi"
    assert response_locale("en", "I find Hindi difficult") == "en"
    # A stock English phrase from a learner who asked for Hindi does not undo their request.
    assert response_locale("hi", "Can you give me an example?") == "hi"
    assert response_locale("en", "nahi, mujhe lagta hai second one") == "en"


def test_devanagari_is_written_out_in_latin_letters_for_the_voice():
    assert romanise("सही पकड़ा, Rakesh.") == "sahi pakda, Rakesh."
    assert romanise("कोई बात नहीं, बहुत लोग यही सोचते हैं।") == (
        "koi baat nahin, bahut log yahi sochte hain."
    )
    assert romanise("मैं यहाँ हूँ, क्या समझ में आया?") == "main yahaan hoon, kya samajh mein aaya?"
    assert romanise("English stays as it is: 30-40 seconds.") == (
        "English stays as it is: 30-40 seconds."
    )


def test_a_stream_split_anywhere_is_written_out_the_same():
    text = "Bilkul, [[note: सही *जवाब*]] सही जवाब है। Ab aage बढ़ते हैं"
    whole = romanise(text)
    rng = random.Random(3)
    for _ in range(100):
        stream, said, position = Romaniser(), "", 0
        while position < len(text):
            step = rng.randint(1, 6)
            said += stream.feed(text[position : position + step])
            position += step
        assert said + stream.flush() == whole


def test_a_turn_that_wrote_devanagari_reaches_the_learner_in_latin_letters():
    engine = LessonEngine(blueprint())
    _asked(engine)
    beat = _read_as_a_question(engine, engine.on_learner(ASKS_FOR_HINDI))
    finished = finish_turn(
        engine, beat, "VERDICT: question\nकोई बात नहीं. [[note: सही जवाब]] सही जवाब. Clear hai?"
    )
    assert finished.speech == "koi baat nahin. sahi javaab. Clear hai?"
    assert [item.text for item in finished.reveals if item.kind == "note"][0] == "sahi javaab"
