# Product overview

Shiftora's tutor is a spoken one-to-one lesson in whatever subject a published document teaches: mathematics, the sciences, finance, data science, programming, a language, literature or exam preparation, taught by an expert tutor of that subject. A learner starts it from Shiftora's home page, or taps a topic in a partner's study planner such as TCY Online's, and the lesson opens on their phone; it takes the time the document needs, about thirty minutes for most. The tutor speaks, writes on a board while it speaks, asks questions, judges the answers, and can be interrupted and talked to at any time. It teaches in English, Hindi or Hinglish, switching when the learner asks.

It is not a learning management system, a chat window or a video. It is one lesson, taught from one PDF that TCY wrote, by a tutor whose every decision about progression, grading and praise is made in code.

## Who is involved

| Who | Does | Through |
|---|---|---|
| TCY's curriculum team | Writes one PDF per topic, in teaching order, with the questions to ask and their answers, and links each recording and image where it belongs | [integration/production-pipeline.md](../integration/production-pipeline.md) |
| TCY's backend | Publishes each PDF once, and launches each student with a signed token | [integration/](../integration/README.md) |
| The student | Taps a topic, allows the microphone, and talks to the tutor for the length of the lesson. Downloads their notes at the end | The session page |
| TCY's administrator | Reads and exports what each session cost, and erases a learner's data on request | `/admin/costs`, the privacy routes |
| Whoever runs the host | Installs, upgrades and watches the stack on one Linux machine TCY owns | [operations/](../operations/deployment.md) |

## What the client checks

Acceptance is ten checks. Nothing else counts, and nothing is faked to pass one. How each is proven and where it stands is [quality/acceptance.md](../quality/acceptance.md).

1. Launches from the study planner with the right topic and lesson plan.
2. Teaches the lesson, writing progressively while speaking.
3. The character shows it is speaking: a blue ring runs around the portrait while the voice plays, a gold one while the tutor thinks.
4. Answers a follow-up question sensibly.
5. Can be interrupted and resumes without restarting.
6. Asks a question, judges the answer, corrects or hints or allows a retry.
7. Accepts an uploaded file and uses it.
8. Switches English to Hindi without losing the lesson.
9. Student downloads notes and summary.
10. Administrator sees and exports the session cost.

## How a lesson comes to exist

A lesson is one PDF, published once and prepared once. Preparation reads the text, transcribes each linked recording, describes each image, and compiles the document into a pedagogical plan: learning targets ordered by what depends on what, each with an observable capability, its teaching chunks (the idea in plain words, board notes, and real instances from the document), what each check must verify and the observable signs of a good answer, and the document's own questions and tasks word for word. The tutor writes each check in the moment from that plan, never a question of its own invention. The plan is stored and never changes. Every learner of that lesson is taught from the same plan, and a session stays on the version it started with even if TCY publishes a new PDF mid-lesson.

The teaching itself is a conversation: one idea, then the learner speaks. What the learner says or shows changes the next turn: an idea they already showed is not taught again, one they claim is checked first, a miss meets a hint built from the material, and the check is built on their own words. [teaching.md](teaching.md) explains it; [lesson-flow.md](lesson-flow.md) walks one session from launch to record.

## What it will not do

The upload boundary: a photo, a screenshot, a short PDF or typed text is session input. Handwritten-question recognition, interpreting a student's drawing and maths extraction are out.

Phase 1 excludes maths and subject-specific extraction, quiz generation and adaptive difficulty beyond the plan's own branches, personalisation from earlier sessions, practice and remedial modes, mistake analytics, any language beyond English and Hindi, dashboards beyond the cost view, student drawing tools, session replay and video export, band or score prediction, CEFR, spaced repetition and native apps. The full list is in [architecture.md](../architecture.md#not-in-phase-1).

The tutor never invents exam content. When the lesson does not cover a factual question, it says so and offers no guess. It never congratulates a wrong answer. It never shows the browser an answer key, a PDF address or a provider key.

## The stack in one paragraph

A self-hosted LiveKit server carries audio and a data channel between the student's browser and a Python agent worker, which runs the speech pipeline (Sarvam Saaras in, DeepSeek as the model, Rumik Mulberry out) and the lesson engine. A Next.js web app owns authentication, lesson publication, the session page, records and the admin view, backed by Postgres, Redis and S3-compatible storage. Everything runs on one host that TCY owns. The browser holds no provider key, and the worker holds no database. [architecture.md](../architecture.md) is the record.

## Where it stands

The code side of the integration is complete and self-verified. It has not run on TCY's host, and joint acceptance on staging has not happened: [integration/integration-status.json](../integration/integration-status.json) records `deployed: false` and `jointProductionAccepted: false`. What is built but not yet proven, and what is specified but not built, is in [debt.md](../debt.md) and the [open task list](../contributing/tasks/open.md).
