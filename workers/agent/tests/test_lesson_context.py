"""One assembly point: what a compiled lesson's generation is actually sent."""

from __future__ import annotations

from livekit.agents.llm import ChatContext

from tutor_agent.lesson.memory import SessionMemory
from tutor_agent.livekit_session import LESSON_MEMORY_ITEM, _lesson_context


def _conversation(memory: SessionMemory, exchanges: int) -> ChatContext:
    context = ChatContext.empty()
    context.add_message(role="system", content="INSTRUCTIONS")
    context.add_message(role="assistant", content="Hello. Question 0?")
    for number in range(exchanges):
        context.add_message(role="user", content=f"answer {number}")
        context.add_message(role="assistant", content=f"Good. Question {number + 1}?")
        memory.exchange(
            during="Meaning groups",
            asked=f"Question {number}?",
            said=f"answer {number}",
            verdict="correct",
            reply=f"Good. Question {number + 1}?",
        )
    context.add_message(role="system", content="CARD")
    return context


def _texts(context: ChatContext) -> list[str]:
    return [item.text_content or "" for item in context.items]


def test_a_short_lesson_is_sent_unchanged_and_the_session_history_is_never_touched() -> None:
    memory = SessionMemory()
    held = _conversation(memory, 2)
    before = _texts(held)
    sent = _lesson_context(held, memory, 24)
    assert _texts(sent) == before
    assert _texts(held) == before and sent is not held


def test_a_long_lesson_is_windowed_and_its_memory_sits_after_the_instructions() -> None:
    memory = SessionMemory()
    memory.share("a1", kind="document", asked="this page", about="The page text.", during="Intro")
    held = _conversation(memory, 12)
    sent = _lesson_context(held, memory, 8)
    texts = _texts(sent)
    assert texts[0] == "INSTRUCTIONS" and texts[-1] == "CARD"
    assert sent.items[1].id == LESSON_MEMORY_ITEM and sent.items[1].role == "system"
    assert "The page text." in texts[1] and '"answer 0"' in texts[1]
    assert len(texts) == 1 + 1 + 8 + 1
    assert '"answer 11"' not in texts[1] and "answer 11" in texts
    assert len(held.items) == 1 + 1 + 24 + 1
