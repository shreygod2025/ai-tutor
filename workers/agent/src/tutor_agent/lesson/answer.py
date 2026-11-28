"""The answer an open question is collecting: every word the learner said to it.

A spoken answer reaches the lesson in pieces. The recogniser closes a segment at a short
pause, and a turn can end while the learner is still answering. In the owner's session of
4 Nov 2026 (30b8ffda, Describe Image) one answer to "In your own words, what is the
difference between reading labels and describing main features?" became three learner
turns: the first two were superseded by the next piece before any verdict and thrown
away, and the third, assessed alone, was read as a remark.

So an open question collects every word said to it, from the moment it is open until a
turn of the tutor's that answered them has been heard, and each assessment of it reads the
whole answer so far, never only its latest piece:

- a tutor turn that answered them, heard to its end, closes it: what they say next is a
  new answer (the feedback on a counted attempt, the reply to their question or remark);
- a turn with no verdict (the opening's place turn, an ACK, a reply, teaching) closes it
  once any of it was heard: what they say over it is a turn of their own, and the turn
  that answers that goes on from where the cut one was, never meeting the whole answer
  again from its start (live, 6 Nov 2026: c63a6205's opening was made five times, each
  meeting every piece said so far);
- feedback on a verdict they spoke over closes nothing: the decision is held and their
  next words are read with the answer (``LessonEngine.answer_open``);
- a turn superseded before any of it was heard closes nothing: their next words join the
  same answer, and the next reply or assessment covers all of it;
- a scripted line said back (presence, "go on", a replay of the tutor's words) answers
  nothing of what they said and leaves it open.

Which question is open is the caller's: the engine keys an answer by the check or the
question on the floor, the greeting's question by ``OPENING``, and words said while the
tutor teaches with no question open by ``MID_MOVE``. Nothing here reads the learner's
words, calls a model or reads a clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: The key of the greeting's question: the lesson's first question, before any item.
OPENING = "opening"
#: The key of words said while the tutor teaches with no question open: what they say
#: before any of the reply to them is heard is one turn with what they say next.
MID_MOVE = "mid-move"


@dataclass
class OpenAnswer:
    """The words said to one open question, in the order they arrived."""

    #: The open question they were said to; "" when nothing is being collected.
    question: str = ""
    parts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        """The whole answer so far."""
        return " ".join(self.parts)

    def so_far(self, question: str) -> str:
        """What has been said to ``question`` and not yet answered; "" for another one."""
        return self.text if question and question == self.question else ""

    def add(self, question: str, words: str) -> str:
        """Their words on ``question``: the whole answer so far, these words last. Words on
        another question start that question's answer."""
        if question != self.question:
            self.question, self.parts = question, []
        said = " ".join(words.split())
        if said:
            self.parts.append(said)
        return self.text

    def keep_first(self, count: int) -> None:
        """Only the first ``count`` pieces are the answer: what came after was a turn of
        their own (a question, an aside) that is answered on its own."""
        del self.parts[max(0, count):]

    def close(self) -> None:
        """A turn that answered them was heard: their next words are a new answer."""
        self.question, self.parts = "", []

    def snapshot(self) -> dict[str, Any] | None:
        if not self.question or not self.parts:
            return None
        return {"question": self.question, "parts": list(self.parts)}

    @classmethod
    def restore(cls, saved: Any) -> OpenAnswer:
        """A checkpoint's open answer; an empty one for anything else."""
        if not isinstance(saved, dict):
            return cls()
        question, parts = saved.get("question"), saved.get("parts")
        if not isinstance(question, str) or not isinstance(parts, list):
            return cls()
        return cls(question, [str(part) for part in parts if str(part).strip()])


__all__ = ["MID_MOVE", "OPENING", "OpenAnswer"]
