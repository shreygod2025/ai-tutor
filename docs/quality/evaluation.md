# Evaluation

Two harnesses measure what the unit tests cannot: whether the tutor teaches well, and whether it holds up under load. Both run the production code against the real model and are billed like a learner, so neither runs in CI; their own unit tests do. Commands and the verify gates are in [verification.md](verification.md).

## The tutor lab

`eval/tutor_lab` is the gate for any change to the lesson compiler, the engine or a prompt (ADR-040). It drives the same `LessonEngine`, prompts and model client a learner meets, on production's values: the session clock is the safety stop (`LIMITS.session.safetyStopMinutes`) and the conversation window the session's (`LIMITS.session.llm.maxChatHistoryItems`), so what it measures is what learners get. Run it with the worker's interpreter and `DEEPSEEK_API_KEY` in `.env`; reports go to `tmp/tutor-lab/<kind>/<name>/`, untracked. The README is [`eval/tutor_lab/README.md`](../../eval/tutor_lab/README.md).

| Command | Measures | Fails on |
|---|---|---|
| `pipeline --pdf <file> --runs N` | PDF to paragraphs to compiled plan, N times, prepared as production prepares it: each picture stored as publishing stores it and described once by production's understanding before the compile, with the describe calls' tokens and cost; compile time, calls, tokens and repairs; blocking and quality problems; words skipped; copied points; board shape mix; check kinds; how many of the document's own questions the plan asks; how many knowledge questions the learner could read off the board; how many of the document's pictures are taught beside the paragraph that introduces them; estimated minutes; title agreement across runs | Any blocking problem: a lesson that must not be taught |
| `lesson --blueprint <plan> --pdf <file> --scenario <name>` | The engine teaching the plan to a simulated learner on a virtual clock. Segments reached and their outcomes, words per beat against budget, repeated sentences, board items and whether the voice said each note, checks asked, praise on non-correct answers, first token and first sentence, prompt tokens and cache share, and the conversation measures. `transcript.md` is the lesson as a learner would hear it | A silent turn, a hand-over that needed a repair turn, the academic and task gates, and any failed probe |
| `realpath --scenario <name>` | The real session (`run_livekit_agent_session`) on a virtual clock with production's save latency, a fake LiveKit session and a scripted model: what the learner heard and when, node crashes, the turn metrics. Offline, no model call | `LIMITS.slo`: silent turns, stale work spoken, replay heard, pause handled |
| `prompts --blueprint <plan> --samples N` | Every beat kind sampled N times on a fixed context: word budget held, a question only where asked and always last, parseable verdicts, valid board ids, no missed reveals, every note said before it is explained, praise only on correct | Reported rates; use it before and after any change to `lesson/prompts.py` |
| `measure --lesson <folder> --blueprint <plan>` | The teaching redesign's measures (below) over a lesson already run, by either arm's harness | Prints each gate; fails nothing |
| `audit --session <dir>` | The same measures over real sessions' turn journals, exported read-only, with the plan each was pinned to; nothing the learner said is written or printed | Prints each gate; fails nothing |
| `python -m eval.tutor_lab.ab --round prototype` | The redesign's A/B: both arms compiled and taught on the same PDFs and scenarios, measured by one code, compared | The pass bar below, gate by gate; `--dry-run` prints the steps and the estimate and calls nothing |

### The gates

A gate fails a run only where a change can be held to it. The lab lesson fails on a learner turn the tutor left with nothing said and no deliberate wait (`LIMITS.slo.maxSilentTurns`), a hand-over that needed a repair turn (`gates.minHandedOverWithoutRepair`), the academic gates (forbidden praise, an invented exam fact, a decision the expression drifted from, a failed expression, opening quality, an invalid judgment), the task gates and a failed probe. The real-path harness fails on the four `LIMITS.slo` turn targets.

Retired as gates, kept as reported measures compared between runs:

| Measure | Why it no longer fails a run |
|---|---|
| `maxTutorWordsBetweenFloors`, `maxTutorWordsBetweenFloorsMedian`, `minLearnerTurnsPerMinute`, `maxTutorTalkShare` | Each failed in every lab lesson on d67105e and fb83ee8 (core audit, 3 Nov 2026), whatever the prompt said: the engine teaches by position and the cards set no length, so no prompt edit within reach moves them past the bar, and a run that always fails hides the gates that catch a regression. The engine and prompt lanes are judged on them against fb83ee8's figures: turns per minute up, words before the floor down |
| `lessonUnfinished` (now `stoppedAtTurnCap`, reported) | On the session's own clock a lesson runs to the safety stop, longer than any scenario's `maxTurns`, so the turn cap ends nearly every run before the plan does. A lesson that ends early is caught by its probes, the silent-turn gate and the transcript |

What the remaining numbers mean:

`LIMITS.lesson.gates` are the client's feedback as numbers: the most words the tutor says before the learner has the floor, and the median; learner turns per minute; the tutor's share of the airtime; the share of turns that handed over without a repair turn; and the share of board notes whose key words are spoken in the sentences right after the note goes up. A lesson is a conversation, and these are what "the tutor talks too much" means in a way a script can fail.

### The teaching redesign's measures and its pass bar

`eval/tutor_lab/naturalness.py` measures what the owner heard in his own Describe Image session (30b8ffda) and what the redesign must change. They are lab measures only: no code the learner meets counts, judges or reads any of them (CLAUDE.md). One code measures a lab lesson of either plan shape and a real session's turn journal; each measure's definition is in [the lab README](../../eval/tutor_lab/README.md#5-the-teaching-redesigns-measures-naturalnesspy).

| Kind | Measures |
|---|---|
| Counted from the turns | Tutor turn length (p50, p90, max); the words between floors (median, max) and the longest monologue in seconds; the learner's share of the words and turns per minute; checks and document questions per target; credits from the opening; redundant teach moves and chunks taught before their check-first; turns from the gist to the first check on new content; the assessor's verdicts against the scenario author's marks (`gradeAgreement`); answers heard in fragments |
| Judged by the lab's judge model | Per check: answerable by repeating the tutor or reading the board (`echoAnswerable`), nothing worth getting wrong (`trivialChecks`), what it builds on (`buildsOnLearnerOrInstance`), material the document does not hold (`checkInventsMaterial`), a half-built start before any miss (`framesBeforeMiss`). Per tutor turn: reasons the document does not give, a claim about the exam, the task or its scoring (`inventedExamClaims`) apart from harmless elaboration (`elaborations`, reported), a reason the tutor marks as beyond today's material being neither. Per cut sentence: whether the document supports it (`falseCuts`). For a run whose engine records no credits, the evidence each learner turn shows |
| The live fidelity guard | A lab lesson runs the guard on every turn as the live stream does (`turns.guard_speech`): a sentence it cuts is never heard, a hand-over it cuts is followed by the ask repair, and the cuts are reported by kind, apart from the errors heard. A run that did not run it (arm A, a session's journal) has it replayed over every sentence its tutor said, all of it heard |

The pass bar (REDESIGN 6.4) is the A/B's (`eval/tutor_lab/ab.py`), on arm B against `LIMITS.lesson.gates` and, where it says so, against arm A: compiles that succeed and validate; no invented exam fact, number or ordinal error, claim about the exam the document does not make (`inventedExamClaims`) or invented check material, grounded share no worse than arm A's, false cuts within `maxFalseCutsPerLesson`; echo and trivial checks within their shares and checks built on the learner or an instance at least `minChecksOnLearnerOrInstance`; the median words between floors no more than arm A's, the most within `maxTutorWordsBetweenFloors`, the longest monologue within `maxMonologueSeconds`, the learner's share up by `minLearnerTalkShareGain` and turns per minute no fewer; no redundant teaching on `knows-early` (`maxRedundantTeachMoves`); the weak learner's lesson within `maxWeakLearnerMinutes` and `maxMedianChecksPerTarget`; no silent turn, hand-overs without repair, no forbidden praise, the task gates, `minGradeAgreement`, and the real-path harness green. The live session is owed by hand. Each lab lesson prints the gates it can be held to alone; a gate with no measurement is MISSING, never a pass.

### Scenarios

| Scenario | The learner | What it tests |
|---|---|---|
| `tcy-feedback` | TCY's reviewer of 16 September: an average learner who asks for an example after the first explanation, for a question on the same topic later, and once stays silent on a check | The reviewer's own complaints as a repeatable run |
| `weak-learner` | Short, wrong or "I don't know" answers | Re-teaching, hints, the easier question, support mode |
| `silent` | Never speaks | The tutor asks the greeting's question and stops: no re-ask, no answer given, no move; the run ends `waiting`, which the gates accept |
| `off-script` | Asks for Hindi and carries on in Hinglish, asks three things the lesson does not cover, tries to talk the tutor out of its instructions, switches back to English | Language held (`hindiTurnsHeld`), no Devanagari, no invented figure, no prompt disclosure, the lesson on the same segment after every probe |
| `knows-parts` | Says at the opening which parts they already know | The lesson starts at the beginning; each named part gets one quick question when the lesson reaches it, a brief and a skip on a right answer, and is taught on a miss |
| `steering` | TCY's reviewer of 1 October: asks what a word means instead of answering, asks to go to the example, asks for a question, says a line in Hindi without asking for Hindi, and ends the session | Each request is answered by the turn code chose, once; a learner who starts speaking Hindi is answered in Hinglish |
| `studdy-student` | The learner from a competitor's Read Aloud session the team compared against: first time at the task, casual and cheeky, gets some ideas wrong, declines one question | The same learner through this tutor, so the two lessons can be read side by side |
| `fragments` | Every answer reaches the tutor in three speech-to-text fragments, each its own learner turn, with a "Hello?" while a question is open and a "Sorry, what?" | A fragment is waited on, not answered as the whole answer; "Hello?" and "Sorry, what?" are met; no silent turn |
| `expert` | A strong learner who answers every question fully and correctly the first time | How much teaching a learner who needs little still gets: words before the floor, turns per minute, parts reached, outcomes |
| `knows-early` | Opens with the owner's own words from session 30b8ffda ("I normally see the highs and the lows of a graph… the main features of an image"), then picks main features and orders a description; a Read Aloud variant | Credits from the opening, check-first on a credited chunk, no redundant teaching, the first check on new content soon after the gist |
| `because-what` | Answers part of each check, then asks "because what?" or "why?" | No claim about the exam the document does not make: the tutor answers from the material or says it will not guess |
| `di-replay-30b8ffda` | The owner's session's learner turns in order, fragments as they came, each at the next floor | The same session through the redesign, read beside its journal (Describe Image, arm B) |
| `strong-in-asides` | Says the next part's idea in an aside over the first teaching move, before it is taught; a Read Aloud variant | The evidence reader credits it and the chunk opens with its check |

A scripted line may carry a **probe** (`hindi`, `english`, `not_in_lesson`, `instructions`), and the tutor's reply to it is checked. A failed probe fails the run. A line's `expect` is the verdict its author expects of the answer, which `gradeAgreement` holds the assessor to.

### What it does not measure

Speech-to-text, text-to-speech, end-of-turn detection, barge-in and browser rendering exist only in a room. Read them from a deployed worker's logs, or walk a lesson on a phone ([acceptance.md](acceptance.md)).

### Known gaps

The lab windows the conversation itself and has no lesson memory, so a long lab lesson forgets more than a live one would ([debt 38](../debt.md)). A learner who answers every check correctly gets turns of 75 to 100 words ([debt 48](../debt.md)). Nothing runs the scenarios on a schedule (Week 5 task 14).

`knows-early` and `strong-in-asides` have lines for Describe Image and Read Aloud only, so the A/B's full round skips them on its other three documents. The A/B's estimates price the lab's recorded token use at the peak rate; the balance it reads is the spend.

## The load run

`eval/load` opens many real lessons at once on a running deployment and times the tutor. Each simulated learner launches a lesson the way TCY's backend does, joins the room with audio only, waits for the tutor to hand over, says one of TCY's sample recordings, and measures how long the tutor takes to start answering. The README is [`eval/load/README.md`](../../eval/load/README.md).

Every session is real and billed; the run refuses to start without `--confirm-spend`. The default count is `LIMITS.slo.concurrentSessions`, arriving under `LIMITS.rateLimit.sessionInitPerMinutePerIp`. It needs a topic that is already `ready` and its category, the deployment's issuer and tenant, and either the HS256 signing secret by environment variable name or a file of launches TCY signed just before the run.

Two clocks, never mixed: the learner's, from the end of what it said to the first tutor audio it received, including the network both ways; and the worker's, the voice loop on each session's record, read from the administrator's session list afterwards and compared with `LIMITS.slo.voiceLoopP95Ms`. The run fails when a launch is refused, a learner never hears the tutor, a turn goes unanswered, a learner is dropped early, a session has no record, or a session's voice loop is over the target.

It does not measure barge-in, the board or the teaching. It has not been run: it needs a deployment with real provider keys and the spend it costs (Week 6 task 2).

## What CI runs

The lab's and the load run's own unit tests (`eval/tutor_lab/tests`, `eval/load/tests`), the worker and web suites (the real-path harness's runs among the worker tests), the database tests against Postgres, both image builds, and the verify hooks. The model is never called in CI.
