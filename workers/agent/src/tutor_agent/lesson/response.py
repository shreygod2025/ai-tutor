"""Assessment precedes speech: accept evidence, select one action, then express it.

Provider orchestration stays in the live adapter. The tutor lab uses these same
functions, so it cannot bypass the academic policy when measuring feedback.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from tutor_agent.lesson.brain_log import brain_debug, card_text
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.navigate import is_practice, task_ref
from tutor_agent.lesson.pedagogy import (
    Credit,
    TeachingDecision,
    assess_result,
    assessment_card,
    choose_action,
)
from tutor_agent.lesson.pedagogy.assessment import read_credits, with_met_before
from tutor_agent.lesson.prompts import (
    INTENTS,
    PRESENCE_INTENTS,
    STEERING_INTENTS,
    agree_card,
    evidence_card,
    feeling_card,
    intent_definitions,
    task_feedback_card,
    title_of,
)
from tutor_agent.lesson.tone import INTENT_PREFIX, VERDICT_PREFIX, drop_header
from tutor_agent.limits import LESSON

#: How far an answer got, for "a whole answer is never judged lower than its first part".
VERDICT_RANK = {"correct": 3, "partial": 2, "incorrect": 1}

#: The beat ``accept_assessment`` returns when the learner's words are presence, not an
#: answer: no card and no generation; the live session says a short scripted line back
#: (``LiveLesson.acknowledge_presence``) and the question stays open.
WAIT = "wait"

#: Added to the selected action's card when its expression broke the speech/praise
#: protocol. The live session and the tutor lab both send it, so the lab measures the
#: repair a learner gets.
EXPRESSION_REPAIR = (
    "EXPRESSION REPAIR: Your previous output did not use the required speech/praise "
    "channels or had no permitted speech. Express the SAME selected action with labelled "
    "spans. Do not grade again, change the action, or add correctness praise when forbidden."
)


def repair_card(card: str) -> str:
    """The selected action's card, asking for the same action again in labelled spans."""
    return f"{card}\n{EXPRESSION_REPAIR}"


def is_task_grade(beat: Beat) -> bool:
    """Whether this beat grades a task attempt (ADR-048): the task's grade phase."""
    return beat.task is not None and beat.task_phase == "grade"


def task_revealed(
    task: Any, item: int = 0, *, answered_items: Iterable[int] | None = None,
) -> bool:
    """Whether the task's key, transcript or model may be shown at its grade phase:
    after the attempt, after this item, after every item's answer, or never."""
    if task.reveal == "never":
        return False
    if task.reveal == "after_answers" and task.items:
        if answered_items is not None:
            return set(range(len(task.items))) <= set(answered_items)
        return item >= len(task.items) - 1
    return True


def task_hidden_secrets(
    task: Any, *, phase: str, answered_items: Iterable[int] = (), clarifying: bool = False,
    shown: bool = True,
) -> list[str]:
    """Answer material the current task still withholds, for speech and board guards.
    Public instructions/passages/options are not secrets. An item's feedback permits
    only that item's submitted answer; shared material waits for every item. While the
    attempt is still open (``clarifying``: a clarification, a hint, another try asked
    for) nothing is permitted. ``shown`` False: the attempt closed, but the answer goes up
    whole only in the beat after this one (``Beat.answer_follows``), so nothing of it may
    be said or written before it is drawn."""
    count = max(1, len(task.items))
    answered = set(answered_items) & set(range(count))
    allowed = answered if (
        phase in ("grade", "review") and not clarifying and shown and task.reveal != "never"
    ) else set()
    complete = set(range(count)) <= allowed
    if task.reveal == "after_answers" and not complete:
        allowed = set()
    hidden = []
    if not complete:
        hidden.extend((task.stimulus.hidden_text, task.key, task.model_response, task.why_it_works))
    for number, entry in enumerate(task.items):
        if number not in allowed:
            hidden.extend((entry.key, *entry.accepted))
    public = {
        " ".join(text.split()).casefold()
        for text in (task.instruction, task.stimulus.text, *task.stimulus.options,
                     *task.stimulus.word_box)
        if text.strip()
    }
    return list(dict.fromkeys(
        " ".join(text.split()) for text in hidden
        if text.strip() and " ".join(text.split()).casefold() not in public
    ))


def destinations(engine: LessonEngine) -> tuple[str, ...]:
    """Every id a request to move may name: each target's, and each of the document's tasks
    by ``task_ref``. The assessor's navigation target is checked against these."""
    return tuple(
        ref
        for target in engine.targets
        for ref in (target.id, *(task_ref(target, task) for task in target.tasks))
    )


def _sections(engine: LessonEngine) -> list[dict[str, Any]]:
    """The bounded map of the lesson the private assessor reads: each target's id and
    title, whether it is the practice or has the document's example, and its tasks by id."""
    words = int(LESSON["memory"]["maxLineWords"])
    return [{
        "id": target.id,
        "title": " ".join(title_of(target).split()[:words]),
        "hasPracticeTasks": is_practice(target),
        "hasApprovedExample": bool(target.examples()),
        **({"tasks": [{
            "id": task_ref(target, task),
            "role": "worked example" if task.role == "worked" else "practice",
            "heading": " ".join((task.heading or title_of(target)).split()[:words]),
        } for task in target.tasks]} if target.tasks else {}),
    } for target in engine.targets[:int(LESSON["compile"]["maxTargets"])]]


def task_assessment_context(engine: LessonEngine, beat: Beat) -> dict[str, Any]:
    """A task attempt is assessed the way a lesson question is (one grading path, user
    decision 18 Oct 2026): the instruction asked, the learner's words, the focus and
    checklist as the criteria, the attempt count from the ledger, and whether the key may
    be shown once this attempt closes. The private card may see the key: it is never
    spoken."""
    task = beat.task
    target = engine.target
    if task is None or target is None:
        raise ValueError("there is no task on the floor")
    item = beat.task_item
    entry = task.items[item] if 0 <= item < len(task.items) else None
    question_id = engine.task_question_id(task, item)
    previous = engine.learning_evidence.questions.get(question_id)
    attempt = (previous.attempts if previous is not None else 0) + 1
    assisted = engine.learning_evidence.has_assistance(question_id)
    criteria = tuple(dict.fromkeys(
        line.strip() for line in (*task.focus, *task.checklist) if line.strip()
    ))
    key = (entry.key if entry is not None and entry.key else task.key).strip()
    accept = tuple(entry.accepted) if entry is not None else ()
    return {
        "task": task,
        "item": item,
        "question": engine.pending_question or task.instruction,
        "answer": engine.pending_answer,
        "objective": target.capability,
        "criteria": criteria,
        "expected": key,
        "accept": accept,
        "focus": "form" if task.response_mode == "typed_text" else "performance",
        "graded": True,
        "attempt": attempt,
        "final": False,
        "assisted": assisted,
        "key_present": True,
        "question_id": question_id,
        "target_id": target.id,
        "revealed": engine.task_reveal_ready(task, item),
        "shared_revealed": set(range(len(task.items))) <= engine.task_answered_items(task, item),
    }


def _task_assessment_card(engine: LessonEngine, context: dict[str, Any]) -> str:
    """The private assessor's card for a task attempt: the lesson's assessment card with
    what was asked, what the document says counts (the key, the accepted forms, the
    model response, the focus, the checklist, the document's own scoring where it prints
    one), the stimulus the tutor holds (the passage, the words of the recording, what the
    image shows) and the learner's words. The model returns the lesson's JSON plus one
    line of what was good and one of what to fix next. Nothing here is spoken."""
    task, item = context["task"], context["item"]
    entry = task.items[item] if 0 <= item < len(task.items) else None
    media = engine.blueprint.media_by_id()
    shown = [media[m].about for m in task.stimulus.media if m in media and media[m].about]
    if entry is not None:
        shown += [media[m].about for m in entry.media if m in media and media[m].about]
    clock = task.clock()
    limits = {
        name: value for name, value in (
            ("minWords", clock.min_words), ("maxWords", clock.max_words),
            ("sentenceLimit", clock.sentence_limit),
        ) if value
    }
    card = assessment_card(
        context["question"], context["answer"], context["objective"],
        context["expected"], context["accept"], context["criteria"],
        context["focus"], allowed_intents=INTENTS, graded=True,
        intent_definitions=intent_definitions(),
        sections=_sections(engine),
        current_section=engine.target.id if engine.target is not None else "",
        previous_tutor_speech=" ".join(
            " ".join(engine._last_said).split()[-int(LESSON["memory"]["maxLineWords"]):]
        ),
    )
    data = {
        "instruction": task.instruction,
        "item": item,
        "itemPrompt": entry.prompt if entry is not None else "",
        "options": list(entry.options) if entry is not None and entry.options else list(
            task.stimulus.options
        ),
        "wordBox": list(task.stimulus.word_box),
        "shownText": task.stimulus.text,
        "heardText": task.stimulus.hidden_text,
        "imageShows": shown,
        "key": context["expected"],
        "accepted": list(context["accept"]),
        "modelResponse": task.model_response,
        "whyItWorks": task.why_it_works,
        "focus": list(task.focus),
        "checklist": list(task.checklist),
        "scoring": task.scoring,
        "limits": limits,
        "spoken": task.spoken,
    }
    return "\n".join((
        card,
        "This is a TASK attempt from the document (ADR-048), judged like any question: "
        "the learner's words against what the document says counts, in TASK below. The key, "
        "the accepted forms and the model response are what the document prints; focus and "
        "checklist are its rubric; scoring is its own scale when it has one; limits are its "
        "own word and sentence limits. Judge content, words and structure from the "
        "transcript: whether the key or an accepted form is there, whether the model "
        "response's points are, whether the option is named by its letter or its words, "
        "whether the order or the gap word is right, whether a written text keeps to the "
        "document's limits. Only transcript wording and content are observed here. "
        "Never claim to hear pronunciation, fluency, stress or pace, even as a compliment "
        "about their sentences. No measured speaking duration or audio is supplied: the "
        "instruction's response time is an allowance, never evidence of how long they "
        "actually spoke. Do not infer elapsed duration, stopping early or filling the "
        "allowed time from transcript length. A rubric line about those unobserved "
        "features is neither met nor missing and does not lower the verdict. Nothing "
        "about them belongs in good or fix. When a letter they said collides in speech "
        "(B and D, C and E) and no words confirm it, use uncertain so the tutor asks once. "
        "When the document grades spelling and the word was spoken, not spelled, the "
        "verdict stands on the word; the tutor may ask them to spell it. A spoken attempt "
        "with no words is incorrect/non_answer.",
        "Besides the fields above, return good and fix: good is ONE line of what was good "
        "about their attempt, naming their own words; fix is ONE line of the one thing to "
        "fix next. Both must be grounded in wording, content or structure visible in this "
        "transcript and the approved rubric. If no observable strength supports good, "
        "return an empty string instead of inventing praise. A suggestion for next time "
        "must address an observed gap, never an assumed problem with their delivery or "
        "the time they used. The fix is about what the task practises. When it practises "
        "a language skill, a domain term from the model response they did not use (a "
        "process name, a technical noun from the chart or the passage) is never the fix "
        "when it is incidental to that language skill, and if the document explicitly "
        "teaches that word as the task's vocabulary target, assess it against the approved "
        "focus and checklist. When it practises a subject, the document's own terms, steps "
        "and reasons are the content: a missing one is a fair fix. Both may be spoken "
        "before the "
        "key is shown, so neither may state, spell or hint at the key, a missing word, a "
        "letter or an order they did not say themselves: name the place, not the answer.",
        "TASK: " + json.dumps(data, ensure_ascii=False),
    ))


def assessment_request(engine: LessonEngine, beat: Beat) -> str | None:
    """Return a private rubric assessment card; ordinary teaching uses one call. The
    opening answer is read privately too (``beat.kind == "place"``, REDESIGN 3.5): what
    they claim and what their words show, before the turn that meets it."""
    if not beat.grades or (beat.assessment is not None and beat.attempt_recorded):
        return None
    if beat.kind == "place":
        return engine.place_reading()
    if is_task_grade(beat):
        context = task_assessment_context(engine, beat)
        engine._brain(
            "assess_request",
            beat=beat.kind,
            question_id=context["question_id"],
            focus=context["focus"],
            criteria=len(context["criteria"]),
            graded=True,
            key_present=bool(context["expected"] or context["accept"]),
            attempt=context["attempt"],
            answer=context["answer"],
            task=context["task"].id,
            task_kind=context["task"].kind,
            revealed=context["revealed"],
        )
        return _task_assessment_card(engine, context)
    context = engine.assessment_context(beat)
    engine._brain(
        "assess_request",
        beat=beat.kind,
        question_id=context["question_id"],
        focus=context["focus"],
        criteria=len(context["criteria"]),
        graded=context["graded"],
        key_present=context["key_present"],
        attempt=context["attempt"],
        answer=context["answer"],
        live=context.get("live") or None,
        open_criteria=len(context.get("open_criteria", ())) or None,
    )
    return assessment_card(
        context["question"], context["answer"], context["objective"],
        context["expected"], context["accept"], context["criteria"],
        context["focus"], context["misconception"],
        misconceptions=context.get("misconceptions", ()),
        allowed_intents=INTENTS, graded=context["graded"],
        intent_definitions=intent_definitions(),
        sections=_sections(engine),
        current_section=engine.target.id if engine.target is not None else "",
        previous_tutor_speech=" ".join(
            " ".join(engine._last_said).split()[-int(LESSON["memory"]["maxLineWords"]):]
        ),
        criteria_items=context.get("criteria_items", ()),
        material=str(context.get("material", "")),
        open_criteria=context.get("open_criteria", ()),
        live=bool(context.get("live")),
        instance=str(context.get("instance", "")),
        met_before=context.get("met_before", ()),
    )


def task_feedback(
    engine: LessonEngine, beat: Beat, assessment: Any, decision: TeachingDecision,
    context: dict[str, Any],
) -> Beat:
    """The feedback beat for a task attempt once its assessment is accepted: the card
    expresses the one selected action, and the board lists the document's answer (the
    key, the words they heard) only when this attempt closes the task's reveal moment;
    the tutor writes each as it says it. When the reveal has the document's model
    response, this turn carries none of it (``answer_follows``): it ends on one sentence
    that a model answer comes, and the next beat (``engine._task_model_beat``) puts the
    whole answer up before the tutor walks through it. Before then the board is empty and
    the key stays withheld."""
    task, item = context["task"], context["item"]
    closing = decision.action in ("advance", "correct")
    keys: tuple[str, ...] = ()
    hidden = model = ""
    board: tuple[Any, ...] = ()
    if closing and context["revealed"]:
        every = item + 1 >= len(task.items) or task.reveal == "after_answers"
        keys, hidden, model, _why, board = engine._task_reveal_items(
            task, item, every=every, closing_item=item,
        )
        engine._brain(
            "task_reveal",
            task=task.id,
            kind=task.kind,
            item=item,
            phase="grade",
            moment=task.reveal,
            keys=len(keys),
            hidden=bool(hidden),
            model=bool(model),
            board=[entry.id for entry in board],
            shown="task_model" if model else "as said",
        )
    follows = bool(model)
    if follows:
        # The model answer is shown whole before it is talked about: in the next beat.
        keys, hidden, board = (), "", ()
    target = engine.target
    assert target is not None
    card = task_feedback_card(
        target, task, item=item, action=decision.action, verdict=decision.verdict,
        intent=assessment.intent, asked=context["question"], answer=context["answer"],
        good=assessment.good, fix=assessment.fix, met=assessment.met_criteria,
        missing=assessment.missing_criteria,
        attempt=context["attempt"], keys=keys, hidden=hidden,
        board=board, feedback_hint=task.feedback_hint,
        choice=engine.task_offers_choice(task, item) and not follows,
        model_next=follows,
        # The spoken attempt's measured timing, for the feedback turn only: the verdict
        # above was judged on the words alone.
        measured=beat.delivery.facts() if beat.delivery is not None else None,
    )
    card += "\nLENGTH: Express only the selected action above, briefly. Follow only its " \
        "specified question, if any. No extra explanation, second task or summary."
    words = int(LESSON["teach"]["feedbackWordsMax"]) + int(LESSON["teach"]["teachWordsMax"])
    return replace(
        beat, card=card, board=board, auto_reveal=(), assessment=assessment,
        decision=decision, question_id=context["question_id"],
        question=context["question"],
        assisted=context["assisted"], graded_question=True,
        allows_praise=decision.praise_allowed, max_words=words, answer_follows=follows,
    )


def accept_task_assessment(engine: LessonEngine, beat: Beat, raw: str) -> Beat:
    """A task attempt: the model's reading is the verdict, as for a lesson question
    (``pedagogy.assess_result``), and code picks the move by attempt count
    (``pedagogy.choose_action``: one more try on a miss, the answer at the reveal on the
    next). The key stays withheld until the attempt closes."""
    context = task_assessment_context(engine, beat)
    task = context["task"]
    deviations: list[str] = []
    assessment = assess_result(
        raw, criteria=context["criteria"], graded=True, key_present=True,
        allowed_intents=INTENTS, answer=context["answer"],
        allowed_targets=destinations(engine),
        deviations=deviations,
    )
    brain_debug(
        "assess_raw", session=engine.session_id or None, turn=engine.turn_no, raw=card_text(raw)
    )
    engine._brain(
        "assess",
        beat=beat.kind,
        verdict=assessment.verdict,
        reason=assessment.reason,
        intent=assessment.intent,
        target=assessment.navigation_target or None,
        met=list(assessment.met_criteria) or None,
        missing=list(assessment.missing_criteria) or None,
        evidence=assessment.evidence or None,
        good=assessment.good or None,
        fix=assessment.fix or None,
        task=task.id,
        task_kind=task.kind,
        task_item=context["item"],
        revealed=context["revealed"],
    )
    if deviations:
        engine._brain("assess_deviation", beat=beat.kind, deviations=deviations)
    engine.note_intent(assessment.intent)
    if assessment.intent == "again":
        # Inside a task their last words were the instruction or the feedback: said once
        # more by code, and the attempt is theirs again.
        return _say_again(engine, assessment)
    decision = choose_action(
        assessment, attempt=context["attempt"], assisted=context["assisted"],
        graded=True, final=context["final"],
    )
    accepted = engine.accepted_assessment(context)
    if accepted is not None:
        assessment, decision, context, _move = accepted
    engine._brain(
        "policy_proposed",
        action=decision.action,
        verdict=decision.verdict,
        counts_attempt=decision.counts_attempt,
        praise=decision.praise_allowed,
        result=decision.result,
        attempt=context["attempt"],
        final=context["final"],
        assisted=context["assisted"],
    )
    target = engine.target
    assert target is not None
    if engine.steers(assessment.intent, assessment.navigation_target):
        # A request to move (the next item, another part, the end), made by code the
        # moment it was read: the turn agrees in a sentence. Nothing is graded or
        # recorded, and nothing of the task's board or of the destination is drawn.
        engine._brain(
            "board_withheld", action=decision.action, items=None,
            reason="the turn agrees to a move; it teaches and reveals nothing",
        )
        card = task_feedback_card(
            target, task, item=context["item"], action=decision.action,
            verdict=decision.verdict, intent=assessment.intent, asked=context["question"],
            answer=context["answer"], attempt=context["attempt"], steering=True,
        )
        selected = replace(
            beat, card=card, board=(), auto_reveal=(), media=(), assessment=assessment,
            decision=decision, question_id=context["question_id"],
            question=context["question"],
            assisted=context["assisted"], graded_question=True, allows_praise=False,
            max_words=int(LESSON["teach"]["feedbackWordsMax"]),
        )
        return engine._emit(selected) or selected
    selected = task_feedback(engine, beat, assessment, decision, context)
    selected = engine.accept_response(selected, context)
    return engine._emit(selected) or selected


def _say_again(engine: LessonEngine, assessment: Any) -> Beat:
    """"Say that again", read by the private assessor: before any feedback card is built,
    the tutor's last words are said once more by code, with no speaking generation
    (``LessonEngine.say_again``, a ``replay`` beat). Nothing is graded, no attempt is
    spent, and the floor and the question on it stay as they were."""
    engine._brain(
        "policy_override", why="again", action="replay", scope=assessment.navigation_target,
    )
    return engine.say_again(assessment.navigation_target)


def accept_assessment(engine: LessonEngine, beat: Beat, raw: str) -> Beat:
    """Freeze accepted evidence and a single feedback card before any speech: the
    assessor's reading is accepted (``assess_result``), and the engine's response
    (``LessonEngine.respond``: the policy's action and the move after it) is the card."""
    if not beat.grades:
        return beat
    if is_task_grade(beat):
        return accept_task_assessment(engine, beat, raw)
    if beat.kind == "place":
        # The opening answer, read: its claims and credits shape the first move, which
        # the turn that meets the answer makes (``LessonEngine.place_beat``).
        brain_debug(
            "assess_raw", session=engine.session_id or None, turn=engine.turn_no,
            raw=card_text(raw),
        )
        engine.read_opening(raw)
        selected = engine.place_beat()
        return engine._emit(selected) or selected
    context = engine.assessment_context(beat)
    deviations: list[str] = []
    assessment = assess_result(
        raw, criteria=context["criteria"], graded=context["graded"],
        key_present=context["key_present"], allowed_intents=INTENTS,
        answer=context["answer"],
        allowed_targets=destinations(engine),
        deviations=deviations,
        open_criteria=tuple(entry["id"] for entry in context.get("open_criteria", ())),
        credit_turn=engine.learner_turn,
    )
    brain_debug(
        "assess_raw", session=engine.session_id or None, turn=engine.turn_no, raw=card_text(raw)
    )
    engine._brain(
        "assess",
        beat=beat.kind,
        verdict=assessment.verdict,
        reason=assessment.reason,
        intent=assessment.intent,
        target=assessment.navigation_target or None,
        met=list(assessment.met_criteria) or None,
        missing=list(assessment.missing_criteria) or None,
        misconception=assessment.misconception or None,
        evidence=assessment.evidence or None,
        asked=assessment.learner_question or None,
        credits=[f"{c.criterion_id}:{c.kind}" for c in assessment.credits] or None,
    )
    if deviations:
        # The assessor's reading stands; what strayed from the card's shape is logged.
        engine._brain("assess_deviation", beat=beat.kind, deviations=deviations)
    before = tuple(str(entry["id"]) for entry in context.get("met_before", ()))
    carried = with_met_before(assessment, before)
    if carried is not assessment:
        # What earlier answers on this check met stays met: a follow-up's answer is never
        # failed on it, and one short only of it is right.
        engine._brain(
            "assess_carried", beat=beat.kind, carried=list(carried.carried),
            verdict=carried.verdict, missing=list(carried.missing_criteria) or None,
        )
        assessment = carried
    if assessment.credits:
        # What the same answer showed or claimed of other criteria still open: applied
        # before the policy decides, on the turn lane (REDESIGN 3.5).
        engine.credit(assessment.credits, engine.learner_turn)
    engine.note_intent(assessment.intent)
    also_asked = assessment.learner_question
    kept = False
    held = engine.held_assessment(context)
    if held is not None:
        # They spoke before the feedback on their answer was heard; the assessor read their
        # words with that answer. Its intent, never their words, says what they were.
        held_assessment, held_decision, held_context = held
        if assessment.intent in STEERING_INTENTS:
            # A request to move: the answer stands and counts, and the move is theirs.
            engine.count_held(assessment.intent)
        elif assessment.intent == "answer" and VERDICT_RANK.get(
            assessment.verdict, 0,
        ) >= VERDICT_RANK.get(held_assessment.verdict, 0):
            # They went on with the answer: the whole is judged, and no lower than its start.
            engine.drop_held()
        else:
            # A question or an aside of their own, or words that would only lower what the
            # answer was judged: the decision on the answer stands, is expressed again and
            # counts once heard, and what they added is answered first, in the same turn.
            kept = True
            engine.keep_held(assessment.intent)
            if assessment.intent != "answer":
                also_asked = engine.added_words or also_asked
            assessment, decision, context = held_assessment, held_decision, held_context
            engine.note_intent(assessment.intent)
    if not kept and assessment.intent == "again":
        return _say_again(engine, assessment)
    target = engine.target
    if target is None:
        return beat
    if assessment.intent == "feeling" and engine.pending_question:
        # They come first: the turn meets what they said, asks one thing about it and ends
        # there. No grading, no next idea; the engine holds the lesson until they answer.
        decision = TeachingDecision("acknowledge", "uncertain", False, False, "unassessed")
        engine._brain("policy_override", why="feeling", action=decision.action)
        selected = replace(
            beat, card=feeling_card(target, said=context["answer"]), assessment=assessment,
            decision=decision, question_id=context["question_id"],
            question=context["question"], graded_question=context["graded"],
            allows_praise=False, board=(), auto_reveal=(), media=(),
        )
        return engine._emit(selected) or selected
    if assessment.intent in PRESENCE_INTENTS and engine.pending_question:
        # A greeting, a check that the tutor is there, a fragment, a few words too short
        # to judge, or a remark while the question is open: nothing is graded and no turn
        # is generated; the live session says a short scripted line back and the question
        # stays open, never put again unprompted (owner decision, 3 Nov 2026).
        decision = TeachingDecision("clarify", "uncertain", False, False, "unassessed")
        engine._brain("policy_override", why=assessment.intent, action=WAIT)
        engine.wait_on_question(assessment.intent)
        return replace(
            beat, kind=WAIT, card="", assessment=assessment, decision=decision,
            question_id=context["question_id"], question=context["question"],
            graded_question=context["graded"], allows_praise=False, board=(),
            auto_reveal=(), media=(), grades=False, listens=False,
        )
    if engine.steers(assessment.intent, assessment.navigation_target):
        # A request to move, made by code the moment it was read: the turn agrees in a
        # sentence. Nothing is graded, and nothing of the destination is drawn.
        decision = TeachingDecision("clarify", "uncertain", False, False, "unassessed")
        engine._brain(
            "board_withheld", action=decision.action, items=None,
            reason="the turn agrees to a move; it teaches and reveals nothing",
        )
        card = agree_card(
            target, intent=assessment.intent, asked=context["question"],
            answer=context["answer"], focus=context["focus"],
        )
        selected = replace(
            beat, card=card, assessment=assessment, decision=decision,
            question_id=context["question_id"], question=context["question"],
            graded_question=context["graded"], allows_praise=False, board=(),
            auto_reveal=(), media=(), max_words=int(LESSON["teach"]["feedbackWordsMax"]),
        )
        return engine._emit(selected) or selected
    return engine.respond(beat, assessment, context, also_asked=also_asked)


def evidence_request(engine: LessonEngine, turn_id: int) -> str | None:
    """The private evidence reader's card for the learner turn ``turn_id`` that no
    assessment reads (REDESIGN 3.5): a reply, an aside, a remark in a lesson stage. None
    when nothing is open to credit, inside a task, or outside the lesson's teaching (the
    opening reads its own answer; the recap and the end read none)."""
    if engine.stage in ("opening", "task", "offer", "recap", "done"):
        return None
    said = engine.last_heard
    opened = engine.open_criteria()
    if not said.strip() or not opened:
        return None
    engine.note_evidence_words(
        turn_id, said, frozenset(entry.criterion_id for entry in opened),
    )
    engine._brain("evidence_request", turn_id=turn_id, criteria=len(opened))
    return evidence_card(
        said=said, asked=engine.listening_question,
        previous=" ".join(
            " ".join(engine._last_said).split()[-int(LESSON["memory"]["maxLineWords"]):]
        ),
        open_criteria=[{"id": entry.criterion_id, "says": entry.says} for entry in opened],
    )


def accept_credits(engine: LessonEngine, raw: str, turn_id: int) -> tuple[Credit, ...]:
    """The evidence reader's credits for learner turn ``turn_id``: each for a criterion
    that was open when the turn was read, each a quote of the learner's own words in that
    turn. A quote that is not in what they said is dropped: that is a check on the quote,
    never a reading of what it means. The caller applies them on the turn lane
    (``engine.credit``)."""
    words, open_ids = engine.evidence_words(turn_id)
    deviations: list[str] = []
    try:
        value = json.loads(raw) if raw.strip() else {}
    except ValueError:
        value, deviations = {}, ["not json"]
    if not isinstance(value, dict):
        value, deviations = {}, ["not an object"]
    credits = read_credits(
        value.get("credits"), open_ids=open_ids, words=words, turn_id=int(turn_id),
        deviations=deviations,
    )
    engine._brain(
        "evidence_read", turn_id=turn_id,
        credits=[f"{c.criterion_id}:{c.kind}" for c in credits] or None,
        deviations=deviations or None,
    )
    return credits


def response_headers(beat: Beat) -> str:
    """Trusted internal headers for offline completion, never supplied by the renderer."""
    if beat.assessment is None:
        return ""
    verdict = beat.assessment.verdict
    operational = "question" if verdict == "uncertain" else verdict
    target = f" {beat.assessment.navigation_target}" if beat.assessment.navigation_target else ""
    return f"INTENT: {beat.assessment.intent}{target}\nVERDICT: {operational}\n"


def strip_response_headers(text: str) -> str:
    """A speaking model cannot replace the accepted intent or verdict: its INTENT and
    VERDICT lines are dropped; words it put after a value on such a line are speech."""
    return drop_header(drop_header(text, INTENT_PREFIX), VERDICT_PREFIX)
