# Tasks: what a document sets the learner to do

A lesson PDF teaches, and then it sets tasks: describe this image in 40 seconds, read this
passage aloud, listen and fill the gaps, choose the summary, reorder the paragraphs, write
the essay. A **Task** is that thing, first-class in the lesson plan (ADR-048), compiled
from the document as the document frames it and run by the engine in beats of its own.
A Task is never a chunk's check and never a target check: the tutor writes those live,
and a task is the document's own, run as it is set. [task-catalogue.md](task-catalogue.md) is the survey
of TCY's 24 lesson PDFs this contract is drawn from.

## The record

A learning target's `tasks` hold the tasks it runs, in the document's order, each
asked at the target's practice stage, after its chunks and the document's practice
questions; its outcome goes back to the policy as `Evidence.task`. `Task` (in
`lesson/blueprint.py`; its enums in `LIMITS.enums.task*`; its numbers in
`LIMITS.lesson.tasks`):

| Field | What it is |
|---|---|
| `kind` | one of `read_aloud`, `reproduce`, `short_answer`, `speak_about`, `write_text`, `find_in_text`, `fill_blanks`, `select_one`, `select_many`, `reorder` |
| `role` | `worked` (a worked example: demonstrated, its stimulus up first and its model response walked through with why it works, never attempted unless the document sets it to be tried first, `try_first`) or `practice` |
| `heading` | the task's heading as the document writes it, with its number and a subtitle after a colon or a spaced dash ("Practice Task 1", "Worked Example 2 - Process Diagram", "Practice 2 - Map") |
| `instruction` | the instruction sentence word for word; the tutor asks it exactly so |
| `board` | the instruction as a teacher jots it on the whiteboard: the action and the clock in key words ("Describe image: prepare 25 s, speak 40 s"), at most `LIMITS.lesson.compile.maxBoardLineWords` words, every number one the document states, nothing of the stimulus, key, transcript or model. Written by the compiler; empty when it wrote none or code cleared one that broke these rules, and the instruction itself is written then |
| `procedure` | the "Tutor:" staging paragraph when the document gives one: it sets the turns and the clock, the instruction is still spoken verbatim |
| `stimulus` | what the task shows or plays: `kind`, the `media` ids, the shown `text` (a passage, a situation), the `hiddenText` the tutor holds (a transcript, a script), shared `options` or reorder boxes, a `wordBox` and its `spares` |
| `items` | the task's sub-items when it has several, each with its own `prompt`, `options`, `key`, `accepted` and `media` |
| `timing` | `prepareSeconds`, `respondSeconds`, `totalMinutes`, `previewSeconds`, `minWords`, `maxWords`, `sentenceLimit` as the document states them; `Task.clock()` fills the kind's defaults from `LIMITS.lesson.tasks.timing` |
| `responseMode` | how the learner answers: `spoken_monologue`, `spoken_short`, `spoken_items`, `typed_text`, `selection`, `ordering`, `blanks` |
| `reveal` | when the worker may show a key, transcript or model: `never`, `after_attempt`, `after_each_item`, `after_answers` |
| `key`, `modelResponse`, `whyItWorks` | the document's key and model answer, worker-side until `reveal` |
| `focus`, `checklist` | "Student Focus" lines and the self-check or feedback list: the rubric the attempt is graded against, never questions |
| `reflection` | the "Review:" question asked, ungraded, after the attempt |
| `feedbackHint`, `scoring` | the document's hint for a miss and its scoring note, as printed |
| `paragraphIds` | the document paragraphs the task was compiled from |

## How each kind runs

`kind` decides how the live session listens for the response and nothing about how it is
graded.

| Kind | Stimulus | Response |
|---|---|---|
| `read_aloud` | passage shown | spoken monologue, within the clock |
| `reproduce` | a recording (or sentence) heard, hidden until reveal | one spoken or typed sentence per item |
| `short_answer` | a spoken question per item | one short spoken answer per item |
| `speak_about` | image shown, or recording with its picture, or a situation voiced | one spoken monologue after preparation |
| `write_text` | passage or recording | typed text within the time |
| `find_in_text` | text on the board | the items found (spoken or typed), with their corrections where asked |
| `fill_blanks` | passage with gaps, options or a word box | one word per gap, one gap at a time |
| `select_one` | options (words, sentences, paragraphs) | one letter, or the option's words |
| `select_many` | options A to F | the letters, or the options' words |
| `reorder` | labelled boxes | an order |

**Graded:** every kind the same way, by the model, against the document's key, accepted
forms, model response, focus and checklist, on the same private assessment card as a
lesson question; never on pronunciation, fluency, stress or pace, and the learner is never
told what a transcript cannot show ([pedagogy.md](pedagogy.md)). The feedback turn talks
about what they said and, for a spoken monologue, its measured timing
([below](#measured-delivery)); it says nothing about how anything sounded, and the verdict
never sees the timing.

The engine runs a task as its own beats: **present** (the stimulus and the instruction
up before the turn; the instruction spoken as written, then what it asks them to do and
how this kind of task works in the tutor's plain words, with no part of the answer and
nothing about what the stimulus shows; how long they have; the hand-over routine is
explained on the session's first task only), **prepare** (silence the tutor does not
fill, for the preparation time, ended by the learner speaking), **perform** (the
learner's whole response, ended by the task's silence rule or its clock, never by the
short-answer turn detector), **grade** (the model's assessment of the attempt, then the
feedback turn: a reaction, what was good, what to fix, and at the reveal the key and the
words they heard written as the tutor says them; when the document has a model response,
the feedback ends instead on one sentence that a model answer comes), **task_model**
(still the grade phase, once the attempt has closed on a model response: the key, the
words they heard and the model response go up whole before the turn, and the tutor walks
through them, lighting each sentence of the model response with `[[highlight: ...]]` as
it reads it as written and saying in one sentence of its own what it does, from the
document's "why it works"; no grading, no praise), then **review** (the reflection
question) and the next task. What follows a closed attempt, its feedback and its model
answer is decided in one place, `LessonEngine._task_closed`: a practice task's last item
offers another go at this kind or moving on, otherwise the next item, the review or the
next task. A worked example is a DEMONSTRATION (`LessonEngine.demonstrates`,
`_task_demo_beat`, `task_demo_card`): its stimulus goes up first, its instruction under it,
then its model response whole, and the tutor says what the task asks (the instruction word
for word) and walks through the model response sentence by sentence with its "why it
works". Nothing is attempted, graded or praised, its outcome is `answered`, and the
practice tasks follow. It is tried first, as a task attempted before its model response is
shown, only when the document sets it so (the plan's `try_first` on the task). Words
spoken over a demonstration or a model answer's walk-through are met in the same beat and
it carries on; they are never an attempt. A request for the practice lands on the part's
first practice task; a task the model names by its id (`sN:<task id>`, listed on every
card that answers the learner) is presented, the worked example demonstrated.

Every task's asset comes first (`LiveLesson.begin`): its heading, then its stimulus (the
picture drawn, the recording's play button offered), then the instruction's board line
(the task's `board` jot, else the instruction) and what code writes under it, then the
tutor speaks. The spoken instruction stays word for word.

Inside a task the learner's words are the attempt until the private assessor reads them;
no code matches a control phrase. Read as `next`, the item or the task is left with
nothing graded and no key shown; read as `again` (they missed the task as it was put), the
tutor's last turn is said once more by code, word for word, and the attempt stays open
with its listening; read as a request for help or the instructions, it is met on the
clarify card, which puts the instruction again as written, spends no attempt and reveals
no key; `stop`, `restart` and `goto` steer as anywhere else, the
move made when the intent is read. After the attempt closed (the choice, the review
question), `quiz` ("another one") is another go at that kind of task: the document's next
task of the same kind, in this part or a later one, else the same task with a fresh window
(`_task_another`). A practice the learner jumped to from the teaching comes back to the
place they left once its tasks are done (`LessonEngine.return_to`), so the parts they
passed are still taught. Leaving the lesson's
last task (`next`, or on at its choice) reaches the end offer, never the wrap-up at once
([teaching](../product/teaching.md#ending-on-request)). Spoken performance,
item callbacks and typed messages are read the same way. The
move after an attempt is the same as for a lesson question, met once (`choose_action`): a
right attempt moves on; a miss or a partial is met with what was good, what to fix and the
document's answer at the task's reveal moment, and the attempt closes. Nothing is asked
again for a better answer (TCY #7). A learner may ask for another attempt at the current
item, with a fresh task window; success after prior feedback is recorded as assisted and
survives recovery. Feedback keeps the
correct work and names a concrete next correction instead of restarting the explanation.

An accepted decision is frozen before expression and counts as an attempt once its
feedback has been heard. Caption delivery receipts record assistance and disclosure without
another attempt. An unheard correction remains owed through recovery. Words that arrive
before the feedback was heard join the attempt, which is assessed again; a retry after it
was heard is a separate answer.
When feedback offers more practice, the next approved task is used only when its kind,
response mode and stimulus kind match. Otherwise the learner retries the approved current
task, with prior delivered feedback retained as assistance. Explicit next moves to the
next task even when its kind differs.

Items are answered one at a time. An `after_answers` reveal requires a closed attempt on
every item; reaching or skipping to the final item does not unlock keys. Shared
transcripts, models and multi-item keys remain withheld until all items have answers. A
reconnect restores the ledger, so the attempt count carries on.

At a task's reveal moment the document's key and transcript are listed on the feedback
card as board items, after the acknowledgement, the good and the fix, and the tutor writes
each as it says it (`response.task_feedback`). A model response is shown first instead:
the feedback beat carries none of the answer (`Beat.answer_follows`), and the
`task_model` beat (`engine._task_model_beat`) puts the key, the transcript and the model
response up whole before its turn (`auto_reveal`, each written over
`LIMITS.canvas.showRevealMs`). Nothing is drawn by code when a turn ends. Before the reveal
they are withheld from board and speech alike, and a closed attempt's answer is not said
before it is drawn: the feedback that promises it may not speak or write it
(`response.task_hidden_secrets(shown=False)`; a dropped sentence is logged `withheld
reason="not on the board yet"`). The task's board form (`Task.board`), or its instruction when it has none,
goes up as the task's question, once per task, labelled as every question on the board is.

A target with tasks teaches its chunks first, each checked live where it is taught in
depth; then its practice: the document's practice questions, then its tasks in order;
then its mastery: the document's mastery questions and its target check. Nothing the
plan teaches gives away what a task holds back: no task's key, transcript or model
response is in a point, a second angle, an example, a check intent, a criterion or a
chunk's material (`blueprint.leaks`, rule V12), and no example cites a practice task's
blocks, so a practice task's stimulus is never shown before its task; a worked
example's picture may be a chunk's instance of the method it demonstrates. When the
policy's next move is a task, the turn before it says in a few words that it is time
to try it and stops; code puts the task, with no question of the tutor's own between.

Whether an attempt could be read is the model's reading, as it is for a lesson question:
a question before the attempt is answered and the task put again; a lone letter the
model could not tell from its sound-alike is asked to confirm, once, by the option's
words, and the next hearing is whatever the model reads it as. No attempt is spent on a
clarification. Options the learner rules out the way the documents teach ("I reject A
because…") are the model's to read as rejections, never their choice; code holds no
letter list and no rejection grammar.

The live session takes its turn-taking from the task (`LIMITS.lesson.tasks.taskTurns`):
a monologue ends after `monologueSilenceSeconds` of silence or at the respond time plus
`monologueGraceSeconds`; a preparation window is silence the tutor does not fill, ended by
the learner's words or the task's clock; items are taken one at a time with
`itemPauseSeconds` between.

### Measured delivery

A spoken monologue is timed by the same voice events that end it. `TaskListener` records
each voice segment's start and end and when each transcript landed, in the task's own
seconds (a pause or a recording playing taken out). A voice that began over the tutor's
last words counts from the window's opening; speech that ended a preparation window opens
the attempt with its own timing (`carry_voice`). When the attempt ends,
`TaskListener.delivery` hands the timeline to `lesson/delivery.measure`: a transcript
carries the segments that ended before it landed, and a segment no transcript followed
(a cough, a chair) is left out unless the clock ended the attempt while they spoke. The
`Delivery` it returns rides the grade beat (`Beat.delivery`) to the feedback card
(`response.task_feedback`), where `Delivery.facts` gives it as MEASURED, in whole seconds:
`spokeSeconds` (first voice to last), `allowedSeconds` (the task's respond time),
`ended` (they stopped, or the time ran out), and only at
`taskTurns.longPauseSeconds` or more `startSeconds` (the window opening to the first voice)
and `longestPauseSeconds` with `pauseAfter`, the transcript that landed inside that pause.
The tutor uses at most one of these facts, said as "about", and only when it serves the
one fix: room left for another point, a long pause and where it came, a late start, the
time running out. The private assessment card and the verdict never see them, and a
clarification or a request to move gets none. A typed response, an item's answer and an
attempt whose words a restarted worker carried over have no measured record; their
feedback card says no measured duration is provided. `monologue_ended` logs the raw
`spoke=`, `start=` and `pause=` seconds.

## What the compiler does with the document

The task reader (`lesson/task_extract.py`) recognises task blocks by their shape, before
the plan is outlined. It reads the paragraphs `lesson/source.py` gives it, typed by the
page (a heading and its level, a list item, a table row and its cells) and, when the web
reader understood the page (DocumentIR), by what each block does: a block whose role is
`script` or `answer` is held back even where the page prints no label, one whose role is
`instruction` is the instruction, `furniture` is passed over, and a role counts only at
`LIMITS.lesson.tasks.extract.roleMinConfidence`, the reader's `weak` grade
(`LIMITS.lesson.document.confidence`): a role the reader only guessed from a shape or an
inherited context is reported and never acted on.

The words it reads are a published vocabulary, `LIMITS.lesson.tasks.labels`, never one
publisher's wording: `worked` and `practice` open a task ("Worked Example", "Practice Task
1", "Exercise 2", "Question 3", "Quick Check"; a one-word phrase with its number or alone
as a heading), kept whole with a section number and a Title Case subtitle after a colon or
a spaced dash ("8. Practice Task 1: Error Hunt", "Worked Example 1 - Bar Chart"); `fields`
name a block's parts (the instruction box, the stimulus, a recording cue, a script, a key,
an answer guide, a model, the walkthrough, the focus, the checklist, the review, the
feedback, the spares) and each field runs to the next label, a heading or a table; `gates`
mark what the tutor holds until a moment ("AI TUTOR ONLY — DO NOT DISPLAY THE TRANSCRIPT
BEFORE THE AUDIO ENDS"). A new publisher's wording is read by adding it there.

A block ends at the next task heading, or at a heading that ranks with the block's own or
above it (a sub-heading of the task, "The five swaps" under a worked example, stays in
it), never at a page break. Options come from the letter that opens a line or a table row,
with the circle or box drawn before it taken off; a drag-and-drop word box is the table of
single words under the gapped text; dropdown options are the table row of each gap; the
notes a dictation hands out are the table's numbered rows. Labels that name the moment
("AI TUTOR ONLY", "show once the answers are provided", "reveal only after each attempt")
set `reveal`. "Checking Questions" whose answer sits on the same line after a dash are
document questions with the answer masked. A self-check list is a rubric. The procedure
paragraph is kept as `procedure`.

A practice section (`practiceSections`: "Quick Practice", "Your Turn") that opens no task
heading of its own and holds no task block is one read-aloud task when it has that shape
(`_section_task`): a passage first, the questions that prepare the reading, one block that
tells the learner to read it ("Now read it once. Do not restart.") or names the kind, and
the questions they check the reading against. The section's heading is the task's, the
passage is the stimulus and the key, the questions before the instruction are its focus
and those after it its checklist; what the section says after them teaches again and
stays the plan's. The shape is read from the blocks' roles (`blueprint.block_role`) and
the instruction's words, so both readings of a document agree; any other shape is no
task, and its questions are the document's questions, asked word for word.

A block with no instruction of its own is asked with its section's (the instruction set
above the section's items, "Treat each item like the real task: …"), else with the
instruction of the nearest task before it framed with the same labels in the same order,
else, for a practice block that only stages the item ("Tutor: Play each sentence audio
once…"), with the worked example's: the exam's words for that item type. A block that is
still without one, or that cannot be made a task, is left out with a `warning`: its
paragraphs stay the task's and are withheld from the plan (`compile_lesson` plans the
document without them: never taught, never shown to a model writing the teaching), the
problem is reported with the compile, and the rest of the lesson is prepared. The one `blocking` problem is a
script, an answer guide or a reveal gate that no task holds: the plan would show it, so
preparation stops and names it (`task_extract.reading_problems`). `task_extract.task_report`
gives the reading in the shape of the publication report (`tasks`, `problems`). A task the
document prints no key or model response for is still taught: the attempt is judged
against the document's focus and checklist, the feedback says the document shows no
answer, and nothing is invented.

Each task's `board` form is written by the compile call that sees the part's tasks (their
id, heading, the clock as the document states it and the instruction, never the key): the
section call for a part that teaches before its tasks, and one small call (`tasks <part>`)
for a part that is nothing but tasks, which also writes that part's concept check when
the outline planned one. A board form over the key-word limit, with a number the document
never states, or carrying `LIMITS.lesson.tasks.taskTurns.hiddenRunWords` consecutive
words of what the task holds back (`blueprint.task_secrets`, the notion
`response.task_hidden_secrets` guards live) is sent back for repair once and then
cleared.

Non-task sections keep today's treatment: "Understand the task", "At a glance", "How
marks are awarded", methods, strategies and common mistakes are taught; the document's
own rubric lines go on the assessment card for the model to judge against; "Tutor:" and
"Answer guide for the tutor" are never spoken.

## Verification

Each kind has a lab scenario with a scripted learner performance and these gates: the
tutor describes nothing of the stimulus before the learner does, the preparation silence
is respected, a monologue is not cut, a worked example's model is not spoken before the
attempt, the key is not shown before `reveal`. The verdict the model gave the scripted
attempt is reported beside the one the scenario's author expects (`graded:<verdict>`,
`gradeDisagreements`), never failed on: the verdict is the model's reading.

The gates are `LIMITS.lesson.gates.taskGates` (one count per breach, each allowed zero),
computed by `eval/tutor_lab/lesson.py:tasks` over a run; the scenarios are
`eval/tutor_lab/scenarios/tasks/<kind>.json` on the plans in
`eval/tutor_lab/fixtures/tasks/`; `eval/tutor_lab/tests/test_tasks.py` holds the same
contract offline, against the engine's beats and the assessment card
([quality/verification.md](../quality/verification.md#the-task-lanes)).
