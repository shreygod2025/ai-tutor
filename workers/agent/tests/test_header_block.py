"""A turn's opening header block never reaches the voice, the journal or the lesson's
memory, whichever of the protocol's header names it holds and wherever the stream breaks.

Live, 3 Nov 2026, with Claude Haiku: teaching turns opened "INTENT: teach" or "VERDICT:
none" before their TONE line. The hold read only the TONE line a teaching card asks for, so
it ended on the first chunk ("INTENT: te"), and the rest of the block went to the voice and
the journal: "ach VERDICT: none TONE: cheerful", "er VERDICT: correct TONE: cheerful",
"INTENT: none Good, Asha". The streams below are those turns as the journal kept them:
each chunk boundary shows there as the space put after unlabelled words ("V ERDICT",
"cheer ful", "As ha"), and the first chunk is the one the hold ended on.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from support import _live, unasked
from tutor_agent.expression import expression_text
from tutor_agent.lesson.tone import (
    HEADER_PREFIXES,
    INTENT_PREFIX,
    TONE_PREFIX,
    VERDICT_PREFIX,
    header_fragment,
    split_headers,
)

#: (name, chunks as they arrived, what the voice gets, the tone the turn proposed)
OBSERVED = [
    (
        "run3 turn 3: 'ach TONE: emp athetic'",
        [
            "INTENT: te", "ach\nTONE: emp", "athetic\n\n<speech>That's a really useful thing",
            " to have noticed about yourself, Asha.</speech>",
            " <speech>[[s1b1]] Not a race: accurate, clear, smooth.</speech>",
        ],
        "That's a really useful thing to have noticed about yourself, Asha. "
        " [[s1b1]] Not a race: accurate, clear, smooth.",
        "empathetic",
    ),
    (
        "run3 turn 7: 'TONE: emp athetic'",
        [
            "INTENT: none\n", "TONE: emp", "athetic",
            "\n<speech>Stopping on long words is what Oral Fluency measures.</speech>",
        ],
        "Stopping on long words is what Oral Fluency measures.",
        "empathetic",
    ),
    (
        "run3 turn 11: 'er V ERDICT: corre ct TONE:'",
        [
            "INTENT: answ", "er\n\nV", "ERDICT: corre", "ct\n\nTONE: che",
            "erful\n\n<speech>Your school story fits this exactly, Asha.</speech>",
        ],
        "Your school story fits this exactly, Asha.",
        "cheerful",
    ),
    (
        "run3 turn 24: 'V ERDICT: none TONE: cheer ful'",
        [
            "INTENT: none\n", "V", "ERDICT: none", "\nTONE: cheer", "ful",
            "\n<speech>Let's look at one more point, the endings of words.</speech>",
        ],
        "Let's look at one more point, the endings of words.",
        "cheerful",
    ),
    (
        "run4 turn 11: 'IN TENT: none'",
        [
            "TONE: cheerful\n", "IN", "TENT: none",
            "\n<speech>Good, Asha, I can hear you clearly now.</speech>",
        ],
        "Good, Asha, I can hear you clearly now.",
        "cheerful",
    ),
    (
        "run5 turn 7: 'ach V ERDICT: none TONE: cheer'",
        [
            "INTENT: te", "ach\nV", "ERDICT: none", "\nTONE: cheer", "ful",
            "\n<speech>Good to have you back, Asha.</speech>",
        ],
        "Good to have you back, Asha.",
        "cheerful",
    ),
]

#: Every piece of a header name a broken block put into speech.
_SHAPES = ("INTENT", "TENT:", "VERDICT", "ERDICT", "TONE:", "TONE ")


def _teaching() -> Any:
    """A live lesson on a teaching beat: no INTENT or VERDICT line is asked of it."""
    live, _state, _waits = _live()
    live.current = live.engine.opening()
    beat = live.current
    assert beat.kind == "teach" and not beat.listens and not beat.grades
    return live


def _streamed(live: Any, chunks: list[Any], *, labelled: bool = True) -> str:
    async def run() -> str:
        async def source():
            for chunk in chunks:
                yield chunk

        return "".join([
            piece if isinstance(piece, str) else piece.delta.content
            async for piece in live.stream(source(), labelled=labelled)
            if isinstance(piece, str) or piece.delta is not None
        ])

    return asyncio.run(run())


def _no_header(text: str) -> bool:
    upper = text.upper()
    return not any(shape in upper for shape in _SHAPES)


@pytest.mark.parametrize(
    ("chunks", "speech", "tone"),
    [case[1:] for case in OBSERVED],
    ids=[case[0] for case in OBSERVED],
)
def test_the_observed_teaching_turns_speak_none_of_their_headers(chunks, speech, tone):
    live = _teaching()
    out = unasked(_streamed(live, chunks))
    assert out.strip() == speech
    # The journal keeps the generated text, and the lesson's memory and a resumed turn
    # are built from it: no header there either.
    assert _no_header(live.generated_text) and _no_header(out)
    # The TONE line the hold used to miss is read now, kept within what teaching allows.
    assert live.tone == tone


def test_every_chunk_boundary_reads_the_same_block():
    """However the block breaks, one chunk at a time or split anywhere in two."""
    block = (
        "INTENT: teach\n\nVERDICT: none\nTONE: calm\n"
        "<speech>Good to have you back, Asha.</speech> <speech>Read it once more.</speech>"
    )
    expected = "Good to have you back, Asha. Read it once more."
    splits = [[block[:at], block[at:]] for at in range(1, len(block))]
    for chunks in [list(block), *splits]:
        live = _teaching()
        out = unasked(_streamed(live, chunks))
        # The gap between two spans depends on where the chunks break; the words do not.
        assert " ".join(out.split()) == expected, chunks
        assert _no_header(live.generated_text), chunks
        assert live.tone == "calm", chunks


def test_a_header_after_the_ones_the_beat_expects_is_read_too():
    # The beat's TONE line is complete, then another header follows in its own chunk.
    live = _teaching()
    out = _streamed(
        live, ["TONE: cheerful\n", "INTENT: none\n", "VERDICT: none\n", "<speech>Hi.</speech>"]
    )
    assert unasked(out).strip() == "Hi." and live.tone == "cheerful"


def test_a_well_formed_turn_one_token_at_a_time_is_spoken_as_before():
    """The DeepSeek shape: one token per chunk, and only the TONE line the card asks for."""
    tokens = [
        "TONE", ":", " excited", "\n", "<", "speech", ">", "In", " this", " part", ",", " Asha",
        ",", " we", " read", ".", "</", "speech", ">",
    ]
    live = _teaching()
    out = _streamed(live, tokens)
    assert unasked(out).strip() == "In this part, Asha, we read."
    assert live.tone == "excited"
    # A turn with no header at all passes through as it was written.
    live = _teaching()
    assert unasked(
        _streamed(live, ["In", " this", " part", " we read."], labelled=False)
    ) == (
        "In this part we read."
    )


def test_unlabelled_words_stay_whole_across_chunk_boundaries():
    # Live, run3 turn 32: "As ha, you are right to  think ... d ealing" was spoken.
    live = _teaching()
    out = _streamed(live, [
        "INTENT: answer\n", "As", "ha, you are right to", " think", " about d",
        "ealing with them.\n\n<speech>[[s1b1]] Remember the rule.</speech>",
    ])
    assert out.startswith("Asha, you are right to think about dealing with them.")
    assert "[[s1b1]] Remember the rule." in out


def test_a_stream_that_ends_inside_a_header_name_says_nothing_of_it():
    from tutor_agent.expression import ExpressionProtocolError

    live = _teaching()
    with pytest.raises(ExpressionProtocolError):
        # Nothing permitted was spoken: the turn is repaired, never a header said aloud.
        _streamed(live, ["TONE: cheerful\n", "INT"])
    assert _no_header(live.generated_text)
    live = _teaching()
    assert _streamed(live, ["TON"], labelled=False) == ""


# -- the parser, over whole texts -------------------------------------------------------


def test_every_protocol_header_is_read_in_any_order_whether_or_not_it_was_asked_for():
    text = "INTENT: teach\nVERDICT: none\n\nTONE: cheerful\n<speech>Hi.</speech>"
    found, speech = split_headers(text)
    assert found == {INTENT_PREFIX: "teach", VERDICT_PREFIX: "none", TONE_PREFIX: "cheerful"}
    assert speech == "<speech>Hi.</speech>"


@pytest.mark.parametrize(
    ("text", "speech"),
    [
        # Written twice: the first value counts and neither is spoken.
        ("TONE: calm\nTONE: excited\nHello.", "Hello."),
        # Inside the opening span, alone or before the words.
        ("<speech>TONE: cheerful</speech>\n<speech>Hello.</speech>", "Hello."),
        ("<speech>INTENT: none\nTONE: cheerful\nHello.</speech>", "Hello."),
        # Glued to the span that follows it.
        ("TONE: cheerful<speech>Hello.</speech>", "Hello."),
        # Two on one line, the words after them spoken.
        ("INTENT: none TONE: cheerful Hello.", "Hello."),
        # A marker between the header lines stays for the board.
        ("TONE: calm\n[[s1b1]]\nINTENT: none\n<speech>Hello.</speech>", "[[s1b1]] Hello."),
        # The stream ended inside the next header's name.
        ("TONE: calm\nINT", ""),
    ],
)
def test_no_header_before_the_first_spoken_word_is_ever_spoken(text, speech):
    found, rest = split_headers(text)
    assert TONE_PREFIX in found
    assert expression_text(rest, praise_allowed=True).strip() == speech
    assert _no_header(rest)


def test_the_first_value_of_a_header_written_twice_counts():
    assert split_headers("TONE: calm\nTONE: excited\nHello.")[0] == {TONE_PREFIX: "calm"}
    assert split_headers("TONE: cheerful<speech>Hi</speech>")[0] == {TONE_PREFIX: "cheerful"}


def test_words_that_only_begin_like_a_header_are_speech():
    for text in ("In this part we read.", "Tonight we practise.", "Very good question."):
        assert split_headers(text) == ({}, text)
        assert not header_fragment(text)
    # Only the opening block is headers: a header name later in the turn is speech.
    assert split_headers("TONE: calm\nThe right tone: polite.") == (
        {TONE_PREFIX: "calm"}, "The right tone: polite."
    )
    assert header_fragment("TON") and header_fragment("[[s1b1]] INTENT")
    assert not header_fragment("I ") and not header_fragment("TONE: calm")
    assert all(p.endswith(":") for p in HEADER_PREFIXES)


# -- the Claude adapter, replayed -------------------------------------------------------


class _Events:
    """The Messages API stream: an async context manager over raw events."""

    def __init__(self, events: list[Any]) -> None:
        self.events = events

    async def __aenter__(self) -> _Events:
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None

    def __aiter__(self) -> Any:
        async def run():
            for event in self.events:
                yield event

        return run()


def _claude_events(chunks: list[str]) -> list[Any]:
    """A turn as Claude streams it: a thinking block the adapter must not speak, then the
    text block, one ``text_delta`` per observed chunk."""
    ns = SimpleNamespace
    usage = ns(
        input_tokens=900, output_tokens=1, cache_creation_input_tokens=0,
        cache_read_input_tokens=800,
    )
    return [
        ns(type="message_start", message=ns(id="msg_test", usage=usage)),
        ns(type="content_block_start", index=0, content_block=ns(type="thinking", thinking="")),
        ns(
            type="content_block_delta", index=0,
            delta=ns(type="thinking_delta", thinking="TONE: should never be heard"),
        ),
        ns(type="content_block_stop", index=0),
        ns(type="content_block_start", index=1, content_block=ns(type="text", text="")),
        *[
            ns(type="content_block_delta", index=1, delta=ns(type="text_delta", text=chunk))
            for chunk in chunks
        ],
        ns(type="content_block_stop", index=1),
        ns(type="message_delta", delta=ns(stop_reason="end_turn"), usage=ns(output_tokens=60)),
        ns(type="message_stop"),
    ]


@pytest.mark.parametrize(
    ("chunks", "speech"),
    [case[1:3] for case in OBSERVED],
    ids=[case[0] for case in OBSERVED],
)
def test_the_claude_adapter_passes_the_observed_stream_through_and_nothing_is_spoken(
    chunks, speech
):
    from livekit.agents.llm import ChatContext

    from tutor_agent.plugins.anthropic_llm import TutorAnthropicLLM

    requests: list[dict[str, Any]] = []

    async def create(**request: Any) -> _Events:
        requests.append(request)
        return _Events(_claude_events(chunks))

    async def run() -> tuple[list[str], str]:
        model = TutorAnthropicLLM(
            model="claude-test", api_key="k", max_tokens=200, effort="low", thinking="disabled",
        )
        model._client = SimpleNamespace(messages=SimpleNamespace(create=create))
        context = ChatContext.empty()
        context.add_message(role="system", content="The session's instructions.")
        context.add_message(role="assistant", content="Hi Asha, welcome!")
        context.add_message(role="system", content="TEACH card.")
        deltas: list[str] = []

        async def text() -> Any:
            async with model.chat(chat_ctx=context) as stream:
                async for chunk in stream:
                    if chunk.delta is not None and chunk.delta.content:
                        deltas.append(chunk.delta.content)
                    yield chunk

        live = _teaching()
        out = "".join([
            piece.delta.content async for piece in live.stream(text(), labelled=True)
            if piece.delta is not None and piece.delta.content
        ])
        return deltas, out

    deltas, out = asyncio.run(run())
    # Each text delta arrives whole and in order: no prefill, no lost or merged chunk, and
    # nothing of the thinking block.
    assert deltas == chunks
    (request,) = requests
    assert request["messages"][-1]["role"] != "assistant"
    assert "stop_sequences" not in request
    assert unasked(out).strip() == speech and _no_header(out)
