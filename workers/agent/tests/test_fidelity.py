"""The real-time fidelity guard (``lesson/fidelity.py``): each guard cuts its case, and the
near misses that would be false cuts pass.

The contexts are the redesign's two fixtures (``fixtures/plans/*.v3.json``) over their own
documents: Read Aloud lists its scoring areas Content, Pronunciation, Oral Fluency and
binds 30 and 40 to seconds; Describe Image says "a 30–40 second description" and lists
Content, Pronunciation, Oral fluency too. "Pronunciation is the third scoring area" is the
error both arms of the 3 Nov Read Aloud A/B made (``tmp/revamp/STATE.md``).
"""

from __future__ import annotations

from functools import cache

import pytest

from test_blueprint_v3 import fixture
from tutor_agent.lesson.fidelity import (
    FIDELITY,
    FINDING_KINDS,
    SETUP,
    UNITS,
    FidelityContext,
    FidelityInputs,
    Finding,
    TurnGuard,
    check_sentence,
)

#: What the learner said in the session the contexts are for.
LEARNER = ("Um, I look at the, you know, highs and lows first.",)


@cache
def inputs(name: str, learner: tuple[str, ...] = LEARNER) -> FidelityInputs:
    plan, source = fixture(name)
    target = plan.targets[0]
    return FidelityInputs(
        numbers=tuple(plan.fidelity.numbers),
        sequences=tuple(plan.fidelity.sequences),
        material="\n".join(chunk.material.text for t in plan.targets for chunk in t.chunks),
        document=source.text(),
        quotable=tuple(point.text for chunk in target.chunks for point in chunk.points),
        learner_words=learner,
    )


@cache
def context(name: str = "read-aloud") -> FidelityContext:
    return FidelityContext.from_inputs(inputs(name))


def cut(sentence: str, name: str = "read-aloud", *, check: bool = False) -> Finding | None:
    found = check_sentence(sentence, context(name), check_or_hint=check)
    return found if found is not None and found.cut else None


def noted(sentence: str, name: str = "read-aloud", *, check: bool = False) -> Finding | None:
    found = check_sentence(sentence, context(name), check_or_hint=check)
    return found if found is not None and not found.cut else None


# -- the number guard ---------------------------------------------------------------------------


@pytest.mark.parametrize("sentence, value, unit", [
    ("You have 35 seconds to prepare.", "35", "time"),
    ("You get forty-five seconds to read it.", "45", "time"),
    ("The task has four parts.", "4", "count"),
    ("It is scored out of 90.", "90", "score"),
    ("A score of 79 is a good target.", "79", "score"),
    ("Content is worth 15 percent of the score.", "15", "score"),
    ("Content is worth 15% of the score.", "15", "score"),
    ("You have a two-minute window to record.", "2", "time"),
])
def test_a_number_bound_to_a_unit_the_document_never_states_with_it_is_cut(
    sentence: str, value: str, unit: str,
) -> None:
    found = cut(sentence)
    assert found is not None and found.kind == "number", sentence
    assert found.fields()["value"] == value and found.fields()["unit"] == unit


@pytest.mark.parametrize("sentence", [
    "There are two things to notice.",           # "things" is no unit
    "You have forty seconds to speak.",          # the document's own forty seconds
    "You have 40 seconds to speak.",
    "You normally get 30 to 40 seconds to prepare.",
    "The prompt runs up to about 60 words.",
    "Try one more question.",                    # "one" is a pronoun or an article
    "Name two of the three scoring areas.",      # three: the length of a list in the material
    "You got two out of three right.",           # a tally, not a scale
])
def test_near_misses_of_the_number_guard_pass(sentence: str) -> None:
    assert cut(sentence) is None, sentence


def test_a_number_the_learner_said_may_be_said_back() -> None:
    said = (*LEARNER, "I usually get about 35 seconds before I start, I think.")
    ctx = FidelityContext.from_inputs(inputs("read-aloud", said))
    sentence = "You said about 35 seconds, and that is worth checking."
    assert check_sentence(sentence, ctx, check_or_hint=False) is None
    assert cut(sentence) is not None  # in a session where they never said it


def learner_said(name: str, *said: str) -> FidelityContext:
    return FidelityContext.from_inputs(inputs(name, (*LEARNER, *said)))


def test_a_number_the_learner_said_with_another_unit_is_not_theirs_with_this_one() -> None:
    """Session 9f706d84 (11.1): the learner said "five or six of them" of the 5–6 questions,
    and the tutor said "five to six seconds of silence"; the document binds 6 to questions
    and scores, never to seconds. DI knows-early 90 (4 Nov trial): the learner said "about
    10 percent", and the tutor "the first ten seconds"."""
    ctx = learner_said("describe-image", "There are usually five or six of them.")
    found = check_sentence(
        "Five to six seconds of silence stops the recording.", ctx, check_or_hint=False,
    )
    assert found is not None and found.cut
    assert found.fields() == {"value": "6", "unit": "time", "said": "five to six"}
    assert check_sentence("You get five or six questions.", ctx, check_or_hint=False) is None
    percent = learner_said("describe-image", "Transport is only about 10 percent.")
    assert check_sentence("Transport is about ten percent.", percent,
                          check_or_hint=False) is None
    found = check_sentence("Do the first ten seconds aloud.", percent, check_or_hint=False)
    assert found is not None and found.cut and found.fields()["unit"] == "time"


def test_a_number_the_learner_said_with_no_unit_takes_one_the_document_never_gives_it() -> None:
    """RA because-what 10 (4 Nov trial): "maybe ten?" said of the preparation seconds, and
    the tutor's "Ten seconds isn't the number the format gives" sets it right. The document
    states no 10, so the learner's bare ten may be said with seconds; a number the document
    binds to units of its own may not."""
    ctx = learner_said("read-aloud", "We get some seconds to prepare... maybe ten?")
    sentence = "Ten seconds isn't the number the format gives."
    assert check_sentence(sentence, ctx, check_or_hint=False) is None
    assert cut(sentence) is not None  # in a session where they never said it


def test_points_bind_a_score_and_a_count_alike() -> None:
    """"Points" names a score ("two points") and the items of a list ("three key points"):
    a number bound to it is stated when the document states it with either (RA knows-early
    101, 4 Nov trial: "Those three preparation points", where the document's three is a
    count of questions)."""
    ctx = FidelityContext.from_inputs(FidelityInputs(document=(
        "Then evaluate your response using the three questions below."
    )))
    assert check_sentence("Say your three preparation points out loud.", ctx,
                          check_or_hint=False) is None
    assert check_sentence("That is worth three points.", ctx, check_or_hint=False) is None
    found = check_sentence("Say your four preparation points.", ctx, check_or_hint=False)
    assert found is not None and found.cut


def test_a_number_the_document_never_states_and_no_unit_binds_is_only_noted() -> None:
    found = noted("Back in 2012 that changed.")
    assert found is not None and found.kind == "number"
    assert found.fields() == {"value": "2012", "unit": "", "said": "2012"}
    assert noted("Content comes first.") is None  # no number at all


def test_the_document_binds_its_numbers_the_way_it_says_them() -> None:
    """Describe Image says "a 30–40 second description": 30 and 40 are times there, so the
    tutor may say it the same way, and 35 seconds is still cut."""
    assert cut("You give a 30-40 second description.", "describe-image") is None
    assert cut("You give a 30–40 second description.", "describe-image") is None
    assert cut("You get 35 seconds to describe it.", "describe-image") is not None


def test_a_number_in_a_question_is_noted_never_cut() -> None:
    """A question states nothing: a check may offer a wrong option on purpose."""
    found = check_sentence(
        "Is it 35 seconds or 40 seconds?", context(), check_or_hint=True,
    )
    assert found is not None and found.kind == "number" and not found.cut


# -- the ordinal guard --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["read-aloud", "describe-image"])
@pytest.mark.parametrize("sentence", [
    "Pronunciation is the third scoring area.",
    "Pronunciation is the third scoring area, and the good news is that you do not need a "
    "British or American accent, only clear, recognisable sounds.",   # the A/B's sentence
    "The third scoring area is Pronunciation.",
    "Oral fluency is the first area they score.",
])
def test_an_ordinal_that_is_not_the_items_place_in_its_sequence_is_cut(
    name: str, sentence: str,
) -> None:
    found = cut(sentence, name)
    assert found is not None and found.kind == "ordinal", sentence


def test_the_ordinal_finding_names_the_item_and_its_place() -> None:
    found = cut("Pronunciation is the third scoring area.")
    assert found is not None
    assert found.fields() == {
        "ordinal": "third", "item": "pronunciation", "position": "2", "sequence": "s1",
    }


@pytest.mark.parametrize("sentence", [
    "Pronunciation is the second scoring area.",         # the right place
    "The third scoring area is Oral Fluency.",
    "Content is the first area and Pronunciation the second.",
    "First, look at Pronunciation.",                     # a discourse "first"
    "At first, Pronunciation feels hard.",
    "The first pronunciation slip was on the last word.",
    "Content and Pronunciation are the first two.",
    "In the second half, Content matters most.",
    "Pronunciation comes after Content.",
])
def test_near_misses_of_the_ordinal_guard_pass(sentence: str) -> None:
    assert cut(sentence) is None, sentence


def test_a_wrong_ordinal_in_a_question_is_noted_never_cut() -> None:
    found = check_sentence(
        "Pronunciation is the third scoring area, isn't it?", context(), check_or_hint=True,
    )
    assert found is not None and found.kind == "ordinal" and not found.cut
    assert check_sentence(
        "Is Pronunciation the second or the third area?", context(), check_or_hint=True,
    ) is None


# -- the quote guard ----------------------------------------------------------------------------


def test_an_invented_quotation_in_a_check_is_cut() -> None:
    sentence = 'Which word carries the stress in "The weather was lovely yesterday"?'
    found = cut(sentence, check=True)
    assert found is not None and found.kind == "quote"
    assert found.fields() == {"quote": "The weather was lovely yesterday"}


def test_a_quote_outside_a_check_or_a_hint_is_not_read() -> None:
    sentence = 'Someone might say "The weather was lovely yesterday" here.'
    assert check_sentence(sentence, context(), check_or_hint=False) is None


@pytest.mark.parametrize("sentence", [
    # The learner's own words, without the fillers they said them with.
    'You said "I look at the highs and lows" - which one would you lead with?',
    # The document's own words.
    'What does "Read Aloud is not a race" ask of you?',
    'Which scoring area looks at "Omissions, insertions and replacements"?',
    # The plan's own words: a point of the target, which says the document in other words.
    'Why does "the same response shows that you can recognise written language" matter?',
])
def test_quotes_of_the_document_the_plan_or_the_learner_pass(sentence: str) -> None:
    assert cut(sentence, check=True) is None, sentence


def test_a_quote_the_stream_split_at_a_full_stop_is_read_to_the_sentences_edge() -> None:
    assert cut('Read this: "The weather was lovely.', check=True) is not None
    assert cut('Then: it rained all day." Which word is stressed?', check=True) is not None


# -- the guard as a whole -----------------------------------------------------------------------


def test_a_sentence_gets_at_most_one_finding_a_cut_first() -> None:
    sentence = 'In 2012, "the weather was lovely" and you have 35 seconds.'
    found = check_sentence(sentence, context(), check_or_hint=True)
    assert found == Finding("number", found.detail, True)
    assert found.kind in FINDING_KINDS


def test_board_markers_are_not_read_and_a_pen_marks_words_are() -> None:
    assert cut("[[s1b2]] You have [[highlight: 35 seconds]] to prepare.") is not None
    assert cut("[[s1b3]] You have 40 seconds to speak. [[ask]]") is None


def test_with_nothing_to_hold_a_sentence_to_the_guard_passes_it() -> None:
    empty = FidelityContext.from_inputs(FidelityInputs())
    for sentence in (
        "You have 35 seconds to prepare.",
        "Pronunciation is the third scoring area.",
        'Which word is stressed in "The weather was lovely"?',
    ):
        assert check_sentence(sentence, empty, check_or_hint=True) is None


def test_inputs_may_be_mappings_as_well_as_the_plans_models() -> None:
    ctx = FidelityContext.from_inputs(FidelityInputs(
        numbers=[{"value": "40", "units": ["time"]}],
        sequences=[{"id": "areas", "items": ["Content", "Pronunciation", "Oral fluency"]}],
    ))
    assert check_sentence("You get 40 seconds.", ctx, check_or_hint=False) is None
    found = check_sentence("You get 45 seconds.", ctx, check_or_hint=False)
    assert found is not None and found.cut
    found = check_sentence("Content is the second area.", ctx, check_or_hint=False)
    assert found is not None and found.fields()["sequence"] == "areas"


def test_the_labs_adapter_builds_the_inputs_by_name_with_the_learners_words_as_one_text() -> None:
    """``eval/tutor_lab/naturalness.live_guard`` replays this guard over a lab lesson with
    REDESIGN 8.3's names: no document, the learner's words joined into one text."""
    plan, _source = fixture("read-aloud")
    ctx = FidelityContext.from_inputs(FidelityInputs(
        numbers=tuple(plan.fidelity.numbers), sequences=tuple(plan.fidelity.sequences),
        material=inputs("read-aloud").material,
        learner_words="Um, I look at the, you know, highs and lows first. Maybe 35 seconds.",
    ))
    assert check_sentence("Pronunciation is the third scoring area.", ctx,
                          check_or_hint=False) is not None
    assert check_sentence("You said 35 seconds.", ctx, check_or_hint=False) is None
    quoted = 'You said "I look at the highs and lows": which would you lead with?'
    assert check_sentence(quoted, ctx, check_or_hint=True) is None


# -- one turn -----------------------------------------------------------------------------------

INVENTED_QUOTE = 'Which word is stressed in "The weather was lovely yesterday"?'


def test_a_turn_guard_cuts_the_hand_over_and_says_the_turn_handed_over_nothing() -> None:
    guard = TurnGuard(context(), checks=True, waits=True)
    assert not guard.judge("Here is the idea.", asks=False).cut
    ruling = guard.judge(INVENTED_QUOTE, asks=True)
    assert ruling.cut and ruling.check and ruling.finding.kind == "quote"
    assert guard.handover_cut and [r.sentence for r in guard.cuts] == [INVENTED_QUOTE]
    assert len(guard.timing) == 2 and guard.flags == []


def test_a_turn_guard_reads_quotes_only_where_a_check_or_help_is_given() -> None:
    teaching = TurnGuard(context(), checks=False, waits=True)
    assert not teaching.judge(INVENTED_QUOTE, asks=True).cut and not teaching.handover_cut
    aside = TurnGuard(context(), checks=True, waits=True)
    assert not aside.judge('Someone might say "The weather was lovely" here.', asks=False).cut
    helping = TurnGuard(context(), checks=True, reasks=True)
    assert helping.judge('Think of "The weather was lovely yesterday" here.', asks=False).cut
    assert helping.hands_over and not helping.handover_cut


def test_a_turn_guard_that_holds_nothing_or_fails_lets_every_sentence_through() -> None:
    idle = TurnGuard(None, checks=True, waits=True)
    assert not idle.judge("You have 35 seconds to prepare.", asks=False).cut
    assert idle.timing == [] and idle.judge(INVENTED_QUOTE, asks=True).finding is None
    assert idle.asked == "spoken" and not idle.handover_cut

    class Broken:
        def __getattr__(self, name: str) -> object:
            raise RuntimeError("no plan")

    broken = TurnGuard(Broken(), waits=True)  # type: ignore[arg-type]
    ruling = broken.judge("You have 35 seconds to prepare.", asks=False)
    assert not ruling.cut and "no plan" in ruling.error


def test_a_number_the_guard_only_logs_is_a_flag_of_the_turn() -> None:
    guard = TurnGuard(context())
    assert not guard.judge("Back in 2012 that changed.", asks=False).cut
    (flag,) = guard.flags
    assert flag.finding.kind == "number" and not flag.cut and guard.cuts == []


# -- the trial's false cuts and its dangling questions (4 Nov 2026) ----------------------------


def test_every_unit_form_that_names_one_is_a_unit_word() -> None:
    words = {word for forms in UNITS.values() for word in forms}
    assert set(FIDELITY["singular"]) <= words


@pytest.mark.parametrize("sentence", [
    "Here the three slashes mark three groups of words.",   # "mark" is the verb
    "The two readers score well on Content.",
    "Three judges point to the same slip.",
])
def test_a_unit_word_that_names_one_after_another_word_binds_nothing(sentence: str) -> None:
    assert cut(sentence) is None, sentence


@pytest.mark.parametrize("sentence, value, unit", [
    ("It is a 35 second description.", "35", "time"),        # straight after the number
    ("You have a 35-second window.", "35", "time"),
    ("The task has four scoring parts.", "4", "count"),       # many, after a modifier
])
def test_a_unit_word_still_binds_where_a_phrase_says_it(
    sentence: str, value: str, unit: str,
) -> None:
    found = cut(sentence)
    assert found is not None and found.fields()["value"] == value, sentence
    assert found.fields()["unit"] == unit


@pytest.mark.parametrize("sentence", [
    "Content is scored out of six.",
    "Content is marked out of zero to six, not zero to five.",
    "Pronunciation is scored from 0 to 5.",
])
def test_a_score_a_table_gives_under_its_score_column_is_stated(sentence: str) -> None:
    """Describe Image's table: "Criterion | Score | ..." over "Content | 0–6 | ...". The trial
    cut "Content out of six" and "zero to six" (DI because-what 70, DI expert 18)."""
    assert cut(sentence, "describe-image") is None, sentence


def test_a_score_no_column_gives_is_still_cut() -> None:
    found = cut("Content is scored out of seven.", "describe-image")
    assert found is not None and found.fields()["unit"] == "score"


#: Read Aloud's worked example, Step 1 (P30): a list of four the material prints.
STEP_ONE = "Step 1 - Spot possible problem words: Scandinavian, seafaring, profound, eleventh."
STEP_TWO = ("The Vikings, originating from the Scandinavian countries of Norway, Sweden and "
            "Denmark, were seafaring warriors, traders and explorers.")


@pytest.mark.parametrize("sentence", [
    "The four words all share one trait.",              # RA knows-early 53
    "The four risk words are up on the board as our worked case.",   # RA tcy-feedback 70
    "These four words are the ones the passage itself points to.",   # RA weak-learner 106
])
def test_a_count_of_a_list_the_material_prints_passes(sentence: str) -> None:
    ctx = FidelityContext.from_inputs(FidelityInputs(
        numbers=[{"value": "40", "units": ["time"]}], material="\n".join((STEP_ONE, STEP_TWO)),
    ))
    assert check_sentence(sentence, ctx, check_or_hint=False) is None, sentence
    for wrong in ("The seven words all share one trait.",   # no list of seven
                  "The task has four parts."):               # the list of four is of words
        found = check_sentence(wrong, ctx, check_or_hint=False)
        assert found is not None and found.cut, wrong


def test_a_total_the_tutor_works_out_is_only_logged() -> None:
    """"Ten is the highest total those three can reach" (DI because-what 70) is wrong, but a
    right total is as absent from the document: the guard logs it and the lab's judges
    count it."""
    for sentence in ("Ten is the highest total those three can reach.",
                     "Sixteen is the highest total those three can reach."):
        found = check_sentence(sentence, context("describe-image"), check_or_hint=False)
        assert found is not None and not found.cut and found.fields()["unit"] == ""


#: A case the material does not hold, set up for the question after it (RA knows-early 6).
SETUP_SENTENCE = "Say a candidate reads the whole passage in 20 seconds but stumbles."


def test_a_cut_setup_sentence_cuts_the_question_that_follows_it() -> None:
    guard = TurnGuard(context(), checks=True, waits=True)
    assert not guard.judge("Here is the idea.", asks=False).cut
    assert guard.judge(SETUP_SENTENCE, asks=False).finding.kind == "number"
    ruling = guard.judge("How would that single recording be scored?", asks=True, last=True)
    assert ruling.cut and ruling.finding == Finding(SETUP, "after=number", True)
    assert guard.handover_cut


def test_an_instruction_the_turn_ends_on_is_its_hand_over() -> None:
    """A hand-over written as an instruction (DI knows-early 65: "Say your opening and then
    your body in one go") is the turn's last sentence: cut after its setup, and its quotes
    are read (RA weak-learner 79)."""
    guard = TurnGuard(context(), checks=True, waits=True)
    guard.judge(SETUP_SENTENCE, asks=False)
    assert guard.judge("Read it aloud now, in one go.", asks=False, last=True).cut
    assert guard.handover_cut
    quoted = TurnGuard(context(), checks=True, waits=True)
    ruling = quoted.judge(
        'Say this one aloud for me: "The students watched the planets." Keep the endings '
        "clear.", asks=False, last=True,
    )
    assert ruling.cut and ruling.finding.kind == "quote" and quoted.handover_cut


def test_only_the_hand_over_goes_with_a_cut_sentence() -> None:
    guard = TurnGuard(context(), checks=True, waits=True)
    guard.judge(SETUP_SENTENCE, asks=False)
    assert not guard.judge("Notice where the reading broke.", asks=False).cut
    # The turn's question was asked before its last sentence: that sentence is not the
    # hand-over.
    asking = TurnGuard(context(), checks=True, waits=True)
    assert not asking.judge("Which word would you stress?", asks=True).cut
    asking.judge(SETUP_SENTENCE, asks=False)
    assert not asking.judge("Take your time.", asks=False, last=True).cut
    assert not asking.handover_cut
    # A turn that hands nothing over has no hand-over to cut.
    teaching = TurnGuard(context(), checks=False, waits=False)
    teaching.judge(SETUP_SENTENCE, asks=False)
    assert not teaching.judge("Why does that matter?", asks=True, last=True).cut
