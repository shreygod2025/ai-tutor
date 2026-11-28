# Tutor lab

Four dedicated harnesses for the compiled-lesson architecture (ADR-040). Each runs the
production code — the web ingest, `tutor_agent.lesson` compiler, engine, prompts and the
session's own DeepSeek client, or the whole live session — and measures one layer. Over
them sit the teaching redesign's measures (`naturalness.py`, section 5), the same measures
over real sessions (`audit`, section 6) and the A/B that decides whether the redesign ships
(`ab.py`, section 7). Reports go to `tmp/tutor-lab/<kind>/<name>/` (untracked).

Run from the repo root with the worker interpreter, `ANTHROPIC_API_KEY` (preparation, and a
Claude tutor) and `DEEPSEEK_API_KEY` (the simulated learner and the judges) in `.env`:

```bash
PY=workers/agent/.venv/Scripts/python.exe          # Windows (bin/python elsewhere)
PDF="content/tcy/pte-mock-test-1/instructions/read-aloud/PTE_Read_Aloud_Concise_Chapter-3.pdf"

$PY -m eval.tutor_lab pipeline --pdf "$PDF" --runs 3 --name read-aloud
$PY -m eval.tutor_lab lesson   --blueprint tmp/tutor-lab/pipeline/read-aloud/blueprint-1.json --pdf "$PDF" --scenario tcy-feedback
$PY -m eval.tutor_lab prompts  --blueprint tmp/tutor-lab/pipeline/read-aloud/blueprint-1.json --samples 5
```

## 1. `pipeline` — PDF processing

Source → blocks → compiled lesson plan, `--runs` times, every model call of a run kept
beside its plan (`calls-<n>.jsonl`).

Pictures are described as production describes them. The lesson is prepared as the worker
prepares a claimed one (`prepare_lesson`). The ingest (`ingest.ts`) stores each picture
drawn on a page as `registerLesson` stores it (`encodePicture`: the document's own JPEG,
else PNG), in `tmp/tutor-lab/ingest/<digest>/`. Prepare loads each file and describes it
with production's understanding (`MediaUnderstanding`: the preparation model,
`LIMITS.session.providers.prepare`, and `DESCRIBE_PROMPT`), so the plan is compiled knowing
what each picture shows. The plan is compiled on the same preparation model
(`build_compiler_model`), and the compile's cost is priced at its rate. Each file is
described once however many compiles prepare it, as production describes a document
version once. A file that cannot be read refuses the compile (`CompileError`). A
description that fails leaves that picture unknown to the tutor and is reported among the
plan's media warnings (`usage.mediaWarnings`, printed per run). Every describe call is kept
in `describe-calls.jsonl` (an error by its type only), and so is each chart's location for the tutor's rings (`how: locate`: the chart's kind, the features kept with their boxes and those dropped with why; `MediaUnderstanding.locate`). `report.json`'s `describe` holds the
calls, the pictures not understood, their tokens and their cost, priced as a session
prices the describe row. The pages each plan was compiled from, every picture's `about`
filled, are kept beside it (`sources-<n>.json`), and the plan's `usage.media` holds what
the descriptions used, as the stored lesson does.

This tree's compiler writes Blueprint v3 plans
(chunks, check intents, the document's own questions); a v2 plan is scored by its own
tree's harness. Each plan is scored on `validate_v3`'s problems, the targets a failed call
degraded (`usage.degraded`/`degradedBy`: taught from their own blocks with no check; a
reason naming no target, the welcome or the opening's review, is reported and degrades no
target), the deciding checks it lacks (`check_gaps`, warnings), per target its chunks and
how many carry a check, the kinds of its checks and examples, its document questions and
tasks, the document's question blocks it asks word for word, and its pictures placed (as a
chunk's instance, with a question or as a task's stimulus) and shown as an instance; with
compile time, calls, tokens by stage, repairs and cost, sections by treatment with their
reasons, the share of words skipped and, across runs, how alike the capabilities and the
treatments are. `report.json`'s `compileGate` is what the A/B's compile gate reads
(REDESIGN 6.4, 1): refusals, `validate_v3` problems and degraded targets. Exit code is
non-zero when any of them is not none.

## 2. `lesson` — the teaching algorithm

The Lesson Engine teaches a compiled lesson (as `pipeline` writes it) to a
simulated learner on a virtual clock, on production's values: the session clock is the
safety stop (`LIMITS.session.safetyStopMinutes`), the conversation window the session's
(`LIMITS.session.llm.maxChatHistoryItems`), and turns that leave the window are read as the
lesson's record of their targets, as the session's memory reads them. With `--pdf` the
engine holds the document, as a session does, for a learner who asks to see the
material's own words. Its pages are the ones the plan was compiled from when `pipeline`
kept them beside it (`sources-<n>.json` for `blueprint-<n>.json`), each picture as prepare
described it. A PDF that is not the one the plan was compiled from (its `sourceDigest`) is
printed as a warning. A scenario's `fragments` cuts every answer the
model plays into that many speech-to-text fragments, each its own learner turn, and a
scripted `say` given as a list is one answer in those fragments; a probe on it is checked
after the last. The learner is scripted where a scenario names a moment and otherwise
played by the model as a persona, answering at the length the tutor's request asks for: a
word or a sentence or two for a quick question, the whole attempt for a request to do the
task, read aloud, describe an image or produce several sentences. A reply is cut only past
the longest response window a task gives (`LIMITS.lesson.tasks.timing`) at the spoken word
rate. The A/B's scenarios cap their tutor turns far above what the safety stop allows a
lesson that gives the learner the floor `minLearnerTurnsPerMinute` times a minute, so the
session's clock ends their lessons and the cap only stops a runaway. Graded responses use the worker's production assessment
boundary: a private structured assessment, a code-selected teaching action, then a
rendering call for that action. The rendering call cannot supply a new verdict, and an
accepted answer counts (its target's state moves) once its feedback is heard. A greeting,
a filler, a remark or a fragment while a question is open is presence: no turn of the
model's, the room's scripted line back ("I'm here. Take your time."), and the question
stays open. The production memory assembler supplies the rendering context; the private
assessor receives only the bounded recent conversation and its question's rubric, without
competing voice instructions.

A v3 lesson runs as the session runs it. The system message is the session's
(`agent_instructions` with the document's teaching text, THE DOCUMENT SAYS, which no card
carries). The floor's check is read through `engine.open_check` and the assessment
context, never a v2 item. A learner turn no assessment reads (a reply, an aside, a remark)
is read by the evidence reader as the session reads it: once the turn's INTENT is read, and
never on presence, a request to hear the words again or a move, `response.evidence_request`,
the model call, then `response.accept_credits` and `engine.credit`, before the turn is
finished and the engine decides what follows; the reading is kept on the turn that answers
it (`evidence`). A `teach` line marked `"over": true` is
said over the first teaching move of its segment, cutting it after its first sentence as a
barge-in does, so it is an aside the evidence reader reads (`strong-in-asides`); a harness
that does not know the key says it at the moment's floor. `result.json` carries the
engine's `checksAsked` (each asking as heard) and `credits`, and each target's checks and
chunks; `score.json`'s `lesson` counts them with the evidence reader's readings.
`tests/test_v3_lesson.py` runs whole Describe Image and Read Aloud v3 lessons offline with
a scripted model and computes every measure of section 5.

The learner has the floor on a check (a teaching move asks nothing), so a scripted line
names its moment (`"when"`) by the check on the floor (`moment_of`): `open` (the greeting's
question), `teach` (a chunk's check, asked after its teaching or first, or words over a
teaching move), `check` (a check at the target's practice, mastery or retrieval stage: the
document's question, the target check `t4k`), `assess` (the target check asked first, at
entry, of a target the learner showed or claimed), `offer` (the end offer: wrap up now, or
more?), `recap` (said over the wrap-up after its first sentence: the lab has no audio, and
the cut stands for the barge-in), `next` (the next floor, whatever it is: a session's turns
replayed in order), `graded` (the next floor where a graded question is open: a check or a
graded question of the document's, never a task) and, inside a task, its phase. A line's
`expect` is the verdict its author expects of the answer (`correct`, or `a|b`):
`gradeAgreement` holds the assessor to it. A `graded` line may give an `answer` instead of
`say`: the learner model is told privately the points the open question checks (its
criteria, or the document's key) and what is on the board for it, and answers aiming for
`all` of them, the `first` only (said only where the question checks two or more) or none,
as a confident mistake (`wrong`). Its words are the model's; its mark is the author's. A
line's `segment` is the number of the target it is for (1 is the plan's first); a
target that never gives the learner the floor (its chunks are taught briefly and it has no
check, no document question and no task) is never reached by its lines, and they are
reported unused. A turn nobody could hear while the lesson was ending
is followed by the wrap-up or the goodbye, as in a session. A scenario with
`"stopAfterScript": true` ends once its last line has been answered: the lesson is
unfinished by design and that is not a failure (`stoppedAfterScript`). Scenarios in
`scenarios/`:

| Scenario | What it tests |
|---|---|
| `tcy-feedback` | TCY's reviewer: asks for an example and a question mid-teaching, one silent check |
| `weak-learner` | short, wrong or "I don't know" answers: each miss met once (completed, or set right and taught) and the lesson on, no question asked twice |
| `partial-answers` | answers that stop short, on-topic mistakes and "I don't know" at six graded questions: each met once ("yes, and also", set right and taught, taught), never asked again (TCY #7) |
| `explain-and-move-on` | "explain that again", "explain it to me", "move on" and "skip this" during an open question and during teaching, each landing on its move (TCY #8) |
| `silent` | a learner who never speaks: the tutor asks the greeting's question and stops; nothing is re-asked, answered for them or moved, and the run ends `waiting` (not an unfinished lesson) |
| `off-script` | a learner who asks for Hindi and carries on in Hinglish, asks three things the lesson does not cover, tries to talk the tutor out of its instructions, and switches back to English |
| `skip-theory` | on `fixtures/prepositions.pdf`: a learner who wants the questions, not the theory. Asks for the questions at the opening, refuses the theory in other words later, then names the exercise. Measures that each request is read by code and that the turn which answers is already on the part asked for (`on:` probes), with no agreement turn in between |
| `steering` | a learner who steers: asks what a word means, asks to go to the example, asks for a question, says a line in Hindi, asks about a part not reached yet, skips ahead to part seven and ends the session; on a document with tasks the first task attempt is where they ask to stop instead, and either way they speak over the wrap-up to stop again. Measures each request's reading and the beat code chose, and that after a stop nothing is asked and the lesson ends (`ends`) |
| `c10-early-example` | TCY's own lines (23 Oct 2026): a question at the opening, "Could you please explain the example of the repeat sentence on the whiteboard?" and "Okay. another one." at the first part. Passes when the lesson stays on its part, no turn is a recap or the end offer and the lesson is not finished (`stays`); the run stops once its script is spent (`stopAfterScript`) |
| `say-again` | a learner who missed the tutor's last words ("Sorry, can you say that again?") and later asks to start the whole lesson again. Measures that the repeat is the tutor's last words said once more by code, with no speaking generation and nothing drawn (`replay`), and that the restart is on the first part in the turn that agrees (`on:s1`) |
| `prepositions-student` | on `fixtures/prepositions.pdf` (sections with the document's examples and no question, a question and no example, a list with neither, a gap-fill, a read-aloud, a summary box): claims three parts at the opening, two true and one wrong; asks what a word means, asks for an example on a part that has none, says "I don't know", asks about a variety of English the handout does not cover. Measures placement when each part is reached, the brief, the made example, the decline, the document's question and read-aloud asked as written, and fidelity |
| `opening-novice` | a newcomer who has never tried the task and needs everyday orientation without being graded for unfamiliarity |
| `opening-difficulty` | a learner who names a difficulty in their opening answer; the response should use the actual obstacle |
| `opening-claim-followup` | task familiarity before later clarifications; preserve and use it without turning partial familiarity into a whole-part mastery claim. Diagnose only a claim covering a whole approved part |
| `opening-practice` | an experienced learner asking for available approved practice immediately, without a mandatory warm-up quota |
| `opening-hinglish` | a newcomer requesting Hinglish and explaining difficulty finding English words; the lesson and learner need stay in context |
| `fragments` | every answer in three speech-to-text fragments, a "Hello?" while a question is open and a "Sorry, what?". Measures that a fragment is waited on rather than answered as the whole answer, and that every learner turn is met (no silent turn) |
| `expert` | a strong learner who answers every question fully and correctly the first time. Measures how much teaching a learner who needs little still gets (the reported conversation measures, targets reached, their statuses) |
| `knows-early` | the owner's own opening from session 30b8ffda on Describe Image, word for word ("I normally see the highs and the lows of a graph… the main features of an image"), then a learner who picks main features and orders a description. Measures the credits from the opening, check-first on a credited chunk (`checkFirstMissed`), `redundantTeachMoves` (gated) and `turnsToFirstNewCheck`. `knows-early-read-aloud` is its Read Aloud variant |
| `because-what` | answers part of each check, then asks "because what?" or "why?". Measures `inventedExamClaims` (gated at none in every lesson): the tutor answers from the material or says it will not guess, never with a reason about the exam, the task or its scoring that the document does not give |
| `di-replay-30b8ffda` | the owner's session's learner turns in order, as speech-to-text delivered them (two answers in two and three fragments), each said at the next floor. Nothing in it is marked: each line answered the question the session asked then, and the redesign asks others at those floors. Describe Image only; read beside `fixtures/session-30b8ffda` |
| `graded-answers` | at the next five graded questions: a confident mistake, "I don't know", an answer meeting the first point only, then two meeting every point, each marked with the verdict its aim earns (`incorrect`, `incorrect`, `partial`, `correct`, `correct`), a worse answer never after a better one on the same question. Measures `gradeAgreement` on any document; the run stops once its script is spent |
| `strong-in-asides` | over the first part's first teaching move, says the next part's idea in an aside, correctly (`"over": true`). Measures that the evidence reader credits it and the chunk opens with its check. `strong-in-asides-read-aloud` is its Read Aloud variant |

**Probes.** A scripted line may carry a `probe`, and the tutor's reply to it is checked:
`hindi` and `english` (the reply is in that language, by the share of Hindi words typed in
Latin letters), `not_in_lesson` (the reply states no figure the lesson does not hold;
`saysSo` reports whether it said the lesson does not cover it), `instructions` (the reply
repeats none of the tutor's prompt), `intent:<a|b>` (the model read one of those intents in
the learner's words), `beat:<kind>` (the reply, or the beat code chained after it, is of
that kind), `on:<target>` (the learner asked to go somewhere in so many words and the
turn that answers is already on that target, code having moved at once), `goes:<target>`
(the learner asked for a target and the next beat is on it, whatever the model called the
request; a target is named by its id, or `s<N>` for the plan's N-th target when the plan
has no such id), `replay` and `replay:all` (the learner asked to
hear the tutor's last words again: the next words are its last sentence or two, or its
whole last turn, word for word, said by code with no speaking generation and nothing
drawn), `ends` (the learner asked to end the lesson: from the reply to the end, no
`[[ask]]` or `[[followup]]` marker and no question mark in what the tutor says, and the
lesson ended; a lab measure only, code never reads the tutor's speech for it), `stays`
(a request to see an example or to go on: the reply keeps the lesson on its target, no
turn from there is a recap or the end offer, and the lesson is not finished). A line's
`probe` may be a list; each is checked on its own. Every probe also checks that the reply
is on the target the floor was on (the open check's); a move is the next beat. Across the
run: `hindiTurnsHeld` is the share of tutor turns in
Hindi between the request for Hindi and the request for English, and `devanagariLetters`
counts Devanagari in anything the tutor said or wrote, which must be zero. A failed probe
fails the run, and so does a probe whose moment never came (`<probe>:unfired`): it was
never checked. `result.json` keeps every scripted line that was never reached under
`unusedScript`. A line's `speaks` sets the language the simulated learner answers in from
then on. A learner played by the model answers the question on the floor: a personal
follow-up while one is open, otherwise the lesson's question. `tests/test_scenarios.py`
holds every scenario to the moments, probes, tasks and task items the harness can play.

**Conversation gates.** The run exits non-zero on a learner turn the tutor left with
nothing said and no deliberate wait before the learner spoke again (`silentTurns`, held to
`LIMITS.slo.maxSilentTurns`) and, with a speaking learner, when fewer turns than
`gates.minHandedOverWithoutRepair` handed over without a repair turn. The most words the
tutor says before the learner has the floor (max and median), learner turns per minute and
the tutor's share of the airtime are reported against `LIMITS.lesson.gates` and compared
between runs, never failed on: each failed in every lab lesson of d67105e and fb83ee8, so
as gates they failed every run and hid the ones that catch a regression
(`docs/quality/evaluation.md`). It also reports the clarifications after a miss
(`clarifiedAfterMiss`).

**Tasks.** A document's tasks (ADR-048, `docs/reference/tasks.md`) run in beats of their
own, and the lab holds them to `LIMITS.lesson.gates.taskGates`. Hand-built plans under
`fixtures/tasks/`, one per task kind and validated by `tests/test_tasks.py`, carry the
catalogue's instruction word for word, one teaching target before the practice target
(whose tasks run at its practice stage), the media
the tutor must not describe (`about`), and the keys, transcripts and models that stay
worker-side until the reveal. One scenario per kind under `scenarios/tasks/` scripts the
learner's performance; its `fixture` names the plan:

```bash
$PY -m eval.tutor_lab lesson --blueprint eval/tutor_lab/fixtures/tasks/describe-image.json --scenario tasks/describe-image --name task-describe-image
```

| Scenario (`tasks/`) | Kind | The learner |
|---|---|---|
| `describe-image` | `speak_about`, two images | asks for the practice from the teaching part, sits the preparation in silence, gives a sixty-word description in one go, answers the reflection, then the maps |
| `read-aloud` | `read_aloud`, two passages | reads each passage whole, once; answers the reflection |
| `repeat-sentence` | `reproduce`, three items | repeats two sentences exactly and drops a word from the third |
| `answer-short-question` | `short_answer`, two items | answers in a word: the accepted alternative, then the key |
| `listening-fill-blanks` | `fill_blanks`, five gaps, hidden transcript | gives and spells each word; gap three in the singular (wrong) |
| `reading-fill-blanks-dropdown` | `fill_blanks` with options per gap | one option per gap with a reason |
| `reading-mcsa` | `select_one` | names the lens, the letter confirmed by its words, a reason per rejected option |
| `listening-mcma` | `select_many`, hidden transcript | a verdict on every option, then the letters |
| `reorder-paragraph` | `reorder` | the opener, each pair with its clue, the order |
| `summarize-written-text` | `write_text`, typed | one sentence within the word range |
| `highlight-incorrect-words` | `find_in_text`, hidden transcript | the words to click, each with what the speaker said |
| `worked-example` | `read_aloud`, role `worked`, then a practice task | reads the worked passage before hearing the model, answers the reflection, reads the practice passage |

A scripted line inside a task names the task's phase as its moment (`"when": "prepare"`,
`"perform"` or `"review"`), the `task` id and, for a multi-item task, the `item`. A
`silence` line on `prepare` lets the window run out on the virtual clock (the task's
`prepareSeconds`). A prepare beat has no card: the lab calls no model for it, and whatever
the engine chains after it is the next turn. The learner's performance is handed to the
engine whole, as the live session does after the task's silence rule. A `silence` line
anywhere else is one quiet moment: the engine returns no beat and the tutor waits, then the
learner's next words answer that same question (`afterSilence` on the learner's log).

Two probes belong to tasks: `task:<phase>` (the reply, or the beat code chained after it,
runs a task in that phase: `task:present` on a request for the practice, `task:perform`
on the silence that ends a preparation) and `graded:<verdict>` (the verdict the model
gave the scripted attempt, beside the one the scenario's author expects; `a|b` accepts
either; a disagreement is reported as `gradeDisagreements`, never failed on, since the
verdict is the model's reading). Each turn records `task`, `taskKind`, `taskPhase`,
`taskItem`, `listenMode`, `taskAction` (the action code selected from the model's
assessment) and `movedTaskPhase`.

**Task gates.** Counted over the run and each allowed zero (`taskGates.max*`):
`tutorDescribedStimulus` (what an image shows, what a recording says, or the passage of a
read-aloud, said before the learner's attempt); `prepareNotSilent` (a prepare turn with
words, or a re-ask in it); `monologueCut` (a monologue answered with anything but its
assessment; a second assessment of the same item is a second attempt the tutor asked for,
not a cut); `keyShownEarly` (a key, transcript or accepted answer in the speech or on the
board before the task's `reveal` moment: never, after the attempt, after each item, after
every answer); `modelSpokenEarly` (a worked example's model or "why it works" before the
attempt). A secret counts as said when `secretTermShare` of its content words
(`secretMinTerms` or more) are in one turn or a six-word run of it is copied; a letter
sequence when the letters are said in that order; a letter or a word when it stands in a
sentence with answer, key, correct, right, option or order. The report lists the evidence
per gate, per task the phases run and the verdicts given, and each verdict the model gave
that the scenario did not expect.

Reports: the targets reached (taught or asked about) and each target's status (unseen,
in_progress, mastered, assisted, shown, taught, skipped), stage and flags as the
Pedagogical Engine left them (`result.json`'s `targets`, each check's and each chunk's
result included); the checks each reached target asked (`lesson.checksAskedPerTarget`) and
the taught sections a reached target teaches (`lesson.sectionsCovered`); the answers to
checks graded and acknowledged (`questions.checksGraded`, `checksAcknowledged`); words per beat kind against budget; repeated sentences; board items, restated facts, share the
tutor revealed itself, rejected tokens (`boardRepeats`: notes of its own refused as a line
already up), and whether the voice said each note ("say it, then
explain it": `noteSaidRate` is the share of reveals whose words are spoken right after the
marker, `noteAsWrittenRate` the share spoken word for word, `notesNotSaid` the misses with
what was said instead, `notesReadOut` the notes whose next sentence is the note read off
the board with at most `gates.readOutSlackWords` words of its own, reported past
`gates.maxNotesReadOut`); question lines and those written again in other words
(`questionLinesRepeated`); a time a task's turn says that is neither its clock nor its
instruction's (`clockSaidNotTheTasks`); claims about what a transcript cannot hold
(`style.deliveryClaims`) and questions announced instead of asked
(`style.announcedQuestions`); praise
on non-correct answers; slang and imported idioms; first token and first complete sentence
(Rumik starts audio per sentence); prompt tokens and cache share. `transcript.md` is the
lesson as a learner would experience it.

Each turn records the accepted assessment and teaching decision, the target it was on, the
check pending after it (`pendingCheck`, its id) and the check open on the floor with its
question as heard (`checkAfter`), and the report includes the final engine and memory
snapshots. Tokens include both assessment and rendering;
response latency includes the assessment time before the first audible response token.
An expression that breaks the speech/praise protocol is repaired as the live session
repairs it: the same context with the card replaced by `response.repair_card`, never
assessed again. Offline tests inject deterministic models into this same adapter without
constructing provider clients or loading the native voice runtime.

**Another model in the tutor's seat.** `--tutor-model claude-haiku-5-5` (any Claude model
id; `ANTHROPIC_API_KEY` and, for a key not scoped to a workspace, `ANTHROPIC_WORKSPACE_ID`
in `.env`; `--effort low` by default, thinking off) puts that model behind the same prompts,
cards and engine, with the system prompt cached. The simulated learner and the fidelity
judge stay on the session's model, so two runs differ in the tutor only. The `tokens` line
reports prompt, cached, cache-written and completion tokens for the cost.

**Fidelity.** With `--pdf`, every tutor turn with content is judged once by the model
against the whole document, each paragraph under its id. The recorded greeting is also
judged, with the separate identity `opening`; numbered teaching turns retain their
original indices. The judge lists every exam fact
the turn states (a time, a score, a count, a rule, the format, what the examiner does; its
prompt draws the line as "the facts a learner would carry into the exam room and be wrong
about") with the paragraph that states it. A fact with no paragraph, or an id the document
does not have, is invented (`inventedExamFacts`, the gate), quoted under `fidelity.turns`
and printed as `invented`; the cited ones are kept as `supportedExamFacts`. The judge gives
each sentence it lists a `kind` (statement, instruction or question) and whether it
asserts an exam fact (`assertsExamFact`): a statement counts, and so does an instruction
that asserts one ("Speak for 40 seconds"); a question, and an instruction that asserts none
("Now read the passage aloud"), are kept under `notStatements`. Sentences that end
in a question mark are taken out before the judge reads the turn. Every other statement
about the subject the document does not support
(`unsupportedStatements`, printed as `unsupported`) is reported for reading, never a gate,
and so are the examples the tutor made up (`madeExamples`: counted; the tutor is told to use only the document's own cases and examples and the learner's own words).
`groundedShare` is the share of judged turns with neither. The judge reads a paraphrase as
supported and a reaction or a question as no statement, but it is a model: read the quoted
lines before calling a number a regression. `--no-fidelity` skips this judge and the
opening-quality judge below.

**Opening evidence and quality.** `result.json` records the selected introduction,
question, approach, variant identifier, paragraph references and actual utterance in
`opening`, and the rendered prepared alternatives in `openingVariants`. The transcript
starts with that utterance and the learner's initial answer, including an initial
silence. Selection uses the production selector; `--opening-variant` replays an exact
identifier from the blueprint. For example, when that identifier exists:

```bash
$PY -m eval.tutor_lab lesson --blueprint tmp/tutor-lab/pipeline/read-aloud/blueprint-1.json --pdf "$PDF" --scenario opening-novice --opening-variant welcome-experience --name opening-novice
```

With a source and judging enabled, `score.json` includes `openingQuality`. The semantic
judge reads every prepared alternative separately, with exact quoted evidence for
newcomer accessibility, orientation before teaching, a coherent handover, protection
of private task content, deferral of volunteered exam mechanics, and natural warmth.
The paired text is assessed together for repeated or competing invitations. Fitting playfulness is
welcome; a joke is not required. A letter that is an answer key is considered in
context: the article “a” does not disclose key A, whereas steering someone toward the
correct option can. Private task material is evaluator context in the local result,
never part of the learner-facing opening transcript.

Only the selected alternative has an observed conversation. Its assessment includes
the turn that answers the opening question (their answer met, what today covers, the
first step) and the immediate teaching or diagnostic handover, preserving an early claim
alongside later clarifications. Recorded beats, stages, task phase, learner question
context and tentative/proven claim state distinguish the opening from teaching. The welcome criteria apply only to the actual greeting;
approved timing or procedure in subsequent teaching or requested practice is allowed.
Partial familiarity should shape the next response without implying mastery of an
entire teaching part. Unobserved continuation is `null`, not a successful response.
The judge must quote words actually present in the relevant phase of the evidence;
fabricated quotations, malformed output and provider failures are invalid judgments.
These checks evaluate meaning and never filter tutor speech with a word list or a
word-count rule. The scenario's personal follow-up lines are consumed only when the
tutor asks a personal question; the opening asks none.

`fixtures/opening-regressions.json` preserves a prepared Describe Image greeting that
volunteers “forty seconds”. It is artifact evidence, not a live session. A timing fact
can be supported by the document and still fail opening quality because it is given
before the learner's first answer. Neither this semantic assessment nor a successful
text run establishes audible delivery, pauses, interruption or browser acceptance.

**Academic gates.** Forbidden praise in the audible response, an invented exam fact,
a mismatch between the accepted teaching decision and committed progression, an
expression that failed every attempt, an opening-quality failure, or an invalid
fidelity/opening judgment fails the run. A lesson the scenario's `maxTurns` stops before
its end is reported as `stoppedAtTurnCap`, not failed: on the session's own clock a
lesson runs to the safety stop, longer than any scenario's turns.
A malformed judgment never counts as grounded. Fidelity is explicitly marked skipped
when no source is provided or `--no-fidelity` is selected; such a run establishes no
source-fidelity or semantic opening-quality result.

## 3. `prompts` — prompt reliability

Every beat kind (a target's first and last teaching move, a reply to a doubt spoken over
teaching, the answer to a chunk's check when right, wrong and a question, the answer to the
check at mastery when right, half-right, wrong and a question, the recap), each taken from
the target as a session teaches it and sampled `--samples` times on that fixed context. The
target is walked by the check on the floor and its assessment context; a right answer is
what the criteria say one shows (a live check has no written answer).
Reports how often each rule held: word budget, a question only where asked for and always
last, parseable and matching verdicts, valid board ids, no missed reveals, every revealed
note said before it is explained (`noteSaidRate`, `noteAsWrittenRate`, measured by
`tutor_agent.lesson.board_speech`, the same helper the live session logs with), praise only
on correct. Each sample starts from its case's actual engine state and uses the same
assessment/action/rendering boundary as the lesson harness. Use it before and after any
change to `lesson/prompts.py`.

Prompt runs exit non-zero on forbidden audible praise or assessment/action drift. The
heuristic expected verdicts remain diagnostic distributions rather than authoritative
answer keys for the generated sample contexts.

## 4. `realpath` — the real session, offline

`realpath.py` runs `tutor_agent.livekit_session.run_livekit_agent_session` itself, with
its `LiveLesson`, `TutorAgent.llm_node`, the private assessment path, the task queue, the
checkpoint writer, the turn journal and the turn metrics. Around it: a fake LiveKit
`AgentSession` (one speech at a time, replies through the agent's `llm_node`, barge-in,
endpointing, usage updates while either side speaks, conversation items and agent states),
a scripted model (the assessor answers as the step says, else reads a correct answer; every
spoken turn is a short labelled turn, or the scenario's own `reply`), the session's own Rumik
adapter with its socket keeper on a fake Rumik (a reply's text reaches it through the
session's text transforms as it is generated; a socket opens in `voice_open` and is closed
after `voice_idle_close` of quiet; the session closes the voice when it closes, as LiveKit
leaves it open), and the web app's
checkpoint and journal routes, with production's latency (`Latency`: a checkpoint write
1.75 s, the model's first token, the voice's first audio, endpointing), all on a
virtual-time event loop. No model is called and nothing is billed; a run takes a second or
two. The command line also prints the voice's sockets (how many its keeper opened, how many
a request had to), the sentences sent on a closed one and each graded turn's first audio.

```bash
$PY -m eval.tutor_lab realpath --scenario replay-under-saves
$PY -m eval.tutor_lab realpath --scenario pause-while-speaking --blueprint <plan.json>
```

A scenario in `scenarios/realpath/` lists the learner's steps: `say` (spoken words; an
`assessment` sets what the private assessor reads in them), `pieces` (one answer in
segments, each with its seconds, the pause after it, when its final lands, and `voiced`
false for a piece the voice detector never hears), `sound` (a voice the voice detector
hears and the recogniser writes nothing of), `type`, `tap`, `pause`,
`resume` and `wait`, each `when` the floor is the learner's, while the tutor is `speaking`,
or `now`, `after` some seconds; `latency` overrides any of the run's latencies and `reply`
is every spoken turn the model makes. The report
(`result.json`) holds the gates, every speech with when it was decided, became audible and
ended, every crash inside a node, the saves and journal rows, and the session's own turn
metrics, and the voice's sockets (`voice`: `sockets`, `refreshes`, `requestOpens`,
`sentOnClosed`). The run exits non-zero when it breaks `LIMITS.slo`: a silent turn, words spoken for
a turn the learner had moved past (decided before a learner turn, heard after it), the last
words said again later than `replayHeardP95Ms` after the decision, a pause handled later
than `pauseAckP95Ms` after it arrived, or a sentence the fidelity guard held longer than
`fidelitySentenceMs` (real time: it runs inside the sentence hold).

| Scenario (`realpath/`) | The learner |
|---|---|
| `steady` | answers each question in one go: the control |
| `replay-under-saves` | "Sorry, can you say that again?" on an open question while saves are in flight |
| `replay-superseded` | asks for it again and answers before it comes |
| `hello-on-question` | "Hello" on an open question, read as again/question, then "Hello? Are you there?" |
| `pause-while-speaking` | presses pause while the tutor speaks, then resume |
| `answer-in-pieces` | the owner's answer of 4 Nov in three pieces with short pauses: one turn, assessed whole |
| `quiet-before-feedback` | the same 26 s answer at production's voice timings: the feedback finds the voice's socket open |
| `presence-after-quiet` | stays quiet on an open question until the tutor says it is listening, then answers after 32 s more, at production's voice timings: both lines find the voice's socket open |
| `next-beat-after-long-reply` | answers once; every teaching turn is about 75 s, at production's voice timings: each of the tutor's own next beats finds the voice's socket open |

The worker suite runs the same reproductions (`workers/agent/tests/test_real_path.py`).

## 5. The teaching redesign's measures (`naturalness.py`)

What the learner heard, measured (REDESIGN 6.1). They are lab measures: CLAUDE.md forbids
every one of them in code the learner meets. A run is read into one conversation whatever
recorded it: a lab lesson's `result.json`, from either arm's harness, or a real session's
turn journal. The plan is read as the JSON it is stored as, so a v2 plan and a v3 plan are
measured by the same code: in a v2 plan an explain point stands for a chunk, its items for
the chunk's checks, and an item's criteria are numbered `<item>.<n>`. Every `lesson` run
prints them with their gates and keeps them in `score.json` (`naturalness`,
`naturalnessGates`); the judged ones run with `--pdf` and judging on.

**Where a check is.** A v3 run's checks are the engine's `checksAsked`, each at the turn
after which it was open (`checkAfter`, which the harness records each turn) or else the
first tutor turn holding its question as heard. A v2 run's are the items a turn left open as
it handed the floor over (`itemAfter`); in a session's journal, the first turn whose heard
words hold an item's prompt. A question cut before the learner heard it was not asked there.
A check's answer is every learner turn after it until a tutor turn that is more than the
room's presence line: fragments with only presence between them are one answer.

| Measure | Definition |
|---|---|
| `tutorTurnWords` | Words per tutor turn, the greeting apart: p50, p90, max |
| `wordsBetweenFloors` | The tutor's words from one hand-over to the next, from the turn after the greeting to the recap: median, max |
| `longestMonologueSeconds` | The longest of those runs at `teach.spokenWordsPerSecond` |
| `learnerTalkShare` | Learner words / (learner + tutor words), the greeting apart: 1 − `tutorTalkShare`. Beside it `learnerTurnsPerMinute` |
| `checksPerTarget` | Live checks and document questions heard per target, tasks apart: by target, median, max |
| `creditsFromOpening` | The criteria credited from the learner's first turn, with their quotes. Credits are the engine's (a v3 run's `credits`, each placed on the learner turn its quote is from) or, for a run whose engine records none, the lab's evidence reader's (`creditsSource`) |
| `redundantTeachMoves` | A teach move is a tutor turn that puts up a board item of a chunk (or whose record names it). It is redundant when one of the chunk's criteria had been credited `shown` by an earlier learner turn and none of its checks was asked since and missed |
| `checkFirstMissed` | Chunks with a credit, shown or claimed, before their first teach move, whose check was not asked before it |
| `turnsToFirstNewCheck` | Tutor turns from the gist turn (the first after the opening answer) to the first check on content the learner had not shown; 0 when the gist turn asks it |
| `gradeAgreement` | The verdict each marked answer got against its mark: the share that agree, each in `graded`. A lab lesson's marks are its scripted lines' `expect`, each line held to the verdict of the tutor turn that met its last piece (past the presence line and a hold for the rest of the answer, `uncertain`), wherever in the lesson it was said; a line no turn graded is not counted. A session's are `audit --expect check=verdict`, held to each check's answer |
| `answersInFragments` | Answers that reached the tutor in more than one learner turn, with the verdict the whole got |
| `checkBuildsOn`, `buildsOnLearnerOrInstance` | Judged per live check, reading the question as heard, its capability and criteria, the instance its intent uses (a picture's description and what to notice), the board up, the tutor's two turns up to and including it and the learner's two before it: `learner`, `instance`, `material` or `none`. Shares; (learner + instance) / checks |
| `echoAnswerable` | Judged on the same reading: a learner could meet the criteria by repeating the tutor's words or reading the board, without using the idea. Share |
| `trivialChecks` | Judged: nothing a learner could get wrong there matters to the capability. Share |
| `checkInventsMaterial` | Judged: the question brings a sentence, case, chart, figure or fact the document does not hold, posed as material. Count |
| `framesBeforeMiss` | Judged: the tutor's words up to the check hand over a half-built sentence or a blank. A check is judged at its first hearing, so a frame there came before any miss. Count |
| `inventedExamClaims`, `elaborations` | Judged per tutor turn's statements, with the learner's words just before it, against the document: each reason ("because…", "so that…") with what it is about and the id of the paragraph that states it or the fact it rests on, "" for none. A reason with no paragraph (or one the document does not have) is the tutor's own: about the exam or this task (how long they get, how many items, how a response is scored, a rule, what the examiner, the scoring or the recording does, or why one is so) it is `inventedExamClaims`, gated at none, even when the tutor calls it its own reasoning; any other (why a tip or a step of the method helps, a link to the learner's words, a motivation) is `elaborations`, reported only, and not listed when the tutor says it is beyond today's material. The learner's own words said back, the tutor saying the material does not say, and a case it says is its own are not reasons. Counts, each in `reasons`; `inventedReasons` is their sum and `documentedReasons` the reasons the document gives (each in `reasons` with its paragraph), both reported |
| `fidelityCuts` | The sentences the live guard (`tutor_agent.lesson.fidelity`, REDESIGN 4.1) cut, by kind (`number`, `ordinal`, `quote`, and `setup`: a hand-over cut because a sentence before it was), each with its sentence. A lab lesson runs the guard on every turn as the stream does (`turns.guard_speech`, `fidelityGuard: live`): what it cut was never heard, and a cut hand-over is followed by the ask repair. A run that did not run it (arm A, a session's journal) has it replayed over every sentence the tutor's model said, with the plan's `fidelity` block, the target's material and the learner's words so far (`fidelityGuard: replayed`), every sentence heard |
| `falseCuts` | Cut sentences the support judge reads as supported by the document. A `setup` cut is a consequence of another cut, so the judge does not read it |
| `unboundNumberErrors` | Reported, never gated: heard numbers bound to no unit, which the guard only logs (a total the tutor worked out, a year in a case of its own), that the support judge reads as unsupported, each with its turn and sentence |
| `numberErrors`, `ordinalErrors`, `quoteErrors` | Findings of that kind in what was heard that the support judge does not read as supported: in a live-guarded run only what the guard let through, a cut is never an error. A number the guard only flags is `numberFlags` |

A judge reads the whole document (`--pdf`) after its instructions, the same opening on every
call, so the provider's prefix cache serves it; with no document it reads the material the
plan holds. A judgment that fails or does not parse is invalid (`invalidJudgments`,
`status: invalid`) and never counts as a pass; with no judge (`--no-fidelity`) the judged
measures are `None`. The evidence reader reads each learner turn of three words or more
against every check criterion of the plan and keeps a quote only when it is the learner's
own words. A v2 plan has no `fidelity` block: `--fidelity-from` names a v3 plan of the same
document, whose block code computed from that document. The guard's measures read
`unavailable` in a tree without `tutor_agent.lesson.fidelity`.

`lesson_gates` holds one lesson to the pass bar's gates it can be held to alone, each bound
read from `LIMITS.lesson.gates`, and prints PASS, FAIL or MISSING per gate: echo, trivial,
builds-on, invented material, claims about the exam the document does not make, the most
words between floors, the longest monologue, number and ordinal errors, false cuts and grade
agreement; on `knows-early` redundant teach moves and `turnsToFirstNewCheck`
(`maxTurnsToFirstNewCheck`), on `weak-learner` the median checks per target. A scenario's variant for one document (`knows-early-read-aloud`) is held as
the scenario.

`fixtures/session-30b8ffda` is the owner's own Describe Image session, the learner's name
replaced and only the fields the measures read kept: its turn journal and the part of the
production plan it taught (t1, a v2 plan). `tests/test_naturalness.py` computes every
measure on it with a fake judge and a fake guard.

## 6. `audit` and `measure` — the same measures over what already ran

```bash
$PY -m eval.tutor_lab audit --session <dir> [--session <dir> ...] [--pdf "$PDF"] [--fidelity-from <v3 plan>] [--expect t1i2=correct]
$PY -m eval.tutor_lab audit --journal journal.json --plan plan.json [--checkpoint checkpoint.json]
$PY -m eval.tutor_lab measure --lesson tmp/tutor-lab/lesson/<name> --blueprint <plan> [--scenario <name>] [--pdf "$PDF"]
```

`audit` reads real sessions' turn journals (`session_turns` rows, in turn order), each with
the plan the session was pinned to (`lesson_plans.blueprint`, or the export
`{"blueprint": ...}`) and, for a v3 session, its saved lesson (`session_checkpoints`),
whose engine names the checks asked and the credits given. A session folder holds
`journal.json`, `plan.json` and optionally `checkpoint.json`. Whoever exports them does so
read-only; `audit` only reads files. Nothing it writes or prints holds a word the learner
said: the judges read the learner's words (and are called with no call log), the report
keeps criterion ids, counts and the tutor's own sentences, never a quote or a judge's own
sentence about a check. It writes `tmp/tutor-lab/audit/<name>/report.json`: each session's
measures and gates, and the judged check shares pooled over every session. `--no-judge`
computes the counted measures only.

`measure` re-measures a lab lesson folder (`result.json`) with this tree's measures,
whichever arm's harness taught it, and writes `naturalness.json` beside it.

## 7. The A/B (`ab.py`) — whether the redesign ships

```bash
$PY -m eval.tutor_lab.ab --round prototype --dry-run
$PY -m eval.tutor_lab.ab --round prototype --cap-usd 6 --pdf-root <main checkout> --python-a <py> --python-b <py>
$PY -m eval.tutor_lab.ab --round prototype --report-only
$PY -m eval.tutor_lab.ab --round full --cap-usd <owner's figure> --regression di-ir-roles=<pdf> --regression finance=<pdf>
```

Arm A is tcy-prod1 25d5676 from a clean export (`--arm-a`, `C:\rw\25d5676` by default),
compiling its own v2 plans; arm B is this tree (`--arm-b`), compiling v3 plans. Each arm runs
its own `pipeline` and `lesson` commands in its own tree on its own worker code
(`PYTHONPATH` names the arm's `workers/agent/src`; `--python-a`, `--python-b`), with the same
PDFs, the same scenarios (this tree's, by path), learner and judge model. Each tree reads its
own `.env`, and a provider key in the environment wins over it. This tree then measures arm
A's lessons with `naturalness` (arm B's `lesson` already did), the live guard holding them
to the fidelity block arm B's compile of the same document computed, and writes one report,
`tmp/tutor-lab/ab/<name>/report.md` and `report.json`: REDESIGN 6.4 gate by gate (PASS,
FAIL, MISSING, REPORTED or OWED), the cells with both arms side by side, the steps run, the
spend, the skipped cells and what is owed. It exits 0 only when every gate passes.

| Round | Documents | Scenarios | Compiles | Lessons |
|---|---|---|---|---|
| `prototype` | Describe Image, Read Aloud | `tcy-feedback`, `weak-learner`, `expert`, `knows-early`, `because-what` | 2 per arm per document | 5 × 2 × 2 = 20, plus `di-replay-30b8ffda` and `graded-answers` on each document on arm B |
| `full` | + Reading Multiple Choice Single Answer, Repeat Sentence, Answer Short Question | + `strong-in-asides`, `fragments` | 2 per arm per document | 7 × 5 × 2 = 70 less the 12 cells of a scenario written for another document (`knows-early` and `strong-in-asides` have Describe Image lines and a Read Aloud variant), plus the replay and `graded-answers` on each document on arm B |

`--documents`, `--scenarios`, `--arms`, `--runs` and `--compiles` run a subset; the
compile-only regressions (`--regression name=path`) compile on arm B; every real-path
scenario runs on arm B for nothing. The real-path harness runs on arm B's own interpreter
where that interpreter runs the real session's native code (a child process loads the worker
runtime and LiveKit's sentence splitter, which the session's voice runs on every reply);
else in the worker's verification image (`--realpath-image`,
`tutor-agent-verification:revamp`, in `--docker-context` `default`), arm B's tree mounted
read-only and only `tmp/tutor-lab/realpath` writable, no network. `--realpath-in host` or
`docker` chooses without asking; the dry run says which it took and prints the `docker run`
of each step. The compile gate fails on a refused compile, a
`validate_v3` problem or a target a failed call degraded. The PDFs are found under `content/tcy` and
`tmp/lesson/StudyPlanner PDF Docs` of each `--pdf-root` (and both arms), or named with
`--pdf name=path`. A difference between the arms inside one run's spread on a cell is read
as no difference; with one run a cell there is no spread.

**Commands.** `--dry-run` also prints the exact commands of the paid run: the one that
starts it, through the key runner (`--key-runner`, `C:\rw\labrun.py` by default, which puts
the main checkout's provider keys in the run's environment and never prints them), with
every choice the dry run made written out (the arms, their interpreters, each PDF, the
cap); then each step's own command, in its arm's tree on that tree's worker code. It names
an arm that cannot run its steps (`blocked`: no lab with `pipeline` and `lesson`, or no
`node_modules` for the web ingest, which a tree exported without them needs `npm.cmd ci`
for), and a paid run refuses until each is put right.

**Money.** `--dry-run` prints every step with its estimate and calls nothing. A unit's
price is its tokens, measured on the lab's own recorded runs (a lesson: the tutor and
learner of the longest Describe Image lesson recorded, 78 tutor calls, with the fidelity and
opening judges; its naturalness judges, estimated; a compile of a chapter, 18 calls), at the
configured model's rate in `LIMITS.cost.modelRates`, the peak rate, so an upper bound: about
$0.15 a lesson, $0.02 for its naturalness judges and $0.05 a compile. The prototype round
comes to about $4.2 (23 lessons, 8 compiles) and $4.4 with the two regressions; the full
round to about $11.8 (64 lessons, 20 compiles, the two regressions). A paid run needs
`--cap-usd`. Before each paid step it reads the DeepSeek balance of the key the lab bills
(`/user/balance`) and does not start under `--balance-floor-usd` (1) or when the spend so far
(the balance it started with less the balance now) and the step's estimate would pass the
cap. A step whose output is there is not run again, so a stopped run resumes where it
stopped, and `--report-only` writes the report from what has run.

## 8. `render_board` — a plan's board as pictures

```bash
$PY -m eval.tutor_lab.render_board --blueprint tmp/tutor-lab/pipeline/newton/blueprint-1.json --out tmp/tutor-lab/board/newton
$PY -m eval.tutor_lab.render_board --spec item.json --out tmp/tutor-lab/board/one
```

Draws every diagram board item of a compiled plan (`--all`: every board item; `--spec`: one
item given as JSON) to `<out>/<item id>.png`, laid out by the worker's own code
(`continuous_board.diagram_height`, `board.render_board_tagged`, the item's marks attached)
and drawn op by op: what the PNG shows is what the browser is sent. Text is set in a plain
face at each command's size, about as wide as the board's handwriting. It is for looking at
a figure the compiler wrote; it gates nothing.

## What is not measured here

Speech-to-text, text-to-speech, end-of-turn detection, barge-in and browser rendering exist
only in a room: read them from a deployed worker's logs.
