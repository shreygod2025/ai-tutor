---
name: tutor-behaviour-fix
description: "How to work on the tutor when something it says, asks, writes or does is wrong (a TCY feedback point, a live complaint, a transcript excerpt). Use for: 'the tutor repeats the heading', 'it skipped the method', 'it asked that four times', 'why did it say TONE', 'TCY point 7', or any complaint about a lesson."
metadata:
  version: 2.0.0
---

# How to work on the tutor

## Rely on the model

- The tutor's behaviour, what it says, how it asks, how it reads the learner, how it grades,
  is the model's job. It is told in plain words on its card
  (`workers/agent/src/tutor_agent/lesson/prompts.py`, compiler prompts in
  `lesson/compiler.py`). When the behaviour is wrong, change the words it is told.
- Never add a regex over the learner's words or the tutor's speech. Never add a word count,
  a sentence count, a similarity threshold, a word list or any strict limit to make the
  tutor say less, say more, ask more, write fewer lines, or to decide what the learner
  meant. Every one of these that existed was found, in a live session, cutting or refusing
  something good. If you find one, it is a bug: delete it and put the sentence on the card.
- Code keeps two things only: fidelity to the PDF (the document's words, its questions,
  its keys kept secret until the reveal, nothing invented, nothing drawn that was not said)
  and physical limits (transport, providers, the renderer, audio timing).
- Fix the mechanism for every lesson. Never a rule about a graph, an image type or a topic.

## Reproduce before you fix

- Never fix from the description. Find it in the logs first.
- A live session leaves three files in `TUTOR_DEV_TRANSCRIPT_DIR`: `transcript-<session>.md`
  (what was said), `board-<session>.md` (the board as the learner saw it, every refusal
  inline, headings with nothing under them counted) and the worker log, read with
  `python scripts/brain-trace.py <log> --session <id>` (`--board`, `--speech` for every
  stop in speech and why).
- A lesson-shape problem (parts skipped, lists repeated, facts invented) reproduces in the
  lab: `python -m eval.tutor_lab pipeline --pdf <pdf> --runs 1 --name <n>`, then
  `python -m eval.tutor_lab lesson --blueprint tmp/tutor-lab/pipeline/<n>/blueprint-1.json
  --pdf <pdf> --scenario <scenario> --name <n>`. Read the quoted lines in
  `tmp/tutor-lab/lesson/<n>/result.json`, not only the numbers. The lab has no audio and
  no board renderer; those need the live files.
- If the logs do not show the thing, logging is missing. Add the brain event or ledger line
  first, run it again, then fix. A fix without a log line that proves it is a guess.

## Nothing is sacred

- A test, a limit in `limits.json`, a validator, a card, a base design: if it forces the
  wrong behaviour, change it. Do not work around it, do not add an exception beside it.
- One issue at a time, one test each, on a generic fixture. Then `npm run verify`,
  `npm run typecheck`, the worker and lab suites. A compiler change bumps `compilerVersion`
  so stored plans recompile.
- Docs state what is now, never what changed.

## Test it live

- The lab is the gate. The live session is the product. Every fix that looked right in the
  lab and was not tried in the browser came back on the next live run.
- After a change, start the stack, upload a PDF, teach through it with the microphone, with
  normal room noise, interrupt it, pause it, give a wrong answer, ask a side question, say
  nothing for a while. Then read the three files. That is where the product gets better,
  and it takes fifteen minutes. Do it.
