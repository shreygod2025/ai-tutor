# TCY session-flow acceptance

These criteria refer to the six numbered items under “Session flow and student
interaction” on page 2 of the supplied *AI tutor feedback 1* document. The rest of
the feedback history provides context; it does not authorize unrelated product changes.

## 1. Introduce the task before timed performance

The opening is the start of a conversation: an enthusiastic hello, what the task asks
the learner to do in everyday words, then a question about their experience or difficulty.
A brief, gentle joke or playful observation can make the learner comfortable when it
fits the lesson. It never targets the learner, introduces a teaching fact or becomes
another test. The welcome and icebreaker defer exam timing, scoring and detailed rules;
the tutor teaches those from the approved document when they become relevant. What the
session will do is said after the learner's first answer, shaped by it. A newcomer can
answer without exam knowledge or specialist vocabulary. The first answer's card quotes
the actual selected greeting, so teaching builds on it without repeating its welcome
or playful line.

The compiler prepares a repertoire of paired introductions and questions from public
lesson content. Experience, difficulty, confidence, prediction and misconception are
authoring approaches, not a compulsory sequence. Every question asks about the learner as
they are, never a situation, person or friend to imagine; a stored plan's welcome of the
retired scenario approach (`lesson.opening.retiredApproaches`) is read as absent
(`BlueprintV3.without_retired_openings`). The session selects once
without a model call on join, avoids the previous retained opening when alternatives
exist, and persists the pair before playback. Retry and recovery retain it. Existing
sessions pin their compiled artifact; new sessions use the current compiler's plan.

The turn that answers the opening question starts the lesson: their answer met, what
today covers in a sentence or two, then the first step; it asks no personal question.
Spoken over after some of it was heard, it is carried on from there, never made again.
Specific knowledge claims persist as unverified claims;
confidence and preferences establish no mastery. Only the approved diagnostic and its
accepted evidence permit a section to be bypassed. Explicit requests to practise use
lesson navigation and remain distinct from demonstrated knowledge.

Acceptance: with a fresh learner, hear the task introduction before the personal
question. A reply such as “I have never tried it” must be usable without a correct
answer or an imagined timed performance. Inspect every prepared alternative and the
spoken turn. The lab records the selected opening separately, includes it in the
transcript and fidelity review, and semantically reviews every alternative with quoted
evidence. An opening evaluation does not establish audible delivery. Verify that a
specific knowledge claim survives recovery, a correction can withdraw it,
and the learner's clarified need guides the next turn. Existing private-content checks
apply to every opening alternative.

## 2. Acknowledge a follow-up answer and continue from it

The tutor acknowledges the actual answer to its actual question. Personal follow-ups
have a separate conversational floor and saved continuation, rather than borrowing the
pending curriculum test. The learner's preference, worry or self-description is not
graded and establishes no mastery. After the reply, teaching uses that information and
continues from its saved position rather than repeating the earlier explanation.

`engine.followup_delivered` receives the model's personal question, in the model's own
words, when its trailing caption marker is reached after spoken words; the lab's
end-of-turn path applies the same rule. `listening_question` supplies that question to
conversation memory. A follow-up asked while a lesson question is still open returns to
that question once answered. Recovery preserves the question and the destination after
the answer.

Acceptance: answer a diagnostic follow-up, interrupt or reconnect, then answer it.
Verify acknowledgment, relevant continuation and no curriculum attempt. Observe the
mouth and speaking ring during the real audio. The existing remote audio track drives
mouth movement across turns; simulated character tests do not establish live playback.

## 3. Keep repetition requests conversational

“Repeat that,” “slow down” and requests to change direction concern the teaching
interaction. They are responded to directly and do not become subject questions or
board notes. The tutor can reuse the existing board while explaining more simply;
new notes are for new explanatory content. The model distinguishes substantive subject
questions from interaction requests on its card; code does not classify learner words
with a phrase list or automatically copy them to the board.

Acceptance: request repetition and inspect both speech and the board ledger. The
request itself must not be written. A genuine subject question can still be marked by
the model and explained once. This semantic distinction requires provider evaluation
in addition to deterministic tests of the board-control path.

## 4. Diagnose the named learning need

An unclear difficulty earns a relevant personal question about the obstacle. The model
can explore noticing information, selecting ideas, finding words or organising a
response, as relevant to the task. It does not turn the learner's difficulty into an
unrelated test about relationships between scoring categories. No topic-specific branch
or fixed diagnostic question is imposed in code.

Acceptance: give a broad difficulty, then clarify it. The personal question and reply
stay paired, no correctness judgment is recorded, and the next explanation uses the
clarified need. What the learner said about themselves (the first and the latest) is
carried on later teaching cards, so a later step can link back to it. The same mechanism applies to a different language lesson without
changing code or adding vocabulary rules.

## 5. Let the learner choose more practice or continuation

The tutor offers another approved attempt or progression after requested practice.
Accepting more practice keeps the current task's kind, response mode and stimulus kind.
If the next task differs, another go uses the approved current task instead of silently
changing the exercise. Prior delivered support stays assisted; fresh preparation and
response windows do not erase evidence. An explicit request to continue can move to the
next task even when it differs. Missing material is not filled with an invented task.

Which of these the learner asked for is the model's reading (INTENT), never a phrase
matched by code: "another one" or "one more" is more practice, never a move on or the
end of the lesson; "on" or "enough" continues; the lesson's worked example or a practice
question is a goto with that task's id. The move is made the moment the INTENT line is
read, so words spoken over the tutor's agreement land on the destination, and nothing
of the next step is drawn under the agreement.

Acceptance: use a mixed-task lesson. Choose more practice and verify the same skill;
then explicitly choose next and verify progression. Say "Okay, another one." at the
choice and verify another go, never the recap. Ask for the worked example and verify
`steer_committed intent=goto target=sN:<task id>` in the brain log of the turn that heard
it. Confirm that previous answers and feedback remain accounted for and that private keys
stay withheld at the required moment.

## 6. Assess the language objective

The outline's objectives and generated questions derive from the document's language
or communication goal. Technical material inside a chart, passage or model answer is
a stimulus for that skill, not automatically a knowledge target. Vocabulary explicitly
taught as the language objective remains assessable. The document's authored questions
and tasks are preserved; model-generated engagement questions must not substitute a
domain quiz for the intended English skill.

Acceptance: prepare both an English lesson with incidental specialist terms and a
lesson explicitly teaching vocabulary. Inspect objectives, questions, keys and criteria
through the compiler and private assessor card. The first must focus on communication;
the second can legitimately assess its target words. Provider evaluation is needed to
confirm the generated plan respects those instructions across real PDFs.

## Ending the lesson

A request to continue or to see an example never ends the lesson, and a request to end
it always does, with a short wrap-up and no question after. "Okay", "another one", "one
more", "you decide", a request to see or explain an example, a question and a wish for
more practice are never a stop: an example is given in the turn and the lesson stays on
its part. A request to go on past the last part (on, a task skipped at the end, on at
the last task's choice) is the end offer, one short question: wrap up now, or go back to
the parts they went past, or another go at the task they did, or ask anything first. The
lesson's own end and a stop are the wrap-up in one step. The wrap-up asks nothing: no
question of any kind, no check-in, no offer of more; the parts left are named as what to
pick up next time, never as a promise that a next session carries on; the goodbye
follows. A stop holds when the learner talks over the agreement or the agreement cannot
be said, and a stop over the wrap-up is the goodbye, never the wrap-up again. Over the
wrap-up, a request to go somewhere moves from where the wrap-up found the lesson.

Acceptance: in the lab, `c10-early-example` (TCY's own lines at the first part:
the question at the opening, "Could you please explain the example of the repeat
sentence on the whiteboard?", "Okay. another one.") passes its `stays` probes: no turn is
a recap or the end offer and the lesson is not finished; `steering` passes its `ends`
probes (a stop inside a task and a stop over the wrap-up: nothing asked after, the lesson
ended). Live: say "Okay. another one." after an example at the first part and verify
`intent=example` and no `recap_reason` in the brain log; say "next" on the last part and
verify `end_offer`, then "let's wrap up" and `recap_reason via=offer`; say "end the
session" mid-lesson and verify `recap_reason via=learner_stop`, then "stop" over the
wrap-up and verify the goodbye with no second `recap_reason`, and zero `asked_after_stop`
lines in the session.

## Shared interruption and evidence criteria

An accepted assessment is frozen once before expression and spends its attempt once its
feedback has been heard. Complete caption receipts and completed playout establish
delivered assistance and supplied answers. Words spoken over feedback nobody heard are
read with the answer: more of it, and the whole is assessed again, never judged lower; a
question or an aside of the learner's own, and the accepted decision stands, is expressed
again with their words answered first, and counts once heard. Interrupting an unheard
correction cannot mark the answer shown. Recovery expresses the owed action without reassessment.

Model output separates teaching from congratulation into labelled channels. Plain
feedback on what one part of the answer does is teaching; congratulation and calling the
answer, or any part of it, right are praise. Code gates the praise channel; it does not infer the
semantics of arbitrary phrases. Silent markers are kept between spans. When praise is
forbidden, malformed output receives bounded expression repair with usage accounted
for, without another grading call, and the last permitted attempt is read leniently.
When praise is permitted, unlabelled words are speech. A partial response finishes
playout before its continuation uses the actual heard text. The shared repair budget
survives pause/resume. A turn with no permitted speech after every attempt is settled
as unheard and the learner is asked to say it again; the lesson continues. While the
lesson is ending (a stop read, or the wrap-up owed or being given) the wrap-up or the
goodbye follows instead. Semantic
mislabelling and semantic grading accuracy remain independent evaluation
responsibilities.

The engineering suites prove deterministic mechanisms under their fixtures. A TCY
acceptance run additionally requires the real PDF, microphone, providers, audible
speech, visible board and session record. Skipped integration tests and synthetic
audio are not live learner acceptance.

## Outstanding acceptance gaps

Provider acceptance requires resolution of these observed semantic cases:

- A criterion that asks for more than its question did (a comparison, the other case)
  can mark an adequate answer partial. The compiler writes criteria only for what the
  question asks, and the assessor reads every criterion against the question before it
  partitions them; both are prompt rules that need provider evaluation on real PDFs. The
  accepted model verdict is preserved; code does not silently turn it into correct.
- An unobserved duration criterion can appear in missing criteria when no elapsed-time
  measurement was supplied. Transcript-only assessment must not imply acoustic or timing
  evidence.
- The renderer can place congratulation inside `speech`, which bypasses the semantic
  intent of the gated `praise` channel. Protocol conformance alone does not establish
  that praise is correctly classified.

Real learner acceptance also needs observed spoken follow-ups, barge-in, resumed
delivery and visible mouth/ink/audio synchronisation on the final worker build. A
successful greeting and an empty learner transcript do not establish those checks.

Open beyond these six criteria:

- How the opening feels with a fresh learner, and whether the first teaching turn still
  repeats any of the greeting, needs a live session on a recompiled plan.
- TCY's items 7 to 12 (the whiteboard, visuals and voice synchronisation) are not
  covered by these criteria. A turn that answers the learner now puts up the next step's
  passages and pictures before it is spoken; how closely ink and voice keep time is
  measured only in a live session (`scripts/ink-sync-measure.py`).

## Implementation and regression evidence

- Points 1, 4 and 6: the opening and objective instructions in
  [`compiler.py`](../../workers/agent/src/tutor_agent/lesson/compiler.py) and the
  diagnostic cards in [`prompts.py`](../../workers/agent/src/tutor_agent/lesson/prompts.py).
  [`test_lesson_compiler_pedagogy.py`](../../workers/agent/tests/test_lesson_compiler_pedagogy.py)
  follows the document objective through the compiler and private assessor card;
  [`test_personal_followup.py`](../../workers/agent/tests/test_personal_followup.py)
  covers diagnostic continuation, sources withheld until teaching, the greeting quoted
  on the first answer's card and the learner's own words carried to later cards.
- Points 2 and 3: the separate conversational question, saved destination and caption
  receipts in [`engine.py`](../../workers/agent/src/tutor_agent/lesson/engine.py) and
  [`live.py`](../../workers/agent/src/tutor_agent/lesson/live.py).
  [`test_personal_followup.py`](../../workers/agent/tests/test_personal_followup.py) and
  [`test_caption_feedback_receipts.py`](../../workers/agent/tests/test_caption_feedback_receipts.py)
  cover interrupted, recovered and queued delivery, and repetition without an automatic
  board copy; a paraphrased follow-up receipt, and a follow-up inside a hint returning to
  the open question, are covered there and in
  [`test_speech_markers.py`](../../workers/agent/tests/test_speech_markers.py). Browser character, lip-sync and voice-level suites cover the shared audio
  animation mechanism; a live observation is required for the reported symptom.
- Point 5: the practice decision in `engine.py` and its expression card in `prompts.py`;
  [`test_task_grading.py`](../../workers/agent/tests/test_task_grading.py) covers another
  attempt, a different next skill and the learner's explicit choice to move on.
- Interruption and evidence findings: accepted attempts, help and answers have separate
  receipts in `engine.py` and
  [`pedagogy/`](../../workers/agent/src/tutor_agent/lesson/pedagogy/__init__.py).
  [`test_assessment_delivery.py`](../../workers/agent/tests/test_assessment_delivery.py)
  covers task, engagement and check stages, zero-audio correction and snapshot recovery.
- Praise and expression recovery: [`expression.py`](../../workers/agent/src/tutor_agent/expression.py)
  and [`livekit_session.py`](../../workers/agent/src/tutor_agent/livekit_session.py);
  [`test_expression.py`](../../workers/agent/tests/test_expression.py),
  [`test_expression_recovery.py`](../../workers/agent/tests/test_expression_recovery.py) and
  [`test_lesson_assessment_adapter.py`](../../workers/agent/tests/test_lesson_assessment_adapter.py)
  cover syntax, silent markers between spans (replayed from real provider output),
  forbidden praise, bounded repair, the lenient last attempt, feedback that never waits
  for its checkpoint write, and the single accepted grade.
  [`test_academic_response.py`](../../eval/tutor_lab/tests/test_academic_response.py)
  verifies the same boundary and usage accounting in the lab.
- Source headings, speech attribution and article rows:
  [`test_lesson_compiler_headings.py`](../../workers/agent/tests/test_lesson_compiler_headings.py),
  [`test_board_ledger.py`](../../workers/agent/tests/test_board_ledger.py) and
  [`test_board_lines_said.py`](../../workers/agent/tests/test_board_lines_said.py)
  exercise final paragraph ownership and stacked headings (a page label over the
  title), asynchronous marker identity and literal spoken function words respectively.
