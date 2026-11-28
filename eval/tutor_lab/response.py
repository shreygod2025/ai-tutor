"""The lab adapter for the worker's assess → select action → express pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from eval.tutor_lab.common import Generation


def position(engine: Any) -> tuple[int, str, str, str]:
    """Where the lesson stands: the target, the floor's stage, the open check and its
    question. A help move or a clarification leaves all four as they were."""
    return (engine.index, engine.stage, engine.pending_check, engine.pending_question)


@dataclass
class GeneratedTurn:
    beat: Any
    generation: Generation
    calls: tuple[Generation, ...]
    context_messages: int
    origin: tuple[int, str, str, str]
    #: No permitted attempt produced speech: production settles the turn as unheard
    #: and asks the learner to say it again.
    expression_failed: bool = False
    #: The learner's words were presence, not an answer (a greeting, a check that the tutor
    #: is there, a fragment) while the question was open: the intent the room answers with
    #: its scripted line (``presence_line``), and no speaking generation ran. "" otherwise.
    #: A remark is not presence: the speaking model replies to it.
    presence: str = ""
    #: The live fidelity guard over the speech (``turns.guard_speech``): the sentences it
    #: cut before anyone heard them and what it found in sentences it let through, each
    #: ``{"sentence", "kind", "detail", "check"}``, and whether the turn's hand-over
    #: question was cut, so the turn handed nothing over and the ask repair follows it.
    fidelity_cuts: list[dict[str, Any]] = field(default_factory=list)
    fidelity_flags: list[dict[str, Any]] = field(default_factory=list)
    handover_cut: bool = False


def presence_line(engine: Any, intent: str) -> str:
    """The short scripted line the room says back to presence while a question is open
    (``LiveLesson.acknowledge_presence``): "go on" to a fragment, else that the tutor is
    there, and that the question is on the board when it is. The question stays open and
    is not asked again."""
    from tutor_agent.tutor_language import support_message

    question = engine.pending_question
    if intent == "more":
        kind = "presence_more"
    elif question and engine.question_line(question):
        kind = "presence_board"
    else:
        kind = "presence"
    return support_message(kind, engine.locale)


async def generate_turn(
    engine: Any, beat: Any, messages: list[tuple[str, str]], model: Any
) -> GeneratedTurn:
    """Call production academic policy before generating the tutor's audible response.

    ``messages`` ends with the turn card. The assessor receives recent conversation and
    its rubric request, without standing voice instructions. The renderer retains the
    production memory and voice context. Private assessment text never enters history.

    The speech goes through the live stream's fidelity guard (``turns.guard_speech``,
    the one loop ``LiveLesson.stream`` runs): a sentence it cuts is never heard, and a turn
    it cuts whole has no permitted speech, which the repair card answers as it does live.
    """
    from tutor_agent.expression import (
        ExpressionGate,
        ExpressionProtocolError,
        expression_praise_allowed,
    )
    from tutor_agent.lesson.prompts import PRESENCE_INTENTS, parse_intent, parse_verdict
    from tutor_agent.lesson.response import (
        WAIT,
        accept_assessment,
        assessment_request,
        repair_card,
        response_headers,
        strip_response_headers,
    )
    from tutor_agent.lesson.tone import split_headers
    from tutor_agent.lesson.turns import guard_speech, turn_guard
    from tutor_agent.limits import LESSON

    calls = []
    origin = position(engine)
    request = assessment_request(engine, beat)
    if request is not None:
        private_context = [item for item in messages[:-1] if item[0] in ("user", "assistant")]
        assessed = await model([*private_context, ("system", request)])
        calls.append(assessed)
        beat = accept_assessment(engine, beat, assessed.text)
    raw = ""
    rendered = None
    praise_allowed = None
    failed = False
    presence = ""
    guard = None
    # Every attempt's cuts: a sentence cut from an attempt the repair replaced was never
    # heard either.
    cut: list[dict[str, Any]] = []
    render_messages = [*messages[:-1], ("system", beat.card)]
    repairs = int(LESSON["expressionProtocolRepairs"])
    if beat.script:
        # "Say that again", read by the private assessor: code says the tutor's last words
        # once more, as the session does, and no speaking generation runs.
        raw = beat.script
    elif beat.kind == WAIT:
        # Presence, read by the private assessor: no speaking generation; the room says
        # its scripted line back and the question stays open.
        presence = beat.assessment.intent if beat.assessment is not None else "presence"
    else:
        for repair in range(1 + repairs):
            rendered = await model(render_messages)
            calls.append(rendered)
            labelled = rendered.text
            if beat.assessment is not None:
                labelled = response_headers(beat) + strip_response_headers(labelled)
            headers, body = split_headers(labelled)
            intent = (
                beat.assessment.intent if beat.assessment is not None
                else parse_intent(labelled)[0]
            )
            if beat.listens:
                engine.note_intent(intent)
            prefix = "".join(f"{name} {value}\n" for name, value in headers.items())
            if (
                beat.assessment is None and beat.listens and intent in PRESENCE_INTENTS
                and engine.pending_question and engine.stage == "ask"
            ):
                # Presence, read by the speaking model: nothing of this generation is
                # spoken; the room says its scripted line back.
                raw, presence = prefix, str(intent)
                break
            if beat.assessment is None and beat.listens and intent == "again":
                raw = prefix  # the header lines alone: code says the last words again
                break
            if praise_allowed is None:
                verdict = engine.decide(parse_verdict(labelled)[0], beat) if beat.grades else None
                praise_allowed = expression_praise_allowed(beat, verdict)
            try:
                # The production rule: strict while a repair is left, lenient on the last
                # permitted attempt, which drops what may not be spoken.
                gate = ExpressionGate(praise_allowed=praise_allowed, lenient=repair >= repairs)
                decoded = gate.feed(body) + gate.flush()
                if not gate.has_content:
                    raise ExpressionProtocolError("expression contained no permitted speech")
                # The guard of the live stream, sentence by sentence, as it releases them.
                guard, _error = turn_guard(
                    engine, beat, reasks=engine.stops_at_question(beat, None),
                )
                decoded = guard_speech(guard, decoded)
                cut += [guarded(r) for r in guard.cuts]
                if guard.cuts and not decoded.strip():
                    raise ExpressionProtocolError("expression contained no permitted speech")
            except ExpressionProtocolError:
                if repair >= repairs:
                    raw, failed = prefix, True
                    break
                # As the live session does: the card is replaced by its repair card.
                render_messages = [*messages[:-1], ("system", repair_card(beat.card))]
                continue
            raw = prefix + decoded
            break
    before_audible = sum(call.seconds for call in calls[:-1]) if rendered is not None else 0
    audible = rendered is not None and bool(split_headers(raw)[1].strip())
    generation = Generation(
        text=raw,
        ttft=before_audible + rendered.ttft
        if audible and rendered is not None and rendered.ttft is not None else None,
        first_sentence=before_audible + rendered.first_sentence
        if audible and rendered is not None and rendered.first_sentence is not None else None,
        seconds=sum(call.seconds for call in calls),
        prompt_tokens=sum(call.prompt_tokens for call in calls),
        cached_tokens=sum(call.cached_tokens for call in calls),
        completion_tokens=sum(call.completion_tokens for call in calls),
        cache_written_tokens=sum(call.cache_written_tokens for call in calls),
    )
    return GeneratedTurn(
        beat, generation, tuple(calls), len(messages), origin, expression_failed=failed,
        presence=presence,
        fidelity_cuts=cut,
        fidelity_flags=[guarded(r) for r in guard.flags] if guard is not None else [],
        handover_cut=bool(guard is not None and not failed and guard.handover_cut),
    )


def guarded(ruling: Any) -> dict[str, Any]:
    """One finding of the live guard as the lab records it on the turn."""
    found = ruling.finding
    return {"sentence": " ".join(ruling.sentence.split()), "kind": found.kind,
            "detail": found.detail, "check": ruling.check}


def decision_drift(generated: GeneratedTurn, engine: Any, finished: Any) -> list[str]:
    """Check that the committed engine state expresses the accepted teaching action: the
    verdict the turn reports is the accepted one, and a rephrase (the question put again
    in fresh words) or a clarification leaves the lesson where it stood (``position``). A
    presence wait (a clarification) speaks no feedback: only its place is checked."""
    from tutor_agent.lesson.prompts import STEERING_INTENTS
    from tutor_agent.lesson.response import WAIT

    beat = generated.beat
    if beat.decision is None or beat.kind == "task_model":
        # A task's model answer, after its feedback, grades nothing: it carries the
        # feedback's decision for its delivery receipt only.
        return []
    if beat.assessment is not None and beat.assessment.intent in STEERING_INTENTS:
        return []  # the authorized navigation action supersedes an academic judgment
    expected = (
        ("uncertain", "question") if beat.decision.verdict == "uncertain"
        else (beat.decision.verdict,)
    )
    failed = []
    if beat.kind != WAIT and (finished.result is None or finished.result.verdict not in expected):
        failed.append("verdictDrift")
    if beat.decision.action in ("rephrase", "clarify") and position(engine) != (
        generated.origin
    ):
        failed.append("actionDrift")
    return failed
