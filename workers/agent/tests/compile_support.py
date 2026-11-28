"""Compiling a lesson against a scripted model: the replies each compile stage gives, and
the small lessons the compiler's tests compile.

``ScriptedCompiler`` answers each call from its stage and, for a target's calls, the
target the message names. A reply is a dict, an exception to raise (``ReplyTruncated`` for a
reply cut off at the output limit), or a list taken one per call, its last repeating.
``calls`` keeps ``(stage, system, last message)`` of every call; ``conversations`` the
whole conversation of each.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from typing import Any

from support import (
    ARTICLES_QUESTION,
    RECORDING_MEDIA,
    RECORDING_PAGE,
    SENTENCE,
    articles_source,
    request_source,
    task_source,
)
from tutor_agent.lesson.compiler import compile_lesson
from tutor_agent.lesson.source import from_sources

__all__ = ["ARTICLES_QUESTION", "SENTENCE"]

#: A review that finds nothing wanting.
CLEAN_REVIEW: dict[str, Any] = {
    "chunks": [], "targetCheck": None, "order": [], "unsupportedPoints": [],
    "missingFacts": [], "figures": [],
}


def plan_entry(tid: str, sources: list[Any], **changes: Any) -> dict[str, Any]:
    """One target as the plan stage writes it, its sources as ranges ("P2-P4") or tagged
    blocks ("P6 reference")."""
    return {
        "id": tid, "kind": "know", "capability": f"Explain the idea of {tid}",
        "evidence": "Says the idea in their own words", "focus": "meaning", "needs": [],
        "difficulty": "core", "priority": "core", "displayTitle": f"Idea {tid}",
        "bridge": "This builds on what you already do.", "sources": sources, **changes,
    }


def plan_reply(
    sections: list[tuple[str, str, str, list[str]]], targets: list[dict[str, Any]], **top: Any
) -> dict[str, Any]:
    """The plan stage's answer; a section is ``(from, to, treatment, target ids)``."""
    return {
        "title": "Lesson", "subtitle": "", "goal": "Use the idea in a sentence",
        "gist": "Today we learn one idea and use it.",
        "profile": {"role": "teaching_notes", "kind": "a short grammar lesson",
                    "approach": "The rule, an example of it, then the learner uses it."},
        "sections": [
            {"from": first, "to": last, "treatment": treatment,
             "reason": f"Why {treatment}.", "targetIds": targets_of}
            for first, last, treatment, targets_of in sections
        ],
        "targets": targets, **top,
    }


def welcome(paragraph_id: str, *, approach: str = "experience",
            introduction: str = "Hi {name}! Today we practise one useful idea.",
            question: str = "Have you tried this before?") -> dict[str, Any]:
    return {"id": f"welcome-{approach}", "approach": approach, "introduction": introduction,
            "question": question, "paragraphIds": [paragraph_id]}


def opening_written(paragraph_id: str, **changes: Any) -> dict[str, Any]:
    """The welcome stage's answer: one welcome on one public paragraph, and the closing."""
    return {
        "opening": "", "openingQuestion": "",
        "openingVariants": [welcome(paragraph_id)],
        "closing": "Well done {name}. Your notes are ready to download.", **changes,
    }


def opening_reviewed(paragraph_id: str, **changes: Any) -> dict[str, Any]:
    """The welcome review's answer: ready, one welcome on one public paragraph."""
    return {"ready": True, "reason": "The welcome names the action and asks about experience.",
            "openingVariants": [welcome(paragraph_id)], **changes}


def note(text: str) -> dict[str, Any]:
    return {"kind": "note", "text": text}


def point(text: str, cites: list[str], *board: dict[str, Any]) -> dict[str, Any]:
    return {"text": text, "cites": cites, "board": list(board)}


def intent(text: str, kind: str, criteria: list[tuple[str, list[str]]],
           uses: str = "", case: dict[str, Any] | None = None) -> dict[str, Any]:
    """A check intent as the author writes it: what to verify, its kind, its practice case
    or what else it is built on, and its criteria with the blocks that make each right."""
    return {"intent": text, "kind": kind, "uses": uses, "case": case,
            "criteria": [{"says": says, "cites": cites} for says, cites in criteria]}


def case(kind: str, text: str, cites: list[str], *, media: list[str] = ()) -> dict[str, Any]:
    """A check's practice case as the author writes it."""
    return {"kind": kind, "text": text, "media": list(media), "cites": cites}


def chunk(cid: str, points: list[dict[str, Any]], *, examples: list[dict[str, Any]] = (),
          check: dict[str, Any] | None = None, alt: str = "",
          checked_by: str = "") -> dict[str, Any]:
    return {"id": cid, "points": list(points), "altAngle": alt, "examples": list(examples),
            "check": check, "checkedBy": checked_by}


def example(xid: str, kind: str, text: str, cites: list[str], *, use: str = "",
            media: list[str] = ()) -> dict[str, Any]:
    return {"id": xid, "kind": kind, "text": text, "media": list(media), "cites": cites,
            "use": use}


def author(chunks: list[dict[str, Any]], *, target_check: dict[str, Any] | None = None,
           questions: list[dict[str, Any]] = (), misconceptions: list[dict[str, Any]] = (),
           sequences: list[dict[str, Any]] = (), boards: list[dict[str, Any]] = ()
           ) -> dict[str, Any]:
    """A target's author reply."""
    reply: dict[str, Any] = {
        "chunks": list(chunks), "targetCheck": target_check,
        "documentQuestions": list(questions), "misconceptions": list(misconceptions),
        "sequences": list(sequences),
    }
    if boards:
        reply["taskBoards"] = list(boards)
    return reply


def pictures_checked(message: str) -> dict[str, Any]:
    """The check of the pictures finding nothing the document contradicts, for every
    picture its message lists."""
    listed = re.findall(r"^- (\S+?)(?: \(set on \S+\))?: ", message, re.M)
    return {"pictures": [{"id": m, "blocks": [], "contradicted": [], "about": ""}
                         for m in listed]}


#: The review of the instances about the pictures finding none unfaithful.
PICTURES_FAITHFUL: dict[str, Any] = {"instances": []}


class ScriptedCompiler:
    """A scripted compile, stage by stage. ``plan``, ``opening_write`` and ``opening`` answer
    those stages; ``outline`` and ``parts`` (keyed by the ids a part writes, "t1, t2")
    answer a plan written in parts; ``authors``, ``repairs`` and ``reviews`` are keyed by
    target id, ``repairs`` answering the author after a review. ``pictures`` answers the
    check of the pictures' descriptions (by default it finds nothing contradicted) and
    ``picture_reviews`` the review of the instances about them (by default none
    unfaithful)."""

    def __init__(
        self, src, *, plan: Any, authors: dict[str, Any], reviews: dict[str, Any] | None = None,
        repairs: dict[str, Any] | None = None, opening: Any = None, opening_write: Any = None,
        outline: Any = None, parts: dict[str, Any] | None = None, pictures: Any = None,
        picture_reviews: Any = None,
    ) -> None:
        self.src = src
        public = next(p.id for p in src.paragraphs if p.kind != "heading")
        self.replies: dict[str, Any] = {
            "plan": plan, "outline": outline,
            "openingWrite": opening_write if opening_write is not None else opening_written(
                public),
            "opening": opening if opening is not None else opening_reviewed(public),
            "pictureFacts": pictures,
            "pictureReview": picture_reviews if picture_reviews is not None else (
                PICTURES_FAITHFUL),
        }
        self.parts = parts or {}
        self.authors = authors
        self.reviews = reviews or {}
        self.repairs = repairs or {}
        self.calls: list[tuple[str, str, str]] = []
        self.conversations: list[tuple[str, list[dict[str, str]]]] = []
        self._taken: dict[str, int] = {}

    def _next(self, key: str, reply: Any) -> Any:
        if isinstance(reply, list):
            at = self._taken.get(key, 0)
            self._taken[key] = at + 1
            reply = reply[min(at, len(reply) - 1)]
        return reply

    def _reply(self, system: str, messages: list[dict[str, str]], stage: str) -> Any:
        first = messages[0]["content"]
        if stage == "plan":
            if "THE OUTLINE FIRST" in system:
                return self._next("outline", self.replies["outline"])
            if "SOME TARGETS IN FULL" in system:
                ids = re.search(r"^WRITE: (.+)$", first, re.M).group(1)
                return self._next(f"part {ids}", self.parts[ids])
            return self._next("plan", self.replies["plan"])
        if stage in ("openingWrite", "opening", "pictureReview"):
            return self._next(stage, self.replies[stage])
        if stage == "pictureFacts":
            if self.replies[stage] is None:
                return pictures_checked(first)
            return self._next(stage, self.replies[stage])
        if stage == "author":
            tid = re.search(r"WRITE TARGET (t\d+)", first).group(1)
            if "independent reviewer" in messages[-1]["content"]:
                return self._next(f"repair {tid}", self.repairs.get(tid, {}))
            return self._next(f"author {tid}", self.authors[tid])
        tid = re.search(r"^TARGET (t\d+):", first, re.M).group(1)
        return self._next(f"review {tid}", self.reviews.get(tid, CLEAN_REVIEW))

    async def __call__(self, system, messages, *, stage, report):
        self.calls.append((stage, system, messages[-1]["content"]))
        self.conversations.append((stage, messages))
        reply = self._reply(system, messages, stage)
        if isinstance(reply, BaseException):
            raise reply
        messages.append({"role": "assistant", "content": json.dumps(reply)})
        return copy.deepcopy(reply)

    def stages(self) -> list[str]:
        return [stage for stage, _system, _message in self.calls]

    def messages(self, stage: str) -> list[str]:
        return [message for called, _system, message in self.calls if called == stage]


def compiled(model: ScriptedCompiler):
    return asyncio.run(compile_lesson(model.src, model=model))


# -- the articles page: a rule, its example and the document's own question ---------------
#
# P1 heading, P2 the rule, P3 its example, P4 heading, P5 the question, P6 its answer.

#: The articles check: worked on the learner's own words.
ARTICLES_CHECK = intent(
    "They choose the article for two words of their own by the first sound of each.",
    "choose",
    [("Chooses a before a word that starts with a consonant sound and an before one that "
      "starts with a vowel sound", ["P2"]),
     ("Says the first sound, not the first letter, decides", ["P2"])],
    uses="learner",
)
ARTICLES_PLAN = plan_reply(
    [("P1", "P1", "skip", []), ("P2", "P3", "in_depth", ["t1"]),
     ("P4", "P6", "through_practice", ["t1"])],
    [plan_entry("t1", ["P2", "P3 example", "P5-P6"],
                capability="Choose a or an from the sound that follows",
                evidence="Names the article for a word and says which sound decides it")],
    title="Articles", goal="Choose a or an by sound",
)
#: Its author's reply: one chunk with the document's example and a check worked on the
#: learner's own words, as the document's only sentence is the example the tutor explains
#: (nothing is made for the lesson); the document's question decides the target.
ARTICLES_AUTHOR = author(
    [chunk("c1", [point("Use a before a consonant sound and an before a vowel sound.",
                        ["P2"], {"kind": "key_points", "title": "",
                                 "lines": ["a + consonant sound", "an + vowel sound"]}),
                  point("It is the sound that counts, not the letter: an hour, a university.",
                        ["P2"])],
           alt="Say the word aloud: its first sound picks the article.",
           examples=[example("x1", "case", "She waited an hour for a university bus.",
                             ["P3"], use="Hour starts with a vowel sound.")],
           check=ARTICLES_CHECK)],
    questions=[{"blockId": "P5", "stage": "mastery",
                "key": {"expected": "an", "accept": [], "criteria": ["Chooses an"],
                        "cites": ["P6"]}}],
    misconceptions=[{"wrongIdea": "The letter decides", "cites": ["P2"]}],
)


def articles_compiler(**changes: Any) -> ScriptedCompiler:
    """The articles lesson compiled from ``ARTICLES_PLAN`` and ``ARTICLES_AUTHOR``."""
    return ScriptedCompiler(articles_source(), **{
        "plan": copy.deepcopy(ARTICLES_PLAN), "authors": {"t1": copy.deepcopy(ARTICLES_AUTHOR)},
        **changes})


# -- a Repeat Sentence page whose practice task plays a recording -------------------------

#: P1-P2 teach, P3-P7 the practice task T1, one target.
TASK_PLAN = plan_reply(
    [("P1", "P2", "in_depth", ["t1"]), ("P3", "P7", "through_practice", ["t1"])],
    [plan_entry("t1", ["P2", "P3-P7"], kind="perform",
                capability="Repeat a sentence in its meaning groups")],
    title="Repeat Sentence", goal="Repeat a sentence exactly",
)
TASK_AUTHOR = author(
    [chunk("c1", [point("Hold short phrases in order, not single words.", ["P2"],
                        note("Phrases, not single words"))],
           check=intent("They choose which way of holding a sentence keeps its words in order.",
                        "choose", [("Chooses holding phrases over a list of words", ["P2"])]))],
    boards=[{"task": "T1", "board": "Repeat sentence: 15 s"}],
)


def task_compiler(**changes: Any) -> ScriptedCompiler:
    return ScriptedCompiler(task_source(), **{
        "plan": copy.deepcopy(TASK_PLAN), "authors": {"t1": copy.deepcopy(TASK_AUTHOR)},
        **changes})


# -- a Polite Requests page: one rule, a form focus ----------------------------------------

REQUEST_PLAN = plan_reply(
    [("P1", "P2", "in_depth", ["t1"])],
    [plan_entry("t1", ["P2"], focus="form",
                capability="Turn a command into a polite request using could")],
    title="Polite Requests", goal="Make a polite request",
)
REQUEST_AUTHOR = author(
    [chunk("c1", [point("Put could at the front to turn a command into a polite request.",
                        ["P2"], note("Could you...?"))],
           check=intent("They turn a command of their own into a request with could.",
                        "produce",
                        [("Begins the request with could and keeps the command's action",
                          ["P2"])], uses="learner"))],
    target_check=intent("They make a polite request with could for something they need.",
                        "produce", [("Uses could to ask for the action", ["P2"])],
                        uses="learner"),
)


def request_compiler(**changes: Any) -> ScriptedCompiler:
    return ScriptedCompiler(request_source(), **{
        "plan": copy.deepcopy(REQUEST_PLAN), "authors": {"t1": copy.deepcopy(REQUEST_AUTHOR)},
        **changes})


# -- the recording page: a worked sentence that plays a recording, a scoring picture -------
#
# P1 heading, P2 the task, P3 heading, P4 the sentence (recording A1), P5 its chunking
# (picture I1). No task and no question plays A1.


def recording_source(media: list[dict[str, Any]] | None = RECORDING_MEDIA):
    page: dict[str, Any] = {"id": "page-1", "text": RECORDING_PAGE}
    if media is not None:
        page["media"] = media
    return from_sources([page], title="Repeat Sentence", locale="en")


RECORDING_PLAN = plan_reply(
    [("P1", "P1", "skip", []), ("P2", "P5", "in_depth", ["t1"])],
    [plan_entry("t1", ["P2-P5"], kind="perform", focus="performance",
                capability="Repeat a sentence heard once, in its meaning groups")],
    title="Repeat Sentence", goal="Repeat a sentence in meaning groups.",
)
RECORDING_AUTHOR = author(
    [chunk("c1", [point("You hear one sentence once and repeat it into the microphone.",
                        ["P2"], note("Hear once, repeat once"))],
           alt="One sentence, heard one time, said back straight away."),
     chunk("c2", [point("Hold the sentence in meaning groups and start promptly.", ["P2"]),
                  point("The worked example breaks its sentence into two groups.", ["P5"])],
           check=intent("They split a sentence of their own into its meaning groups, as "
                        "the worked example does.", "apply",
                        [("Breaks the sentence between groups of words that belong together",
                          ["P2", "P5"])],
                        uses="learner"))],
    target_check=intent("They say a sentence of their own in its meaning groups.",
                        "perform", [("Says the sentence's words in their order", ["P2"])],
                        uses="learner"),
)


def recording_compiler(src=None, **changes: Any) -> ScriptedCompiler:
    return ScriptedCompiler(src or recording_source(), **{
        "plan": copy.deepcopy(RECORDING_PLAN),
        "authors": {"t1": copy.deepcopy(RECORDING_AUTHOR)}, **changes})
