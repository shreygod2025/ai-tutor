import asyncio

import pytest

from tutor_agent.spoken_text import (
    SpokenTextPolicy,
    caption_stream,
    ends_sentence,
    plain_words,
    spoken_symbols,
    spoken_text_stream,
)


async def _collect(stream) -> str:
    return "".join([part async for part in stream])


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Wait 55-s.", "Wait fifty-five seconds."),
        ("Wait 55s.", "Wait fifty-five seconds."),
        ("The score is 55%.", "The score is fifty-five percent."),
        ("Use 3.5 litres.", "Use three point five litres."),
        ("This is the 21st example.", "This is the twenty-first example."),
        ("Take 10–15 minutes.", "Take ten to fifteen minutes."),
        ("Read pages 10-15.", "Read pages ten to fifteen."),
        ("It costs ₹30.", "It costs thirty rupees."),
        ("Choose 55.", "Choose fifty-five."),
        ("There are 125 students.", "There are one hundred twenty-five students."),
    ],
)
def test_english_spoken_forms(source: str, expected: str) -> None:
    assert SpokenTextPolicy().apply(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "Let me show you one example.",
        "Let me write this on the board. Write one sentence about Delhi. Notice the verb.",
        "I'll draw the table now.",
        "The document says the hook comes first.",
        "According to the lesson, the verb moves.",
    ],
)
def test_every_sentence_is_spoken_as_written(source: str) -> None:
    assert SpokenTextPolicy().apply(source) == source
    assert plain_words(source) == source


def test_emphasis_marks_are_ink_and_only_their_words_are_said() -> None:
    assert plain_words("Ring the *verb* and highlight =the noun= here.") == (
        "Ring the verb and highlight the noun here."
    )
    assert plain_words("Let me write [[the passive voice]] down.") == (
        "Let me write [[the passive voice]] down."
    )


def test_policy_is_idempotent() -> None:
    policy = SpokenTextPolicy()
    once = policy.apply("Use 55-s, then write one sentence.")
    assert policy.apply(once) == once


def test_no_symbol_reaches_the_voice() -> None:
    """Live, 5 Nov 2026 (session c97eccc0): a board label's "→" was handed to the voice
    ("Irrelevant, too limited, memorised → Content 0"). The voice's own text policy says a
    sign a teacher reads off a board as its word, in English, and every other sign as
    nothing; the caption keeps the written form."""
    policy = SpokenTextPolicy()
    assert policy.apply("Irrelevant, too limited, memorised → Content 0.") == (
        "Irrelevant, too limited, memorised to Content zero."
    )
    assert policy.apply("Complex visual → clear, original description.") == (
        "Complex visual to clear, original description."
    )
    assert policy.apply("Have + past participle, and 2 × 3 = 6.") == (
        "Have plus past participle, and two times three equals six."
    )
    assert policy.apply("Raw data -> main feature => key points.") == (
        "Raw data to main feature to key points."
    )
    assert policy.apply("Criterion | Score ✓") == "Criterion Score"
    assert policy.apply(policy.apply("memorised → Content 0")) == "memorised to Content zero"
    # In another language no English word stands in for a sign: it is said as nothing.
    assert SpokenTextPolicy(locale="hi-IN").apply("याद किया → Content 0") == "याद किया Content 0"
    assert spoken_symbols("₹30 and 55%") == "₹30 and 55%"
    # The caption keeps what was written.
    assert plain_words("memorised → Content 0") == "memorised → Content 0"


def test_non_english_locale_does_not_force_english_number_words() -> None:
    assert SpokenTextPolicy(locale="hi-IN").apply("कुल 55 छात्र हैं।") == "कुल 55 छात्र हैं।"


def test_stream_policy_handles_numbers_split_across_model_deltas() -> None:
    async def source():
        for chunk in ("Wait 5", "5-s. Let me write this. ", "Notice 3.5 litres."):
            yield chunk

    assert (
        asyncio.run(_collect(spoken_text_stream(source())))
        == "Wait fifty-five seconds. Let me write this. Notice three point five litres."
    )


def test_transcript_and_voice_keep_the_same_sentences() -> None:
    chunks = ("Let me put this up. ", "The score is 55%.")

    async def source():
        for chunk in chunks:
            yield chunk

    spoken = asyncio.run(_collect(spoken_text_stream(source())))
    shown = asyncio.run(_collect(caption_stream(source())))

    # The same words in both — that is the invariant. Only the rendering of the
    # number differs: a subtitle shows digits, a voice says words.
    assert spoken == "Let me put this up. The score is fifty-five percent."
    assert shown == "Let me put this up. The score is 55%."


def test_clause_boundary_flushes_before_the_sentence_ends() -> None:
    async def source():
        yield "Right, the thing to notice about the passive voice here, "
        yield "is that the object comes first."

    parts: list[str] = []

    async def collect() -> None:
        async for part in caption_stream(source()):
            parts.append(part)

    asyncio.run(collect())
    # Two flushes, not one: the synthesiser starts on the first clause instead of
    # holding the whole reply until the full stop arrives.
    assert len(parts) == 2
    assert parts[0].startswith("Right, the thing to notice")
    assert "".join(parts).endswith("the object comes first.")


@pytest.mark.parametrize(
    ("piece", "ends"),
    [
        ("Keep the reading steady.", True),
        (" Is that the third one? ", True),
        ("That is it!", True),
        ("पहले क्रिया देखिए।", True),
        ("That is the idea of this part, ", False),
        ("put plainly", False),
        ("", False),
    ],
)
def test_a_piece_ends_a_sentence_where_the_caption_path_cuts_one(piece: str, ends: bool):
    """What the voice sends at once (``rumik_tts.TutorSynthesisStream``): a piece whose last
    mark ends a sentence; a clause the caption path cut waits for the rest of its sentence."""
    assert ends_sentence(piece) is ends


def test_a_devanagari_sentence_flushes_on_its_danda() -> None:
    async def source():
        yield "पहले क्रिया देखिए। "
        yield "अब वाक्य पढ़िए।"

    parts: list[str] = []

    async def collect() -> None:
        async for part in caption_stream(source()):
            parts.append(part)

    asyncio.run(collect())
    assert len(parts) == 2
    assert parts[0].strip() == "पहले क्रिया देखिए।"


def test_a_delta_ending_on_punctuation_keeps_the_space_before_the_next_word():
    async def heard(stream, chunks: list[str]) -> str:
        async def model():
            for chunk in chunks:
                yield chunk

        return "".join([piece async for piece in stream(model())])

    # Real DeepSeek deltas: the full stop arrives alone and the space rides the next word.
    deltas = ["Imagine", " this", ",", " Ve", "er", ".", " A", " sentence", " plays", " once", "."]
    for stream in (spoken_text_stream, caption_stream):
        text = asyncio.run(heard(stream, deltas))
        assert text == "Imagine this, Veer. A sentence plays once.", stream.__name__
    # Every sentence is said, in its place, with its gaps.
    assert asyncio.run(
        heard(spoken_text_stream, ["Nice.", " Let me write this down.", " Next", " one."])
    ).split() == ["Nice.", "Let", "me", "write", "this", "down.", "Next", "one."]
    # Words written together by the model stay together: nothing is invented.
    assert asyncio.run(heard(spoken_text_stream, ["e.g.", " this"])) == "e.g. this"


def test_the_tutor_prompt_says_everything_it_writes_is_spoken() -> None:
    # User, 18 Oct 2026: the model writes for a voice engine inside a speech-to-text, model,
    # text-to-speech pipeline; complete spoken sentences, not telegraphic ones.
    from tutor_agent.lesson.prompts import TUTOR_SYSTEM

    assert "Everything you write is read aloud by a voice engine" in TUTOR_SYSTEM
    assert "complete spoken sentences, each with a verb" in TUTOR_SYSTEM
    assert "no dash or colon standing in for words" in TUTOR_SYSTEM
    assert "There are three scoring areas, and each of them is scored out of five." in TUTOR_SYSTEM
