# Board and three clocks

**No value appears on this page** — every threshold is a symbol in `packages/contracts/limits.json`.

## The split

| Thread | Job |
|---|---|
| Web Worker | Parse, validate, batch, expand freehand points. Never touches the DOM. |
| Main thread | Apply already-normalised commands inside a `requestAnimationFrame` slice. |

A tutor turn can emit hundreds of draw primitives. Parsing them on the UI thread competes with WebRTC audio decode, React commit and the character, and long tasks there mean audio underruns, missed barge-in and a mouth that drifts. So parsing runs off the main thread and applying is budgeted: at most `LIMITS.canvas.maxApplyPerFrame` commands and `LIMITS.canvas.maxApplyMsPerFrame` of work per frame. Overflow waits for the next frame; it never extends the current one.

Batch and payload ceilings are `LIMITS.canvas.maxCommandsPerBatch`, `LIMITS.canvas.maxPointsPerStroke`, `LIMITS.canvas.maxTextLength`, `LIMITS.canvas.maxTotalShapes` and `LIMITS.datachannel.maxEnvelopeBytes`. The worker validates; the adapter re-validates. Both, deliberately.

## Mandated file locations

Two paths are contract, declared in `LIMITS.paths`:

| Symbol | Role |
|---|---|
| `LIMITS.paths.canvasParser` | The parser worker. A static asset, so Next.js does not fold it into the main chunk. Classic worker syntax, for mobile browser reach. |
| `LIMITS.paths.threeClockSyncManager` | The queue manager that gates ink and mouth against the audio playhead. |

Moving either file means changing `limits.json` first.

## The closed draw-op set

`freehand` · `polyline` · `rect` · `ellipse` · `arrow` · `text` · `highlight` · `erase` · `image`

This is `LIMITS.enums.drawOp`. The adapter rejects anything outside it. An unknown op is a contract violation, not a feature request. A composite shape is a sequence of these ops, never a tenth op.

Shape ids are deterministic, so a batch delivered twice draws once.

## Release rule

`ThreeClockSyncManager.releaseVerdict` gates ink and character cues with the same test. A visual event is runnable only when **both** hold:

1. The audio segment named by its `audioSegmentId` has started playing.
2. Its `syncEpochUs` is later than the last barge-in epoch.

An event whose offset inside the segment is zero or negative runs at once. Otherwise it runs when the playhead, plus `LIMITS.canvas.skewEarlyMs`, reaches its offset; `skewEarlyMs` is the only permitted lead. Handwriting releases at word boundaries so it tracks speech; diagrams and tables release whole when the segment starts.

A tag whose `durationUs` is `0` announces a segment with **no audio** — a board drawn between spoken turns. It counts as playing the moment it is registered, so its ink commits at once.

Nothing is written while the start card covers the board. The card (`JoinLessonOverlay`) stays up from the page's load until the tutor's first word is heard (LiveKit's active speakers), and the worker writes the lesson's title as its greeting starts, on a silent segment. While the card is up `SessionShell` holds the release (`holdBoardForStartCard`, the same hold the learner's Pause uses): ink waits in its queue and nothing is dropped. When the card goes the release is given back, unless the learner has paused, and the pen starts with the hello. The title fixed over the board appears with it.

Ink written as the tutor speaks rides such a silent segment too, so its timing is the worker's (ADR-049). The voice measures where each sentence of a turn starts and ends in its audio. A board marker fires when LiveKit's synchronizer releases the first word after it; its operation waits on the board's own queue until the learner hears the marker's sentence: the sentence's start on the worker's playout clock, plus `speechOut.playoutLeadMs` for the trip from the worker's audio output to the learner's ear. A marker whose sentence the voice placed nothing for is published `playoutLeadMs` after it fired. A sentence the voice was stopped before draws nothing (`ink_unheard reason="cut before its sentence"`). A part's heading goes out in one batch with the first note under it. A marker's words run from its place in its sentence to the sentence's next marker, where the next ink is due, or to the sentence's end when it is the last (`SpeechMarkerTimeline.window`), capped at `LIMITS.canvas.inkSpanMaxMs`. Markers that stand side by side at one point of a sentence are written one after another, never at once: each waits its turn and is written over its equal share of those words (`TutorCaptionOutput`'s stacks). Each text row carries `revealMs`, its share by characters of its marker's words (or of its marker's share of them), so a batch's rows summed are the batch's window and the pen is free when the next note is due. Without `revealMs` the pen estimates from `LIMITS.session.slides.inkCharsPerSecond`.

The board has one pen (`NativeSvgCanvasApplier`). It writes a batch one shape after another, its rows, bullets, rings and rules with the hand's travel (`LIMITS.canvas.penTravelMs`) between them, a text's marks inside its time, and paces a batch with a window to end with it: every shape and every travel of the batch is written at one speed, the least from 1 that ends the batch with its window, at most `LIMITS.canvas.penMaxSpeedup`. When such a batch arrives while the pen is still busy with earlier ink by more than `LIMITS.canvas.penCatchUpMs`, the pen catches up first: the handwriting still running or waiting is sped up toward ending within `penCatchUpMs`, a row being written keeping the progress it has, and the batch starts as soon as that ink ends (`ink.catch_up` in the browser's ledger, with each retimed window and `catchUpMs`, when that ink now ends). Nothing is written faster than `penMaxSpeedup` times its own time, and no row drawn with its words faster than `penMaxSpeedup` times `inkCharsPerSecond`, so a pen that is behind writes faster and never jumps; a box (a table's cell, a flow's step) is ruled at `LIMITS.canvas.penBoxPixelsPerSecond`, faster than the pen writes, so a table keeps to the words that put it up; a batch with more ink than its words hold at that pace still runs past them, and the next batch catches up. Ink without `revealMs` keeps the pen's own pace. A picture is not handwriting and is never on the pen's queue ([Pictures](#pictures)).

Some text is shown before the tutor talks about it, the way a teacher puts a worked answer up and then walks through it: a task's model answer (with the key and the words the learner heard beside it), the material's own words the learner asked to see, and an example of the tutor's own. Code puts the first two up whole before the turn (`Beat.show_first`, `board_source.shown_whole`): each item's text rows carry `revealMs`, their share by characters of `LIMITS.canvas.showRevealMs`. The tutor's own example is a marker, `[[example: the example itself]]`, drawn in the tutor's own ink. It belongs to the words before it, not the sentence after it: it is drawn `playoutLeadMs` after those words are heard and written over `showRevealMs`, and the sentence after it waits `LIMITS.canvas.showLeadMs` before the voice says it (`voice_pauses`). At the very start of a turn it goes up with the first word. Notes, list rows, table cells and questions are written as they are said, by the rule above; a task's instruction and stimulus go up before its turn at the pen's own pace.

A step's example in words and a case in words that a check works on (a passage, a sample answer: always the document's own) are not put up before the turn. Each goes up when the tutor points the learner to it: the card offers it by its own id (`LessonEngine.offered_examples`, `Beat.examples`; `LessonEngine.offered_cases`, `Beat.cases`), the tutor begins the sentence that points to it with that token, so nothing says it is up there before it is, and it is written as that sentence is heard, by the rule above, under its own part's heading. A case's sentence comes right before the question on it, so the case is right above its question. An example the tutor writes (`[[example: ...]]`) in the plan's example's own words is that example. An example the turn never pointed to is not drawn (`example_unsaid`), so nothing the tutor never named stands near the case a question asks on. A case the turn never led to goes up right before the question line as the question is asked, and when no question line goes up (a check put as an instruction, a hand-over cut) at the turn's end, before the floor is the learner's (`LiveLesson._put_owed_cases`, logged `case_owed`).

A turn heard to its end taught its chunks. Their board items it wrote no token of, for the item or any of its rows, go up whole by code under their part's heading before the floor is the learner's: right before the case the turn leads to, else right before the question line, else at the turn's end (`LessonEngine.owed_board`, `LiveLesson._put_owed_board`, logged `board_owed`), so the board holds what was taught and nothing stands between a case and its question. A turn the learner spoke over taught nothing yet: its chunk's next card lists the items as still to write.

`syncEpochUs` is Unix-epoch microseconds as a decimal string; the value exceeds `Number.MAX_SAFE_INTEGER`. Targets: `LIMITS.slo.inkAheadP95Ms`, `LIMITS.slo.mouthAheadP95Ms`, `LIMITS.slo.productLockstepMaxMs`.

## The board document

The worker publishes through `ContinuousBoard` (`workers/agent/src/tutor_agent/continuous_board.py`). Headings, notes and diagrams append to one document; capacity checks keep the earlier ink. Additions publish with `replace=False` under a silent audio tag. In a `LessonEngine` session the notes are pre-written in the blueprint and revealed by id as their words become audible. Nothing drawn advances the lesson cursor.

`SessionShell` mounts the continuous `<Board>`, the Reading area and the active question. Reading shows the approved passages for the current step; tutor notes carry the explanations and examples. Notes, structured visuals and lesson images share the board document. Camera controls move the viewport; they never erase material or change the cursor. `BoardHand` draws the writing hand at the writing front.

A lesson question goes up once, as its ask mark is heard, as one line in its own ink, labelled "Question:", on a row of its own under the heading of the part it asks on. It is the question written short while the voice asks it whole: the tutor writes the line in its mark (`[[ask: its board line]]`, `prompts.ASK_LINE`), what the learner must answer in the question's own words, with no case, lead-in or instruction on how to answer. Code holds the line to fidelity and to the board's width (`board_speech.board_question`): every word of it but a function word or a question word is a word of the asking, and a line wider than one row of the notes column (`continuous_board.note_rows`) goes up only when the asking's question sentences are no shorter. A line with a word of its own, or written over nothing asked, is refused (`ask_form_refused`). Without the tutor's line, the line is the asking's question sentences, and an asking in instructions goes up whole. Code cuts no sentence short and reorders or adds no word: the line is the tutor's words, or whole sentences of the asking. The check opens on the whole asking and the answer is graded against it; the notes print the line as the check's Quick check. Asked again, or when a hint ends on the piece still missing, nothing new is written: the pen highlights the line's first `LIMITS.canvas.questionPointWords` words. A check-in or a personal question is never written.

The camera's home is the newest content on the board: the line being written, or a picture put up after the lines still being written (it stays home until content delivered after it starts). A pen mark on earlier content (a batch of strokes only, such as a highlight, ring or pointer box, that lands on a note written before it) is a glance: the camera holds on it until `LIMITS.canvas.cameraGlanceHoldMs` after it is drawn, then goes home, and new content takes it home at once. On a phone a mark stays in the note it marks and notes read in page order; a tap leaves the camera following, and after a scroll it follows again once the reader has let go for `LIMITS.canvas.followIdleResumeMs`. A question asked on a case already up (its words, or its picture) names where the case begins: each of its text rows carries `caseTop`, the board y of the case's first line or of its picture (`ContinuousBoard.top_of`, `LiveLesson._case_top`). While that question is home, home is the case and the question together (`cameraFocus` `hold`, `caseRegion`): the camera scrolls the least that shows both, or puts the case at the top of the view when the two are taller than it (`holdScrollTop`; on a phone, from the case's note to the question's), and keeps them there while the learner answers, until new content starts. A pen mark is still a glance and comes back to them. A case that is a picture (an image drawn at the `caseTop` the line names, `questionPicture`) is held with its question only when the two fit in the view; when they do not, the camera follows the question (`heldAim`), and while the picture is out of view a small copy of it stands beside the question, under it where nothing is written while it is open, or over it when there is more room there (`QuestionPictureCopy`, placed by `pictureCopyPlace`). The copy shows the picture the board already put up, from the same bytes; a tap enlarges it. It hides when the picture comes into view, when the learner scrolls the question away, and when new content starts. A question whose case has other ink between it and the question (a note of the tutor's own written after the case, a check asked again further down) also points back at it: right after the question's own ink the pen highlights the case's first `LIMITS.canvas.questionPointWords` words (`LiveLesson._case_behind`, `ContinuousBoard.point_at`). A case right above its question gets no mark.

The board is read-only for the student. It loads an image only by same-origin `assetId`, never by URL. It renders approved projections and assets; it never parses a PDF.

The board is cleared once in a lesson's life, and only at the learner's request to start the
lesson again. The model reads the request (INTENT `restart`); the turn that agrees draws
nothing, and before the first step's heading goes up, in that same turn, the worker clears
the document (`ContinuousBoard.clear`: one `erase` of every shape it drew), starts over what
it drew and offered (headings, lesson images, the recordings on the screen, a list left
part-written) and rewinds the lesson cursor to the first step (`LiveLesson._reset_board`).
The restarted lesson's headings, notes and images go up again on the clean board, none
refused as already there. The browser treats an erase that empties the board as a new
board: the camera returns to the whole board and the pen starts at once, as `clearBoard()`
does. A checkpoint carries `boardEpoch`, so a worker that takes over between the request
and the clear clears once. A request to hear the tutor's last words again (INTENT `again`)
draws nothing: code says them once more.

## Pictures

A lesson picture is put up, not handwritten. Its bytes are fetched once, when its `STROKE_BATCH` arrives (`prefetchLessonImage` in `lib/media/lessonMedia.ts`): one request to the private, no-store asset route, kept as a Blob, decoded, and shown by the board's `<image>` from that same object URL; the session's teardown revokes it. When its batch is released the picture starts at once: it never waits behind the pen and never holds it, so an instruction still being written above it does not delay it and the line after it starts where it would have. It fades in over `LIMITS.canvas.imageFadeMs` the moment its bytes are here, and the hand has nothing to do for it. Nothing is written over it: its name is its alt text.

Once its decoded bitmap is on the learner's screen the board sends `media_ready` for its `assetId`, whatever the lesson cursor has done since; `media_error` when it could not be loaded (the frame then says so and offers Retry) or is not on screen (a hidden tab). The voice waits for that receipt: the first audio of the turn that shows the picture is held until it arrives, at most `LIMITS.session.media.readyWaitMs` after the picture went up ([agent-worker.md](agent-worker.md#teaching-lessonengine)). So "the graph below" is said with the graph on the screen, below the instruction that names it.

### Rings inside a chart

The tutor's pen can ring a feature inside one of the document's chart pictures (a bar, a pie's slice, a line's point, a key item) as it says why that feature matters: `[[ring: its name]]`, written right before the words about that feature. The mark is silent, like a board token: its name is never said, and the ring is drawn as the words after it are heard. Only bar, pie and line charts are ringed; a diagram, a map, a process or a photo is never ringed, and the tutor highlights a line about it instead. Where each feature is was worked out when the lesson was prepared and stored with the picture in the plan (`media[].chart`: its kind, its size in pixels and each confirmed feature's name and box as fractions of the picture; [tutor-brain.md](tutor-brain.md#31-understanding-the-media)). The card lists the features of a chart the turn talks through by name, never on a card whose question works on the picture. A ring whose sentence, after the mark, does not say what tells its feature from its neighbours (a grouped bar's series, a slice's or a key item's label: `chart_rings.ring_words`) is taken out before the sentence is spoken and logged `ring_unsaid` (`chart_rings.rings_unsaid`, `LiveLesson._rings_said`): a ring on the camping bar over words about caravans is worse than none. The ring is an `ellipse` draw op, no new contract: `LiveLesson._ring` resolves the name against the charts on the board, the latest drawn first (`ChartLayout.feature`, case and punctuation aside), and `ContinuousBoard.ring` places the ellipse in the picture's frame where the browser draws it (`chart_rings.ring_stroke`: the picture fitted whole in its frame at its own aspect ratio and centred, as `preserveAspectRatio="xMidYMid meet"` draws it; the box grown by `LIMITS.canvas.ringGrow` of its size, at least `ringMinPad`, kept inside the picture, `ringStrokeWidth` wide in the tutor's red pen). A strokes-only batch on the picture stays with the picture's reading group on a phone. A name no chart on the board has, or a chart that is not up, draws nothing and is logged (`pen tool=ring placed=no reason=...`, `board ring not placed`); a feature already ringed is not ringed again. The copy of a picture that stands beside its question when the picture is out of view (`QuestionPictureCopy`) shows no rings.

Headings, note text and visual titles have document content identities. A new step or
board item id cannot rewrite existing notes. A heading is refused only when its words
already stand over the newest content (the latest heading, or a note or visual title
written under it): a part or task the lesson comes back to gets its own heading again,
never the last one's (`ContinuousBoard.section`, checkpointed). A heading is set apart by
its size, with no highlighter swipe. A pen mark on words already marked the same way
draws nothing (`mark`, logged `reason="already marked"`). A pen mark on words already
written (a highlight, a ring, an underline: `mark`, `point_at`) carries its line, where the
line was drawn and the phrase's place in it (`on`); the browser measures the phrase in a
hidden copy of the line in the board's own face and lays the stroke there
(`anchoredStroke`), the worker's character-width estimate standing only until the
measure comes. Distinct visual bodies with the same title
keep their bodies under the existing title. Questions retain step scope. Checkpoints
save unfinished visual parts and their reserved positions, so recovery adds the remaining
ink in place. Older checkpoints retain committed visuals without appending them again.

A progressive item is complete only when its pieces are written, not when its title is
written. A list, flow, table or diagram goes up whole in the turn that says it, however many rows
it has, each row as its token is spoken; no count refuses a row the voice said. The notes
of a chunk said in passing (`Beat.whole`) go up whole with their one token, every row at
once, each as the words of the sentence or two that say that note are heard (the card asks
for each token right before its own words, never two side by side): the engine marks every piece
written (`LessonEngine.reveal`), the live board draws the item whole, no row is written
apart, and no row is owed a sentence of its own. One said already in part is finished
piece by piece, as it was begun. What is
said and what is written sync: a row token the tutor's own sentence follows draws its row
with that sentence, and so do row tokens back to back before one sentence, each row going
up with it, one after another over the sentence; the card asks for each row's token right
before its own words, so short rows said in one sentence go up word by word; a bare row token (another kind of token at once, or the end of the turn) draws
nothing, is logged `row_unsaid`, and code says nothing for it. While an item is the one
being written, a sentence that says the words of one of its unwritten rows (all the row's
content words, any order, case free) draws that row with that sentence as its token would
have, logged `row_said` (`board_speech.RowWriter`); a row token the model wrote takes
precedence. A visual's title is the document's own words for that list or nothing; an
untitled visual draws its rows straight under the heading already on the board, with no
empty line. Headings are the document's own: a segment's heading is the one that opens its
paragraphs, word for word, and a segment with none draws no heading. Teaching cards exclude
committed pieces: the card of a step whose item was left part-written lists only the
pieces still to write, never its title or a piece already up. Missing notes from completed
teaching steps do not create a catch-up explanation: an item a turn heard to its end taught
and never wrote went up whole by code before the floor was the learner's (above).

## A diagram

A **diagram** (`workers/agent/src/tutor_agent/diagram.py`, `LIMITS.enums.boardKind`) is a small labelled figure for what a list, a flow or a table cannot show: the forces on a body, a cycle, a Venn diagram, a labelled triangle or structure, a process that branches or loops, a graph sketched on axes. It is laid out by the worker into the closed draw-op set, so it needs no envelope of its own. The compiler writes it on a fixed grid (`LIMITS.canvas.diagram.gridWidth` by `gridHeight`, y growing down) as shapes (`LIMITS.enums.diagramShape`, each with an id, a centre, a size and a short label, `labelAt` from `LIMITS.enums.diagramLabelAt`, a polygon's corners and sides optionally named), connectors between shape ids or points (an arrow or a plain line, with a label at the middle), force arrows out of a shape (a direction from `LIMITS.enums.diagramDirection` or degrees, a length, a label), free labels at a point, and axes with names, ticks and plotted points or lines. What the board refuses is physical only (`diagram_problems`): an id a connector names that the figure lacks, a position off the grid, ends that touch, an arrow that runs off the grid, a label or an element count over its cap in `LIMITS.canvas.diagram`. A figure the board refuses, or one that writes a number the document does not give (a label or a tick: `BoardItem.texts`), is sent back to its author once and then dropped with a plan warning, like any board item.

The worker scales the grid evenly onto the board, centres the figure under its title and draws a rect, triangle or diamond as a closed polyline, a circle or ellipse as an ellipse, a dot as a filled ellipse, a connector as an arrow (its head is the arrow op's) or a line, force arrows in red, and each label as text placed where it crosses no stroke and no other label: inside its shape when it fits, else beside it; a force's label past its tip; a connector's beside its middle; corners and sides outward. Its frame is as tall as the figure needs (`diagram_figure_height`). The figure goes up in pieces like a list: its title token writes the title and the axes, then each labelled part (shapes, then plots, then connectors and force arrows, then free labels) by its own token, `[[id.n]]`, stroke first and words after; an unlabelled connector goes up with the later of the shapes it joins. The card lists each part's token with its label and asks for ONE sentence that names that part as it is drawn (`prompts._diagram_line`); `RowWriter` draws a part whose label the tutor says, and the tutor's pen (`[[highlight: ...]]`, `[[circle: ...]]`) marks a diagram's labels like any written line. The notes sheet lists a diagram's labelled parts under its title. `python -m eval.tutor_lab.render_board --blueprint plan.json --out DIR` draws every diagram of a compiled plan to a PNG, op by op.

A figure is also drawn on request during a lesson (`workers/agent/src/tutor_agent/lesson/figure.py`). When the learner asks the tutor to draw or show something (an intent of `question`), or a figure shows what it is explaining better than words and the card gives none, the turn says in one sentence what it will draw and writes `[[figure: what it shows]]` (rule 7 of the board rules in `TUTOR_SYSTEM`). The mark is silent and draws nothing itself. As the sentence that carries it is released (`LiveLesson._figure_from`), the lesson's own model writes the figure on a private call (`figure.author_card`, under `compiler.FIGURE_SPEC_RULES`, the rules a planned figure is written by), and code checks it as it checks a plan's (`blueprint.board_problems`), with one more try for what the board could not draw, both within `LIMITS.canvas.diagram.liveAuthorSeconds`. The turn after is the live session's own (`FIGURE_BEAT`, never the engine's): its card (`prompts.figure_card`) lists the figure as `fig<n>` with its parts' tokens, drawn as the tutor names each part, like a planned figure, and the lesson then goes on where it was (`LiveLesson._carry_on`, `_go_on`). A turn that asks for a figure and ends on no question hands over nothing (`handover_held`), so its last line is never taken for the question: the ask repair puts the question after the figure. A turn that did end on its question has asked it, and the figure turn hands it back in a few words. A figure not written in time is said in words, its key words as notes (`prompts.figure_lost_card`). The learner's turn drops a figure still being written, and none is drawn in a task.

## Barge-in invalidation, in order

On `BARGE_IN`:

1. Pause remote audio immediately.
2. Drop queued stroke batches whose `syncEpochUs` is at or before the barge-in epoch.
3. Drop queued character cues on the same test.
4. Abort in-flight parse jobs in the worker.
5. Set character state to `listening`.
6. **Do not** undo committed shapes from segments that already finished.

Step 6 is the one that gets broken. Committed ink is what the student was taught; wiping it turns an interruption into a punishment. The lesson cursor is the worker's business ([livekit_agents.md](agent-worker.md)); this page owns only the client-side invalidation of queued visuals.

## Microphone

The learner's microphone is open all lesson, so they can cut in at any time; what the mic shows is whose turn it is (`ListeningMic`, `micCue`). While the tutor speaks, thinks, writes or judges it is plain. While the tutor listens (`TURN_STATE listening`, or `interrupted` while the learner speaks over it) it carries a soft teal ring and says "Listening". When the tutor has handed the floor to the learner (`TURN_STATE listening` with `learnerTurn`: a question of its own open for their answer, or a task listening for their attempt) it fills teal, its ring breathes slowly and "Your turn" shows under it; muted then, it breathes red and says "Unmute to answer". `learnerTurn` lasts until the next state that is not `listening`. With reduced motion the rings stay still. The words sit in a polite status region the mic button points to, so a screen reader hears "Your turn" once.

## Character

`CharacterStage` draws the tutor as TCY drew her, head and shoulders, with a sprite mouth over her lips; nothing is cropped or clipped. Speaking is shown by a blue glow on the figure that swells with the voice, thinking by a gold pulse (CSS on `.lesson-avatar`, keyed on the character state and `TURN_STATE`). The states are `LIMITS.enums.characterState`: `idle`, `listening`, `speaking`. The character's state is driven only through `CHARACTER_CUE` and the release rule above; a runtime with its own clock would drift ahead of the audio. The character profile is fixed for the session.

The face is the rest frame of the viseme sheet TCY drew ([character-artwork.md](character-artwork.md) was the brief; the delivered set is twelve Preston Blair shapes, `AEI BMP CDNSTXYZ CHJSH EE FV GK L O TH U WQ`, with `BMP` as rest). `scripts/build-character-sprites.mjs` measures the mouth box across the frames, scales the whole rest frame and cuts the mouth strip (`apps/web/public/teacher-avatar.png`, `teacher-mouths.png`) and writes the frame's size and the strip's placement to `apps/web/lib/character/mouthSheet.json`. A tenant portrait from the asset store has no sheet and gets no mouth.

The session voice returns no word or phoneme timings, so a `CHARACTER_CUE` carries no `visemes` and the mouth is chosen in the browser from the audio the learner hears: the voice meter (`apps/web/lib/ui/useVoiceLevel.ts`) reads each frame's loudness and low, mid and high band shares from the same analyser that drives the halo, `apps/web/lib/ui/lipSync.ts` picks a shape (loudness opens the mouth, low-band weight rounds it, high-band weight shows teeth) and a sequencer applies `LIMITS.character`: `minVisemeMs` before a shape may change, a relief shape after `maxVisemeMs`, rest after `returnToRestMs` of silence, a `transitionMinMs` cross-fade between cells. Shapes come from sound already at the speaker, so the mouth trails the voice by a frame and can never lead it. The mouth moves only while the character is `speaking`, so a cue the gate has not released shows no mouth. Should a cue carry visemes, `applyVisemes` plays them as a timed track from the release instant, clamped the same way, and the meter's shapes are ignored until it ends.

Every track is metered in the page's one `AudioContext` (`voiceAudio` in `useVoiceLevel.ts`), which the Join tap creates and resumes inside the gesture; the shell asks it to run again once the microphone is live and whenever the voice starts playing, and the meter on every user gesture. The voice track arrives seconds after the tap, and a context made then starts suspended on Safari, on iOS and in embedded web views. The meter tells the controller whether it hears the voice (`setVoiceMeter`): its context is running and sound has reached its analyser. Until it does, and whenever the context stops running (iOS's `interrupted` included), the mouth is read from the words: each tutor caption adds the words that have just become audible (the worker releases them with the voice's playout), `lipSync.ts` shapes each word from its letters (`shapesForWord`), and the controller plays those shapes in turn, each for `LIMITS.character.wordVisemeMs`, the next caption's words replacing what is left. A meter that starts hearing takes the mouth back at once. With `prefers-reduced-motion: reduce` (Windows reports it whenever its animation effects are off) the halo shows a steady glow and the mouth still moves. The browser console says which source moved the mouth (`mouth.source`), whether the meter hears (`mouth.meter`), and why the mouth was held shut or the meter could not run (`mouth.blocked`: `notSpeaking`, `ended`, `noSheet`, `context`, `noWebAudio`, `analyser`).

## Captions

The worker decides when a spoken word is released. Each release sends the browser only the words it adds, placed at their `offset` in the caption the browser holds for the utterance (`EnvelopePublisher.publish_caption`, `placeCaption` in `LiveCaptions.tsx`); the first caption of an utterance and its final one are whole, so the line always ends on the exact words. The browser fits received words into pages using the actual font and available width. New words fade in; page and utterance changes crossfade without buffering or predicting text. A completed line fades after its readability hold, and an expired line cannot hide the start of a new utterance. Motion and line limits are `LIMITS.datachannel`; a reduced-motion preference disables the animations.
