"""The compile after TCY's academic-team feedback and Viji's v3.3 prompts (12 Nov 2026).

The plan says what the document is for, what kind of material it is and how a natural
teacher teaches it (``profile``); a lesson is planned for ``lesson.pace.baseMinutes`` and
every type of a task is covered (TCY #1, #5); a plan over ``maxTargets`` merges related
objectives, never refusing the lesson; a chunk with nothing worth testing has no check
(TCY #2, #9) and related chunks may lead to one check; the tutor's own example is an
illustration written in full on the board, never a case (TCY #6); a worked example is a
demonstration, never a case (TCY #19); no board line splits alternatives with a slash
(TCY #21); the review passes natural explanation and flags an exam rule the document does
not state (TCY #14, the "three-second rule"). Every model reply here is scripted.
"""

from __future__ import annotations

import copy

from compile_support import (
    ARTICLES_AUTHOR,
    ARTICLES_PLAN,
    articles_compiler,
    author,
    case,
    chunk,
    compiled,
    example,
    plan_entry,
    point,
)
from support import articles_source
from tutor_agent.lesson.blueprint import ILLUSTRATION, validate_v3
from tutor_agent.lesson.compiler import (
    AUTHOR_COMPACT,
    AUTHOR_SYSTEM,
    MEDIA_RULES,
    PICTURE_REVIEW_SYSTEM,
    PLAN_COMPACT,
    PLAN_OUTLINE,
    PLAN_PART,
    PLAN_SYSTEM,
    REVIEW_REPAIR,
    REVIEW_SYSTEM,
    TASK_RULES,
    _joined_to_fit,
    _read_review,
)
from tutor_agent.limits import ENUMS, LESSON

MOST = int(LESSON["compile"]["maxTargets"])
PROMPTS = {"PLAN_SYSTEM": PLAN_SYSTEM, "PLAN_COMPACT": PLAN_COMPACT,
           "PLAN_OUTLINE": PLAN_OUTLINE, "PLAN_PART": PLAN_PART, "AUTHOR_SYSTEM": AUTHOR_SYSTEM,
           "AUTHOR_COMPACT": AUTHOR_COMPACT, "MEDIA_RULES": MEDIA_RULES,
           "TASK_RULES": TASK_RULES, "REVIEW_SYSTEM": REVIEW_SYSTEM}


# -- the prompts -----------------------------------------------------------------------------


def test_the_planner_recognises_the_document_and_plans_its_length_and_every_type():
    assert f"one of {', '.join(ENUMS['documentRole'])}" in PLAN_SYSTEM
    # Bare material is a text; a document that sets out a lesson's stages or timings for a
    # teacher is a lesson plan (Dust of Snow's "30 Minute Complete Lesson Flow").
    assert "text" in ENUMS["documentRole"]
    assert "- text: a text taught as it stands, with no teaching of its own" in PLAN_SYSTEM
    assert "lays out a lesson's stages, activities or timings for a teacher" in PLAN_SYSTEM
    assert '"profile": {"role": "teaching_notes", "kind": "...", "approach": "..."}' in (
        PLAN_SYSTEM)
    for style in ("- a poem: read it aloud first", "- a story or a passage: understanding first",
                  "- a grammar rule: the rule, examples of it, then the learner uses it",
                  "- a set of questions: one question at a time",
                  "- a teacher's lesson plan: its stages, in its order",
                  "- an exam task with several types or variations: the method once, then "
                  "each type"):
        assert style in PLAN_SYSTEM, style
    base = LESSON["pace"]["baseMinutes"]
    assert f"planned for about {base} minutes of teaching" in PLAN_SYSTEM
    assert "the basics of the task or topic, the method, a demonstration of it, practice, and " \
           "feedback" in PLAN_SYSTEM
    assert "never drop the document's content to fit the time" in PLAN_SYSTEM
    assert "the plan covers EACH of them" in PLAN_SYSTEM
    assert "merge related objectives into one target each" in PLAN_SYSTEM
    # The framing is the document's own, never a fixed exam audience.
    assert "Indian learners" not in PLAN_SYSTEM and "short, engaging" not in PLAN_SYSTEM
    assert "spoken English lessons" not in PLAN_SYSTEM
    assert "in whatever subject the approved document teaches" in PLAN_SYSTEM
    # A document with no teaching of its own is taught as a natural teacher would.
    assert "never presenting that explanation as the document's words" in PLAN_SYSTEM


def test_shortening_and_parts_never_drop_objectives_stages_or_pictures():
    assert "never drops an objective, a teacher's stage or a picture's place" in PLAN_COMPACT
    assert "keeps every objective, every teacher's stage in its order" in PLAN_OUTLINE
    assert '"profile": {"role": "...", "kind": "...", "approach": "..."}' in PLAN_OUTLINE
    assert "never drops an objective, a teacher's stage or a picture's place" in PLAN_PART
    assert "never adds a check to a chunk with nothing worth testing" in AUTHOR_COMPACT


def test_vijis_developer_notes_and_labels_are_plain_words():
    for name, text in PROMPTS.items():
        for meta in ("TEACHING_MODEL", "PROTECTED_TASK_MODEL", "stage-aware", "cannot repair",
                     "prompt-first", "runtime contract", "validator", "If a scenario is "
                     "imaginary", "everyday example of your own", "kind made"):
            assert meta not in text, (name, meta)
    assert "a worked example the document shows to teach is a demonstration" in (
        AUTHOR_SYSTEM.casefold())
    assert "a model answer that belongs to a task the learner has not tried yet" in (
        AUTHOR_SYSTEM.casefold())


def test_the_writer_keeps_the_9_10_nov_rules_and_takes_the_agreed_ones():
    # Kept: no scenario or "imagine", own-words recall is recall, a case is the document's.
    assert "Never write a scenario and never ask the learner to imagine one" in AUTHOR_SYSTEM
    assert '"explain in your own words what the task asks" is recall' in AUTHOR_SYSTEM
    assert "Take the case from the document only" in AUTHOR_SYSTEM
    # Taken: no-check chunks, integrated checks, the illustration, no slash, key-idea marks.
    assert "A chunk with nothing worth testing has check: null" in AUTHOR_SYSTEM
    assert "ONE integrated check, on the last of them" in AUTHOR_SYSTEM
    assert "- illustration: only where the document gives no instance" in AUTHOR_SYSTEM
    assert "never a practice case" in AUTHOR_SYSTEM
    assert 'Never set alternatives apart with a slash' in AUTHOR_SYSTEM
    assert "Highlight only the key idea of the step, the words its check depends on" in (
        AUTHOR_SYSTEM)
    assert "An overview (what a task is, its format, how it is scored) has none" in AUTHOR_SYSTEM
    assert "A chunk taught in depth keeps a check" not in REVIEW_REPAIR


def test_media_and_task_rules_bind_pictures_by_objective_and_demonstrate_worked_examples():
    assert "never to a chunk merely because it is on the same page" in MEDIA_RULES
    assert "an image a task sets the learner never before that task" in MEDIA_RULES
    assert "nothing said before the check may have analysed it" in MEDIA_RULES
    assert "left unplaced, and code reports it" in MEDIA_RULES
    assert "A worked example is a demonstration" in TASK_RULES
    assert "never a check's case" in TASK_RULES
    assert "A guided attempt, where the tutor helps, is learning, never evidence of mastery" in (
        TASK_RULES)


def test_the_reviewer_passes_natural_explanation_and_flags_an_exam_rule_the_blocks_lack():
    assert "Natural explanation from general knowledge passes" in REVIEW_SYSTEM
    # An illustration that retells the document's own material is unfaithful, true or not.
    assert ("An illustration that retells or sums up the document's own chart, picture, "
            "passage, story or poem") in REVIEW_SYSTEM
    assert "judge every one of them, whatever it talks about" in PICTURE_REVIEW_SYSTEM
    assert '("the three-second rule")' in REVIEW_SYSTEM
    assert "For a document with no teaching of its own, its interpretation passes too" in (
        REVIEW_SYSTEM)
    assert "A chunk with no check is a legitimate teaching step" in REVIEW_SYSTEM
    assert "the blocks of the earlier chunks of the target that its criteria cite" in (
        REVIEW_SYSTEM)
    # Kept: echo with own-words recall, and support from the targets it builds on.
    assert "however personally it is put" in REVIEW_SYSTEM
    assert "by the blocks of the targets it builds on" in REVIEW_SYSTEM


# -- the plan --------------------------------------------------------------------------------


def test_the_plans_profile_is_read_and_stored_and_a_wanting_one_never_costs_a_call():
    model = articles_compiler()
    plan = compiled(model)
    assert plan.profile is not None and plan.profile.role == "teaching_notes"
    reply = copy.deepcopy(ARTICLES_PLAN)
    reply["profile"] = {"role": "Question Set", "kind": "five grammar questions",
                        "approach": "One question at a time."}
    plan = compiled(articles_compiler(plan=reply))
    assert plan.profile is not None and plan.profile.role == "question_set"
    # A plan with nothing else wrong is taken without a profile it lacks: no repair call.
    del reply["profile"]
    model = articles_compiler(plan=reply)
    plan = compiled(model)
    assert plan.profile is None and model.stages().count("plan") == 1
    assert any(w.startswith("plan: profile left out") for w in plan.warnings)
    # The author and the reviewer read what the document is and how it is taught.
    model = articles_compiler()
    compiled(model)
    for stage in ("author", "review"):
        first = next(messages[0]["content"] for called, messages in model.conversations
                     if called == stage)
        assert "THE DOCUMENT: a short grammar lesson (teaching notes)." in first, stage


def _many(count: int) -> dict:
    """The articles plan with ``count`` targets, each built from the rule block."""
    reply = copy.deepcopy(ARTICLES_PLAN)
    extra = [plan_entry(f"t{n}", ["P2"], capability=f"Apply part {n} of the rule")
             for n in range(2, count + 1)]
    reply["targets"] += extra
    reply["sections"][1]["targetIds"] = ["t1", *(t["id"] for t in extra)]
    return reply


def test_a_plan_over_the_cap_is_sent_back_to_merge_and_then_joined_never_refused():
    """Production: "Finance Process Overview" was refused with 21 targets against 16. The
    repair asks for related objectives merged; a plan still over after its repairs is
    joined by code, every objective and block kept."""
    too_many = _many(MOST + 5)
    plain = author([chunk("c1", [point("Use a before a consonant sound.", ["P2"])])])
    authors = {"t1": copy.deepcopy(ARTICLES_AUTHOR),
               **{f"t{n}": copy.deepcopy(plain) for n in range(2, MOST + 1)}}
    model = articles_compiler(plan=too_many, authors=authors)
    plan = compiled(model)
    repair = [m for s, _y, m in model.calls if s == "plan"][1]
    assert f"{MOST + 5} targets; a plan holds at most {MOST}: merge related objectives" in repair
    assert len(plan.targets) <= MOST and model.stages().count("plan") == 3
    joined = [w for w in plan.warnings if "code joined" in w]
    assert joined and "keeping every objective and block" in joined[0]
    capabilities = " ".join(t.capability for t in plan.targets)
    assert all(f"part {n} of the rule" in capabilities for n in range(2, MOST + 6))
    assert validate_v3(plan, articles_source()) == []


def test_joining_keeps_both_objectives_sources_and_the_sections_that_named_them():
    plan = _many(MOST + 2)
    plan["targets"][3]["needs"] = ["t3"]
    fitted, joined = _joined_to_fit(plan)
    assert len(fitted["targets"]) == MOST and len(joined) == 2
    named = {t for s in fitted["sections"] for t in s["targetIds"]}
    assert named == {t["id"] for t in fitted["targets"]}
    for target in fitted["targets"]:
        assert target["id"] not in target["needs"]


# -- chunks, checks and examples -------------------------------------------------------------


def _with(**chunk_changes) -> dict:
    reply = copy.deepcopy(ARTICLES_AUTHOR)
    reply["chunks"][0].update(chunk_changes)
    return reply


def test_an_illustration_of_the_tutors_own_is_taught_as_an_example_only():
    own = example("x1", ILLUSTRATION, "a cat / an apple", ["P2"],
                  use="The first sound picks the article.")
    plan = compiled(articles_compiler(authors={"t1": _with(examples=[own])}))
    [shown] = plan.targets[0].chunks[0].examples
    assert shown.kind == ILLUSTRATION and shown.text == "a cat / an apple"
    assert validate_v3(plan, articles_source()) == []
    # As a practice case it is sent back, then dropped with the check that needs it.
    check = copy.deepcopy(ARTICLES_AUTHOR["chunks"][0]["check"])
    check.update(kind="apply", uses="", case=case(ILLUSTRATION, "an hour", ["P2"]))
    model = articles_compiler(authors={"t1": [_with(check=check), _with(check=check)]})
    plan = compiled(model)
    assert any("practice case kind must be one of" in m
               for s, _y, m in model.calls if s == "author")
    assert plan.targets[0].chunks[0].check is None


def test_a_case_in_words_the_targets_points_explain_is_sent_back_then_dropped():
    """Lab, 12 Nov 2026 (Describe Image): t1's target check, "explain what Describe Image
    asks", was worked on P11 quoted whole, the very block its points had just explained, and
    t7's checks on the sentence its example showed. A case is material nobody explained:
    one whose block the target's points cite is sent back, then dropped."""
    check = copy.deepcopy(ARTICLES_AUTHOR["chunks"][0]["check"])
    check.update(kind="apply", uses="", case=case(
        "passage", "Use a before a consonant sound and an before a vowel sound.", ["P2"]))
    model = articles_compiler(authors={"t1": [_with(check=check), _with(check=check)]})
    plan = compiled(model)
    assert any("t1c1kc: its words are a block the target's points explain" in m
               for s, _y, m in model.calls if s == "author")
    assert plan.targets[0].chunks[0].check is None
    assert any("t1c1kc dropped: its words are a block" in w for w in plan.warnings)


def test_every_illustration_is_reviewed_against_the_documents_material_and_dropped_if_retold():
    """Lab, 12 Nov 2026: "Overall, hotels were the dominant choice across all four regions"
    (Describe Image) and a summary of the poem (a bare poem) passed as illustrations. The
    review of the pictures judges every illustration against THE DOCUMENT'S MATERIAL, even
    in a document with no picture; one that retells the document's own material is
    dropped with a warning."""
    own = example("x1", ILLUSTRATION, "She waited an hour for a university bus.", ["P2"],
                  use="An hour starts with a vowel sound.")
    retold = {"instances": [{"id": "t1c1x1", "picture": "", "faithful": False,
                             "problem": "it is the document's own example sentence",
                             "use": ""}]}
    model = articles_compiler(authors={"t1": _with(examples=[own])}, picture_reviews=retold)
    plan = compiled(model)
    [message] = [m for s, _y, m in model.calls if s == "pictureReview"]
    assert "THE DOCUMENT'S MATERIAL:" in message and "THE DOCUMENT'S PICTURES" not in message
    assert "t1c1x1 (an example in t1c1, the tutor's own illustration)" in message
    assert plan.targets[0].chunks[0].examples == []
    assert any("t1c1x1 dropped on the review of the document's material" in w
               for w in plan.warnings)
    # A document with no picture and no illustration costs no such call.
    model = articles_compiler()
    compiled(model)
    assert "pictureReview" not in model.stages()


def test_an_illustration_citing_another_part_or_a_number_the_document_lacks_is_dropped():
    away = example("x1", ILLUSTRATION, "She has 37 apples.", ["P2"], use="Plural.")
    model = articles_compiler(authors={"t1": [_with(examples=[away]), _with(examples=[away])]})
    plan = compiled(model)
    assert plan.targets[0].chunks[0].examples == []
    assert any("t1c1x1" in w and "never states" in w for w in plan.warnings)


def test_a_board_line_that_splits_alternatives_with_a_slash_is_sent_back_then_dropped():
    slashed = point("Use a or an by sound.", ["P2"],
                    {"kind": "note", "text": "a/an: by first sound"})
    reply = _with(points=[slashed])
    model = articles_compiler(authors={"t1": [reply, copy.deepcopy(reply)]})
    plan = compiled(model)
    assert any("'a/an' sets alternatives apart with a slash" in m
               for s, _y, m in model.calls if s == "author")
    assert plan.targets[0].chunks[0].points[0].board == []


def test_a_chunk_with_no_check_is_still_judged_as_one_idea():
    target = {"id": "t1", "chunks": [
        {"id": "t1c1", "points": [{"id": "t1c1p1", "cites": ["P2"]}], "examples": [],
         "check": None, "altAngle": ""}], "targetCheck": None}
    raw = {"chunks": [{"id": "t1c1", "oneIdea": False, "ideas": "the rule; its exception"}]}
    assert _read_review(raw, target, [], {"t1c1"}).several_ideas == {
        "t1c1": "the rule; its exception"}
    # Said in passing (no section taught in depth under it), it is not judged.
    assert _read_review(raw, target, []).several_ideas == {}
