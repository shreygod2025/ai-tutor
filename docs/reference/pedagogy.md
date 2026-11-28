# Academic policy

The Lesson Engine (`lesson/engine.py`) controls where the learner is: which learning
target, and the target's stage, chunk and open check. The Pedagogical Engine
(`lesson/pedagogy/`, below) decides how the target is taught from the learner's evidence.
The model expresses the one move it is given. All three run in the existing worker; the
voice remains under LiveKit `AgentSession`. Shared policy names and versions live in
`packages/contracts/limits.json` under `lesson.pedagogy`.

The compiled Blueprint v3 holds, for each target, its capability and evidence, its
`focus`, its teaching chunks and its checks. A chunk is one idea a tutor teaches before
the learner does something: its points in plain words with their board notes, a second
angle, the slice of the document they rest on (`material`), and real instances of the
idea as examples. A chunk taught in depth has a check intent: what a check must verify,
in one sentence, with observable criteria that cite the blocks making them right, and the
instance it is built on (`uses`: its practice case's id or one an earlier check put up,
`learner`, or none). Every chunk is taught first and its check asked after its teaching,
on its case when it has one; only a check the document expressly sets to be tried first
opens on its case before any teaching (below). The target has one
target check of the same shape for the whole capability, the document's own questions
word for word with the document's keys, the wrong ideas it invites (`misconceptions`),
and the document's tasks. The plan holds no question, frame or hint the compiler wrote: a
check is written live by the tutor, in the turn that asks it, from its intent, its
criteria, its material and the learner's last words. `meaning` checks the intended idea;
`form` checks the target language construction itself; `performance` checks observable
transcript content. A text transcript cannot establish pronunciation or intonation. A
document question whose key the document does not give is asked and acknowledged, never
graded (`question_graded`); code never supplies a key.

For each answer to an open check (a chunk's check, the target check, or the document's
question with a key), `response.assessment_request` creates a private assessment card
(`pedagogy.assessment_card`): the question as the learner heard it, the check's criteria by id,
its material and the instance it is built on, or for the document's question its key;
the target's capability as the objective, its focus and its misconceptions by id; and the
criteria still open elsewhere in the lesson (`openCriteria`). A check written live has no
written answer: the card tells the assessor to judge it against its criteria and its
material. The model returns JSON with a verdict, reason, the met and missing criteria by
id, misconception, learner intent, a quote of the learner's words, `learnerQuestion` (a
question they asked in the same words as their answer, which the selected feedback card
answers first, `THEY ALSO ASKED`) and `credits` (below). `pedagogy.assess_result` accepts
that reading: it holds only that the JSON parses, that the verdict and the intent are
allowed names, that a graded question has a key (a check written live has its criteria
and material for one), that a named destination is in the plan, that each credit names an open criterion and quotes the learner's own
words, and that the criteria met and missing are the card's. A criterion the reply names
that is not on the card is dropped, so an answer meets or misses nothing of another check;
a reply whose every criterion is one of `openCriteria` judged those checks, not this one,
and is uncertain. A reply it cannot read is uncertain and earns no praise or attempt; the
check stays open. Where the reply strays from the card's shape the stray is logged as an
`assess_deviation` brain event. A verdict in the allowed set does not prove semantic correctness: the
assessor's accuracy remains a tutor-lab and human review responsibility. The private card
carries the shared intent definitions and a bounded map of the lesson's targets and tasks
by id; `navigationTarget` is carried separately from the intent, and one the plan does
not have is dropped and logged.

What earlier answers on the same check met stays met. The check's record keeps the
criteria its current asking's answers met (`CheckRecord.met`) and those its earlier askings
met (`earlier`); the card lists them as `metBefore` (a retrieval's, its own asking's only),
so the answer to a narrower follow-up (the check put again in fresh words) is read for
what it was asked, and `assessment.with_met_before` counts them as met: none is missing,
and a reading short only of them is right (`Assessment.carried`; an answer that shows a
wrong idea or meets nothing itself keeps its verdict). A right answer that leans on what an
earlier asking met is assisted, never unaided, so mastery still needs one asking answered
whole without help.

`response.accept_assessment` applies the reading's credits on the turn lane
(`engine.credit`), then meets a request to hear the last words again (replay), a feeling
(`feeling_card`: met and asked about, nothing graded), presence (a hello, a filler or a
fragment while the check is open: a scripted line in the room, the check still on the
board, nothing graded) and a request to move (one sentence of agreement); anything else
is an answer, and `LessonEngine.respond` asks `TeachingPolicy.next_move` with
`Evidence.answer`. The policy's move carries the response (advance; a miss met once by its
class, an answer in the right direction completed, any other set right and its idea taught,
one off the point put again once in fresh words; a clarification; or an acknowledgement
of a check asked before teaching) with its decision and praise flag, and the move after it,
which the same turn expresses (`respond_card`). The decision is frozen before speech and
checkpointed; the attempt counts, and the target's state moves to where the policy put
it, only once the feedback is heard (`count_accepted`). The whole answer is assessed:
every word said to the open check since it opened, until its feedback is heard
(`answer.OpenAnswer`). Words that arrive before the feedback is heard are read with the
answer while the decision is held (`_on_learner`), and the private assessor's intent says
what they were: more of the answer, and the whole is assessed, never judged lower than
its first part; a question, an aside or a greeting of their own, and the decision stands
with the move the policy chose, expressed again with their words answered first, and
counts once heard (`keep_held`); a request to move, and the decision counts at once and
the lesson moves (`count_held`). A greeting or a check that the tutor is there (intent
`presence`) or a fragment (`more`) while a question of the tutor's is open (the lesson's,
the greeting's, or one it asked them about themselves) takes the presence path
(`PRESENCE_INTENTS`, `presence_open`): a short scripted line back, nothing graded, the
question still open. A remark (`chat`) is a `clarify` that spends nothing: the speaking
model replies to it in a sentence and the question stays open. The speaking model cannot
replace the assessment or choose another move; its output still passes the voice, board,
fidelity and praise guards.

A task attempt (ADR-048, [tasks.md](tasks.md)) goes through the same assessment path: one
private call, the model's verdict, and inside the task the task runner's move
(`choose_action`: a right attempt advances; any other is met once with what was good,
what to fix and the document's answer at the task's reveal moment, and the attempt closes;
another go is the learner's choice). The document's worked example is demonstrated, never
attempted, unless the document sets it to be tried first. The card carries what was asked, what the
document says counts, the stimulus the tutor holds and the learner's words, plus `good`
and `fix`. The key, transcript, model response and accepted forms stay off the board and
out of speech until the attempt closes (`task_hidden_secrets`, `live._withholds`). When
the task is over, its outcome as its own attempts left it (independent, assisted, shown or
answered) goes back to the policy as `Evidence.task` (`LessonEngine._task_next`), and the
target goes on from there.

`LearningEvidence` records each question separately for the session record: attempts,
accepted and missing criteria (criteria met across attempts on one check accumulate),
misconception, response quote, assistance and result. Delivered support prevents
independent success; help and answer disclosure are delivery events (silent `supported`
and `answered` markers on the caption timeline), and an unheard correction remains owed.
Checkpoint recovery restores this evidence and every target's state; an old checkpoint
cannot manufacture it. The evidence is session-local, not a permanent ability label, CEFR
level or acoustic score; the learner record (below) keeps target states only behind its
flag.

Personal diagnostics have their own conversational question (`listening_question`): the
model places a silent `[[followup: question]]` marker after the question it asked, the
receipt counts once spoken words precede it, and the answer is met and used to make
teaching relevant, never graded. What the learner says about themselves is kept in their
words (the first and the latest) and carried on later cards; a difficulty they name is
kept for the target the model reads it is about (`[[need: id]]`). The first answer's card
quotes the whole greeting they heard and starts the lesson: their answer met, what today
covers in a sentence or two (the gist and the parts), then the first step. It offers no
personal question, and a receipt written on it anyway is refused (`followup_refused`).

Model expression uses one labelled span per sentence: `speech` for teaching, neutral
acknowledgement, questions and plain feedback on what one part of the answer does,
`praise` for congratulation and any sentence that calls the answer, or any part of it, right
(a part they got is named by what it does). Code gates
the praise channel with the decision's flag (`praise.compute_praise_allowed`); unlabelled
or malformed expression is repaired within `LIMITS.lesson.expressionProtocolRepairs`
without reassessment. A turn with no permitted speech after every attempt is settled as
unheard and the accepted action stays owed.

Verification uses the same assessment/action/expression boundary in `eval/tutor_lab`.
Offline deterministic tests check transitions, credits, assistance, recovery, malformed
assessment and academic gates; provider runs measure semantic feedback and source
fidelity; live rooms establish audio timing, barge-in and learner acceptance. Serial
assessment and expression add latency; engineering tests do not establish the voice SLO.

## Evidence from any turn: credits

A credit (`assessment.Credit`) is evidence for one criterion of a chunk's check or of a
target check, from anything the learner said: `criterion_id`, `quote` (their own words,
verbatim), `turn_id` and `kind` (`LIMITS.lesson.pedagogy.credits.kinds`). `shown`: they
used the idea correctly in content. `claimed`: they said they know or do it. A quote that
is not in the words the learner said in that turn is dropped (`read_credits`): that is a
check on the quote, never a reading of what it means.

| Learner turn | Who reads it |
|---|---|
| An answer to an open check, the document's question or a task | The private assessment: `credits` over `openCriteria` beside its verdict, no extra call |
| The opening answer (the `place` beat) | A private reading before the place turn is spoken (`LessonEngine.place_reading`, `place_reading_card`, through `_assessed_lesson_response`): the whole targets they say they know (`claims`) and credits over every target's criteria |
| Any other content turn in a lesson stage (a reply, an aside, a remark, an answer to an ungraded question, a request to see the material) | The evidence reader (`response.evidence_request`, `evidence_card`), a private call started beside the expression once the turn's INTENT line is read, off the turn lane; its credits (`response.accept_credits`) are applied on the turn lane in turn order (`engine.credit`) and never hold the turn |

The criteria open to credit are those of the current target's undecided chunks and of
its target check, and those of the next `credits.lookaheadTargets` targets
(`TeachingPolicy.open_criteria`); the opening reading sees every target's. The evidence
reader reads nothing a private assessment or the opening's reading already read, nothing
inside a task, at the opening, the end offer or the recap, no presence, no request to hear
the words again and no request to move (`LiveLesson.reads_evidence`), and nothing when no
criterion is open. A credit is idempotent: a
criterion already met changes nothing. A credit for a target already closed is kept as
evidence and moves nothing.

What a credit does (`TeachingPolicy.credit`):

- `shown` marks the criterion met. A chunk whose every criterion is met before its
  teaching began is `credited` and is not taught; the next teaching card says what they
  showed (`THEY ALREADY SHOWED`), to build on it, never to teach it as new.
- `claimed` makes its chunk check-first, and the target too when the criterion is its
  target check's.
- Neither makes a target mastered: mastery needs an unaided correct answer to the
  deciding check.

## The Pedagogical Engine

The Lesson Engine decides which learning target comes next and where the learner is; the
Pedagogical Engine (`workers/agent/src/tutor_agent/lesson/pedagogy/`) decides how that
target is taught from policy and the learner's evidence; the model expresses the move it
is given. It reads Blueprint v3 targets through the views in `pedagogy/target.py`
(`TargetView`, `ChunkView`, `CheckView`, `CriterionView`). Every policy is a pure
function: no I/O, no model call, no reading of the learner's words; the assessor's
structured reading and the credits are the only evidence. Its numbers and names are
`LIMITS.lesson.pedagogy` (`config.PolicyConfig.from_limits`), versioned by
`policyVersion`. `LessonEngine` calls it at every event that teaches the learner
something and stores the state each move returns.

### Interface

```python
TeachingPolicy(config).next_move(target, state, evidence, clock, prefs) -> Move
TeachingPolicy(config).credit(target, state, credits) -> TargetState
TeachingPolicy(config).open_criteria(targets, states, current, opening=) -> tuple[OpenCriterion, ...]
SessionPolicy(config).next_target(targets, states, clock, prefs) -> Pick
```

- `Move`: `stage` and `check_id` (where the target is after the move: the check now open
  for an answer, or None), `action` (a response to an answer from `actions`, or a delivery
  from `deliveries`: `explain` a chunk, show an `example`, a chunk's `guide`d go, `ask`,
  `close`), `card_inputs`
  (the approved text and ids the card is built from: for a live check its intent, kind,
  criteria, `uses`, material, the instance, `retry`, `retrieval_of` and `purpose`; for the
  document's question its words; never a key except the answer a `complete` or `correct`
  move shows, with `remedy`, what it teaches from: the chunk's points, its second angle and
  the misconception; `next` is the move that follows a response in the same turn),
  `decision` (the `TeachingDecision` for an answer, its praise flag from the code-owned
  gate), `ref` (a delivery's receipt name; a guided go's is its chunk's id and `:go`),
  `rung` (the help moves given on the check's current asking, 0 before a miss) and `state`
  (the target's next state, which the engine stores).
- `Evidence`: `delivered(ref)`, `answer(check_id, assessment)`, `credits(credits)`,
  `task(task_id, result)`, `move_on()` (the target put aside), `skip()` (the check on the
  floor skipped), `teach_first()`, `quiz()`; None puts the current
  move again unchanged (after a resume). An answer to a check that is not open is refused.
- `TargetState`: `status`, `stage`, the chunk it is at (`chunk_id`), the open `check_id`,
  the `pending` delivery, `delivered` (delivery), `chunks` (a `ChunkRecord` each: status,
  the criteria of its check met so far, the credits read for them, attempts, rung,
  result), `checks` (a `CheckRecord` each: the check as asked, its question as heard, its
  askings, attempts, help and misses on the current asking, best result), the target
  check's own `met` criteria and `credits`, `remediation` spent, `confirmations`,
  `flags`, `retrievals`, `decided_by`, `started_at` and `closed_at`. Delivery, evidence
  and mastery are separate fields. `TargetStates.to_json` and `from_json` checkpoint
  every target under `policyVersion`; another version restores nothing, and a state that
  claims mastery without an unaided correct answer to its deciding check is refused. A
  lesson checkpoint whose target states cannot all be restored (another policy version,
  an invalid state, the current target's state missing) is refused
  (`LessonEngine._restore` raises), and the lesson starts afresh: a cursor on a check its
  target no longer has open would fail every answer.
- `Clock(elapsed, stop)` in session seconds; `Prefs(claimed_known, mastered,
  teach_first)`.
- `Pick`: the next `target_id` and `mode` (`teach`, `retrieve`, `end`), the
  `SessionPlan`, and the `states` the choice changed.

### Teaching policy (`teaching.py`)

A target runs `entry`, `chunks`, `practice` and `mastery` and is `done`
(`LIMITS.lesson.pedagogy.stages`); `retrieval` is an earlier target asked again later.
The first move carries the target's `bridge`.

- Entry: a target opens on its teaching, never on a guess. Its target check is asked first
  only when `entryCheck` allows it and the learner has not asked to be taught first:
  `when_shown` (the default), only when the learner has already shown they may know the
  target (they claimed it, in their opening answer or by a credit of kind claimed on its
  target check; every criterion of its target check was credited shown; or every target
  it `needs` is mastered); `when_claimed`, only when they claimed it; `when_item`,
  whenever the target has a target check; `off`. The instance the check is built on goes
  up first. Right with no help: the target is flagged `expert`, and its chunks are passed
  over (expertise reversal) for practice and mastery. Anything else is acknowledged
  without correction and the chunks are taught. A check asked before teaching never
  remediates and is never mastery evidence; the criteria it met are kept.
- Chunks, in order, each taught first (TCY #4):
  - every criterion of its check credited shown: the chunk is `credited` and not taught;
    nothing is said of it;
  - **teach** (`explain`: its points, with what they already showed named, and its
    examples, up and talked through with them), then **check** (`ask`: its check written
    live; on its case when it works on one, the case up raw after the teaching, `example`),
    or the document's question that checks it (`checkedBy`);
  - only a check the document expressly sets to be tried before it is taught (the plan's
    `try_first` on the check or its practice case, read by `pedagogy.target.tried_first`)
    opens on its case: **case first**, the case up raw and the check asked on it before
    any teaching (`ask`, purpose `check_first`, why `case`). A plan with no such mark
    teaches every chunk first;
  - some criteria met, or a claim, or the whole target claimed with no target check asked
    of it: **check first** the same way (why `shown` or `claimed`);
  - a check asked first, right with no help: the chunk is `passed` and never taught.
    Anything else is met by a response that **teaches the chunk from their answer**
    (`card_inputs["teach"]`: its points, notes and examples). The response confirms what
    they found and teaches the points they did not reach; the chunk is `shown` with that
    teaching and the lesson goes on; the check is never asked again;
  - a chunk taught in depth that nothing asks on (no check of its own, no document
    question that checks it or is asked right after it) is followed by its **guided go**
    (`guide`, `ChecksPolicy.guides`): the tutor works through it with the learner, who
    finishes its example or reacts to it. Never graded, never counted toward mastery,
    never a quiz or a yes or no. The engine folds it into the teaching turn, which ends on
    it (`prompts.TRY_IT`); their words are met in a guided-go reply
    (`LessonEngine._try_reply`, `prompts.guide_reply_card`, the floor's kind `TRY`), and the
    guided go is received once that is heard, so the next chunk is taught in a floor of its
    own;
  - a chunk nothing checks none of whose blocks lies in a section taught in depth (it
    rests on brief, reference or practice sections) is said in passing with whatever
    follows it, and asks nothing, no guided go either (`Chunk.said_in_passing`). Its
    sections decide, never whether it has a check.
  The document's questions placed on a chunk follow its check. Each delivery waits for
  its receipt; a late or repeated receipt changes nothing. The engine says the moves the
  policy puts straight after one another in one turn (`LessonEngine._fold`): any brief
  chunks, at most one chunk taught whole, the case a check works on, and the asking the
  turn ends on. A chunk taught whole that nothing asks on ends its turn on its guided
  go; a case asked before any teaching of its idea comes after brief chunks only. A response teaches no chunk whole after it: it goes on only to an asking
  (the next case and its check, the document's question, the target check, a task's
  hand-off), else the next turn teaches. So no floor holds more than one teaching move.
  This is the engine's move sequence, not a quota: nothing counts words or turns.
- Practice: the document's practice questions, then its tasks, in plan order. A task is
  run by the task runner, whose outcome comes back as `Evidence.task`.
- Mastery: the document's mastery questions, then the target check. The deciding check
  (`ChecksPolicy.deciding`: the target check, else the last of the document's mastery
  questions that has a key, else the last task) decides the target. A right answer with
  no help makes it mastered; a right answer with help ends it assisted, flagged `retrieve`,
  and the lesson goes on: its fresh, unaided asking is the retrieval later in the lesson
  (session policy, below). The check is never asked again right after an answer: on the
  one case it has, the answer could only say again what was just said. A target check
  asked before teaching and missed is asked here, now that it was taught.
- A miss on an open check is met once and the lesson goes on (`RemediationPolicy`,
  below); no check is asked again for a better answer. A question or an unreadable answer
  is clarified and spends nothing; an ungraded document question (no key in the document)
  is acknowledged and is never evidence.
- Move on (`Evidence.skip`): with a check open after its teaching (a chunk's check, the
  document's question, a task, the target check at mastery), that check closes `skipped`
  (its chunk too) and the target goes on; it is never asked again, here or as a
  retrieval. A deciding check skipped ends the target `skipped`, flagged `moved_on`. With
  nothing open, at entry or at retrieval, the target is put aside (`Evidence.move_on`).
- "Quiz me" (`Evidence.quiz`): the check of the chunk the target is at is asked now,
  before whatever of that chunk was still to be taught or shown; a brief chunk being said
  in passing stands for the chunk it leads to. Not yet taught, it is asked as a check
  first; taught, a miss on it is met once as any. Past the
  chunks, the next asking from where the target is. With nothing to ask there, the engine
  looks for the practice elsewhere.
- Teach first (`Evidence.teach_first`): a check open before its teaching (the target check
  at entry, a chunk's check asked first) is set aside unanswered, and nothing is checked
  before it is taught from then on.

### Checks policy (`checks.py`)

Nothing here writes a question. A chunk's check is its check intent, which the tutor turns
into one question in the turn that asks it; the document's own questions are asked word
for word; its tasks are run by the task engine (ADR-048). What is asked, in order: in the
chunks, a chunk's check right after its teaching (before it only when the document sets
it to be tried first), or the document's question that checks it, then the document's
questions placed on the chunk (`stage` `chunk`); a chunk taught in depth that nothing asks
on has its guided go instead (`guides`), never graded;
at practice, the document's practice questions (and one placed on a chunk the target does
not teach), then its tasks; at mastery, the document's mastery questions, then the target
check. A check is not a recall question: its kind (`LIMITS.enums.checkKind`) has the
learner use the idea, on the instance it names or on their own words.

### Assessment policy (`assessment.py`)

The private card judges the check actually asked, against its own criteria and material
(a check written live) or the document's key (the document's question), with the target's
capability as the objective and its `focus`: `meaning` judges the idea (incidental grammar
is not failure), `form` the target form, `performance` observable transcript content.
Under every focus the card judges only the words, never pronunciation, stress, intonation,
fluency or pace, without telling the assessor what a transcript cannot do (TCY D5). The
card lists the target's misconceptions by id; the assessor names a listed one by its id
and gives a reason (`demonstrated`, `missing`, `misconception`, `form`, `off_topic`,
`non_answer`), and for a meaning-focused answer with an incidental slip, `formSlip`: the
learner's sentence with only that slip corrected. A `formSlip` under another focus is
dropped and logged. `metCriteria` and `missingCriteria` name criteria of the open check by
id. An answer is judged by what it means, never its wording: where the document's key is an
open answer (a reason, a description, a sentence of their own) it holds what a right
answer means, so the same thing said in other words is right, and so is a valid answer the
key did not list when it does what the question asks and the material supports it; where
the answer is fixed (a letter, an option, a single word, a number, an order, a gap's word)
only the key or one of `accept` is right. A task item is assessed on its task's card
(ADR-048).

### Feedback policy (`feedback.py`)

`FeedbackPolicy.settle` gives clarify, acknowledge or advance; only a correct answer can
earn praise, through `praise.compute_praise_allowed`. A correct meaning-focused answer
with a `formSlip` carries it as a recast, said once. A shown answer (`correct`) is
recorded as supported learning, never independent success, and so is a completed one
(`complete`, recorded assisted). `choose_action` is the task runner's contract inside a
task on the same decisions: a right attempt advances, any other is `correct`, once.

### Remediation policy (`remediation.py`): a miss, met once

A miss on a check asked after its teaching (a chunk's check, the target check at mastery,
the document's question, a retrieval) is met once and the lesson goes on: no check is
asked again for a better answer (TCY #7, #8; owner, 12 Nov 2026). A first try asked before
teaching (the document's try-first, a claim) is met by the response that teaches from it.
A miss is classified from the assessor's reading, never from the learner's words:

| Miss | When | Response (`RESPONSE`) |
|---|---|---|
| `partial` | verdict partial: the right direction, short of it | `complete`: the part they got confirmed plainly, named as the part it is (`PART_ONLY`), then what it still needed given ("and also ...", `COMPLETE_IT`); the check closes `assisted` |
| `misconception` | the assessor names one of the target's misconceptions, or any other wrong answer | `correct`: set right kindly, the wrong idea against the material that settles it, then the idea taught from the chunk (its points, `THE IDEA`), its second angle and the document's answer (`CORRECT_IT`); the check closes `shown` |
| `form` | reason `form` on a form-focused target | `correct`: their sentence said back once in the right form and the rule from the material, never "say it again" (`FORM_IT`); `shown` |
| `blank` | intent `dont_know` or reason `non_answer` | `correct`: taught, never corrected, nothing called wrong (`TEACH_IT`); `shown` |
| `off_topic` | reason `off_topic` | `rephrase`: the check once in fresh words (it may have been misheard), which spends nothing and is no help; a second answer off the point on the same asking is met as a blank |

The response's card (`respond_card`) carries what it teaches from (`card_inputs["remedy"]`:
the chunk's points, its `altAngle`, the misconception with its cites) and the answer
(`card_inputs["answer"]`: the document's key, or the check's criteria and material). The
move after it goes on in the same turn (`next`). No response offers a frame or a half-built
start, and none counts toward mastery: a completed or corrected check is `assisted` or
`shown`, the target's unaided chance is its retrieval later, and `praiseAllowed` is false.

### Mastery policy (`mastery.py`)

| Status | Meaning |
|---|---|
| `unseen` | not started |
| `in_progress` | being taught |
| `mastered` | an unaided correct answer to its deciding check; never from an assisted or shown answer, never from a credit, and never from a chunk's check |
| `assisted` | the deciding check answered right only with help, or its answer in the right direction completed; flagged `retrieve` |
| `shown` | the deciding check's answer was shown and taught after a miss; flagged `retrieve` |
| `taught` | nothing decides it: a target of a brief or reference section, which asks nothing by design, or one whose only questions were asked ungraded. Not asked again as retrieval; the recap lists it with neither the strong nor the revisit targets |
| `skipped` | left without its deciding check only because the learner moved on (`moved_on`: the target put aside, or its deciding check skipped; a `mastered` or `assisted` already decided stands, never asked again) or a short session carried it over (`carried_over`) |

A chunk's own result (`LIMITS.lesson.pedagogy.chunkStatuses`: `passed`, `assisted`,
`shown`, `credited`, `skipped`) is evidence and a flag; it never decides the target. No
status blocks the targets that list it in `needs`: `mastered`, `assisted`, `shown` and
`taught` satisfy them, and a skip never blocks either. A weak learner whose every answer
misses still reaches every target.

### Session policy (`session.py`)

- A target already started is finished first.
- Short session: what each target has left is estimated from `moveSeconds` (`explain`
  per chunk still to teach, `example` per instance still to show, `chunk` per asking still
  to come, a guided go among them). When the targets do not all fit before
  `lesson.pace.recapReserveSeconds`,
  fewer are taught fully: core targets in lesson order while they fit and their needs are
  taught, then optional ones; the rest are carried over with their state, flagged
  `carried_over` when the lesson ends.
- Retrieval: an earlier target whose status is in `retrieval.statuses` (assisted, shown,
  mastered, in that priority) is asked its target check again, written live in a new way
  on a different case, once `spacingTargets` later targets have ended after it, at most
  `perTarget` times, and only when the plan has room for it. A target with no target
  check, or one the learner moved on from, is not asked again. A miss on it is met once as
  any miss is; it records its result in `retrievals` and never lowers the status; an
  unaided correct answer makes the target mastered.
- Planned pace (`SessionPolicy.planned_seconds`, `LessonEngine.behind_pace`): a lesson is
  planned for `lesson.pace.baseMinutes`, or for the whole plan's estimate with the recap's
  time when the document needs more. While the time gone and the teaching still to come
  would run past it, the lesson is behind its pace and every card tightens it (`PACE`:
  each part to its core idea, its notes and its question, an optional part in a sentence,
  no warm-up question). The learner is never asked about time; the wrap-up comes when the
  content is done, or at the safety stop.

### The learner record

`LIMITS.lesson.pedagogy.learnerRecord` is false by default, pending a privacy review and
the scope change. While it is true, the session-end record carries the lesson's target
states (`TargetStates` JSON, with the `planId` of the compiled plan they were taught
from) and the learner's preferences under the lesson plan id, and the web app merges them
into `learner_profile` (one row per learner of a tenant,
`migrations/0016_learner_profile.sql`). The next session of that learner and lesson reads
them with its launch from the session context; a lesson that starts fresh, not from a
checkpoint, carries in through `LessonEngine.carry_in` each target of this plan that is not
done and is unseen, in progress or carried over, with the previous session's clock reset,
and logs `carried_in`. Target ids (`t1`) belong to one compiled plan: states kept under
another plan (the lesson was planned again) carry in nothing. While it is false nothing is
written or read. The record is erased with the learner's data and by the retention sweep
([privacy.md](../operations/privacy.md)).
