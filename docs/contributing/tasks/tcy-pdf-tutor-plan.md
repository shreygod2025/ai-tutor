# TCY PDF tutor: implementation baseline

> **The plan as written, 13 September 2026.** The core of this plan landed as ADR-033 and ADR-040; the research, migration ledger and runtime-v3 pack it cites were deleted once they did. It is kept as the record and is not a statement of the code. What is true now is [architecture.md](../../architecture.md); what remains is [open.md](open.md).

Defined 13 September 2026. **Status: delivery plan with implemented core and gated later waves.** ADR-033 supersedes earlier extraction/browser-handoff choices. Source JSON, native PDF preparation, review, v3 ticket launch, initial task profiles, checkpoint recovery and metering are implemented. Complete IELTS/PTE coverage and TCY production acceptance are not implied. [Current support](../../integration/integration-status.json) remains separately verified.

Build a shared lesson preparation system and a task-aware live tutor. TCY authors curriculum once in a PDF; our service converts it into an approved, immutable package. Each student gets a private tutoring session using that package, a task-specific teaching strategy and code-controlled assessment.

The initial exam baseline is IELTS Academic and PTE Academic. Shared IELTS Listening/Speaking families can be reused where their specifications agree; IELTS General Training Reading/Writing and PTE Core need explicit variant profiles before admission. This is an implementation default, not evidence that every variant has been requested or supported.

This document fixes component boundaries, initial infrastructure, retrieval strategy and delivery order. Parser tuning, quantitative budgets and client-owned deployment values are measured or configured within those boundaries. Their calibration does not require another architecture exercise.

## Authority and existing work

Use this plan for what to implement next; [architecture.md](../../architecture.md) for decisions/invariants; the [handoff index](../../integration/README.md) for external contract status; and [limits.json](../../../packages/contracts/limits.json) for runtime thresholds, enums and path templates. The research notes and migration ledger this plan drew on are no longer in the repository.

Existing foundations include signed structured-v2 admission, durable authorized launch context, the live voice/board loop, basic choice/text controls, media handling and code-owned praise. Source handoff, plan metadata and guide-cache identity have targeted fixes. The verification record of 13 September counted 80 contract, 290 web and 370 Linux worker tests; those are regression results, not PDF or live TCY acceptance.

Executable production-shaped schemas, authoring PDFs, preparation workers, review UI/API, v3 source admission, private asset resolution and core task-specific coaching now exist. Later task families and real TCY acceptance remain the uncompleted scope. Historical regression counts above are retained as a baseline; use current verification for this increment.

## Target architecture

```mermaid
flowchart TD
    TCY[TCY backend: one PDF revision and audio links] --> API[Next.js material registration]
    API --> DB[(PostgreSQL: materials, jobs, reviews)]
    DB --> PREP[Isolated Python preparation worker]
    PREP --> COMPILE[Extract structure, resolve media, compile tasks]
    COMPILE --> STORE[(Private immutable PDF, media and package artifacts)]
    COMPILE --> REVIEW[Curriculum review of exact candidate]
    REVIEW --> READY[Approved package registry]
    STUDENT[TCY backend: signed student JSON plus PDF source link] --> LAUNCH[Next.js authorization and launch transaction]
    READY --> LAUNCH
    LAUNCH --> SESSION[Durable session binding and dispatch intent]
    SESSION --> AGENT[Existing LiveKit Agents tutor]
    READY --> CONTEXT[Allowed current-step context]
    PROFILES[Versioned task profiles] --> CONTEXT
    CONTEXT --> AGENT
    AGENT --> UI[Voice, progressive board, question and media]
    UI --> ANSWER[Student response or interruption]
    ANSWER --> CONTROL[Code-owned attempt, assessment and progression]
    CONTROL --> AGENT
    CONTROL --> PROGRESS[(Private progress, notes and usage)]
```

### Decisions for implementation

| Concern | Baseline decision |
|---|---|
| Live stack | Keep Next.js 15, self-hosted audio-only LiveKit, LiveKit Agents, Sarvam speech, configured Gemini conversation and native SVG board. |
| Shared preparation | Add a separate Python materials worker/container. It prepares reusable content outside the live voice process. |
| Job coordination | Use durable PostgreSQL jobs, short claim transactions, leases, heartbeat and generation fencing. Keep existing Redis for its existing replay/rate-limit responsibilities. |
| Storage | Use the existing S3-compatible StoragePort with a separate material namespace and explicit immutable-write enforcement. Session uploads retain their own lifecycle. |
| Extraction | Native pypdf/PDFium plus the deterministic labelled-template compiler (ADR-033). Ambiguity is a review/correction finding. A model/OCR path requires a later corpus gate; it is not a hidden runtime fallback. |
| Content admission | Required inventory, answer evidence, media, supported profile and reviewer approval must be complete before readiness. |
| Runtime grounding | Exact current-step and task-reference lookup first. Add scoped section/lexical lookup for doubts. No vector database, embedding pipeline or reranker in the initial release. |
| Teaching | Platform-owned, versioned task profiles select teaching strategy, response control, evaluator and evidence/disclosure policy. |
| Assessment | Objective answers and task constraints are checked in code. Productive tasks use separately validated formative rubrics when enabled. No official IELTS/PTE score or band prediction. |
| Personalization | Student history, attempts, assistance, language, cursor and cost stay in the private session. They do not modify the shared package or enter shared guide caches. |
| Migration | Retain v2 until the new path passes acceptance; admit only explicitly enabled, approved v3 revisions. Unsupported PDF content cannot fall back to guessed HTML/JSON lessons. |

PostgreSQL documents `SKIP LOCKED` as useful for multiple consumers of queue-like tables. Claim a job and commit before acquisition/rendering; locks are not held through model calls. Leases and stale-writer fencing still require application code. This is a queue implementation decision, not a claim that a SQL clause provides an entire workflow engine. [PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html).

Docling remains a researched alternative if future unstructured/OCR requirements justify it; the initial compiler does not depend on it. Selected parser versions and the actual authored PDF corpus must pass verification before publication. A fixed architecture does not imply arbitrary-PDF extraction accuracy.

## What TCY provides

**At publication:** one finalized PDF for one lesson, with ordered units/steps, passages, questions, answer appendix, original visuals and labelled HTTPS audio links. The backend submits the runtime registration format (since replaced by `POST /api/lessons`, [lesson-v1.md](../../integration/production-pipeline.md)), containing identity/version and `pdf.url`/`pdf.sha256` plus an optional server access-profile ID. TCY does not need to author our private internal question bank.

**At student launch:** TCY's backend sends `platformToken` plus `launch`, with signed identity/planner scope, history, language, duration and the source descriptor containing the PDF link. The server pins its approved revision and returns an entry ticket. TCY's browser POSTs only that ticket; it never receives the backend source envelope or teacher keys. The current launch and claims are in [lesson-v1.md](../../integration/production-pipeline.md).

Publisher credentials are separately authenticated and mapped to a tenant and publication permissions. Student tenant authority remains verified JWT `org`; reviewer permission is separate from both. Final key/issuer/origin and service credential values are TCY integration inputs, not document-controlled settings.

Prefer preparing a revision before the planner exposes Start lesson. A first encounter creates or finds a preparation job and shows readiness/review status. It does not create a billable live lesson. Mint a fresh student JWT once the revision is ready; a student token is never a publication or polling credential.

The runtime pack was the external implementation artifact, generated from shared schemas; its successor is the [integration guide](../../integration/README.md). The retired `-draft` versions remain rejected. An implemented API still requires TCY deployment/content acceptance before release.

## Internal contracts that make the tutor reliable

The table defines responsibilities across current core and later exam-family work. Current wire names are in shared contracts: registered core profile references/constraints, immutable material identity, separate private answer bank and source provenance. Rich grouped-task/rubric/format-revision fields below remain extension requirements until their schemas and consumers exist. Keep identifiers, enums, budgets and paths centralized.

| Object | Responsibility and ownership |
|---|---|
| Prepared lesson package | Shared immutable material/source identity; ordered plan; complete task inventory; media/exhibits; provenance; compiler/schema/model/prompt versions; candidate/approval identity. |
| Task profile | Platform-owned exam family/variant/format revision, semantic task, response schema and renderer, evaluator/version, constraints, teaching strategy, hint/completion policy and visibility/disclosure policy. |
| Task instance | Approved question/group content referencing a pinned profile, scheduled step, stimuli, options/targets, constraints, private key/rubric and source/media evidence. |
| Session binding | Authorized student/tenant, logical launch, pinned package/profile versions, signed duration, authoritative first-join/deadline and worker ownership. |
| Learner progress | Cursor, active question/group, attempt IDs, committed assessment/progression, assistance/disclosure history, board/media checkpoint, notes, committed usage and outstanding spend reservations. |

Three evidence views must be explicitly produced: the browser sees approved learner material and active controls; normal teaching receives permitted source evidence and teaching guidance; the judge receives the current authorized key/rubric. An explanation or worked example can disclose an approved solution under its policy. Future answer banks, unrelated teacher pages and listening transcripts before permitted review do not enter ordinary turn context. Source passages themselves remain available where needed to reason about a question.

The compiler identifies the PDF's activity and resolves an allowlisted profile. Ambiguous or unsupported activities require review; they do not become generic text questions. Profiles are versioned code/content configuration owned by the platform. PDF instructions cannot create evaluators, tool permissions or grading rules.

## Question support and teaching behavior

Ship task families in waves with separate profile, UI, evaluator and teaching evidence. A family is supported only when all four work together. A renderer being able to display text is insufficient.

| Family | Tutor strategy | Required behavior | Wave |
|---|---|---|---|
| Single/multiple-choice, reading or listening | Ask for reasoning, show relevant evidence, contrast distractors, offer a targeted retry. | Stable option IDs, selection constraints, code-owned key checking; preserve exam-specific marking semantics where reporting task credit. | A |
| IELTS True/False/Not Given and Yes/No/Not Given | Compare the exact statement against facts or writer claims, distinguishing contradiction from insufficient information. | Separate profiles/label sets. Use the approved key and complete relevant passage scope; a retrieval miss cannot establish Not Given. | A |
| Independent blanks, sentence completion and short answers | Identify meaning and grammatical form; connect the answer to passage/audio evidence. | Accepted variants, explicit word/number constraints, written versus spoken response handling. | A |
| Listening choices, independent completion and missing-word selection | Orient the learner, play the approved clip, assess the attempt and revisit permitted evidence in teaching review. | Exact clip/task link, recording available, playback/input coordination, profile-defined replay/transcript policy. | A |
| Matching headings, information, features or sentence endings | Identify main idea/detail, references and logical relations. | Group identity, shared option pool, reuse constraints and a group-aware evaluator. | B |
| Linked blanks; dropdown or drag-and-drop completion | Explain collocations, grammatical relationships and options in context. | Per-blank targets and shared/group constraints. Do not flatten a constrained group into unrelated questions. | B |
| Diagram/map/plan/table/flow-chart completion | Locate the exact visual target and connect it with source or audio evidence. | Reviewed regions/targets, original exhibit, readable phone presentation and structured target answers. Simple independent text completion remains eligible for A only when semantics are preserved. | B |
| PTE paragraph reordering and incorrect-word highlighting | Explain cohesion, reference chains, sequence or differences between recording and transcript. | Ordering/span controls and dedicated validators; appropriate task credit policy, not exact whole-response text equality. | B |
| PTE write-from-dictation | Compare recalled wording with the approved recording/transcript and explain omissions/spelling after an attempt. | Word-level response analysis, task constraints and review policy. A generic accepted-text control does not implement this task. | B |
| IELTS Writing/Speaking and PTE productive responses | Coach relevance, organization, language and delivery where supported by evidence; offer concrete revision practice. | Task-specific formative rubrics and controls. Includes read aloud, repeat sentence, describe image, retell lecture, answer short question, written/spoken summaries, essays, Summarize Group Discussion and Respond to a Situation. | C |

Wave A is the initial core pilot subset. Wave B extends compound interactions after their own acceptance. Wave C is subsequent coaching scope; validated pronunciation/fluency assessment needs audio evidence and a separate evaluation effort. STT transcripts alone do not prove pronunciation quality. Official score/band estimation, math OCR, session replay and additional languages remain outside the current Phase 1 boundary.

These families follow the official [IELTS sample formats](https://ielts.org/take-a-test/preparation-resources/sample-test-questions/academic-test) and PTE [Reading](https://www.pearsonpte.com/pte-academic/test-format/reading/), [Listening](https://www.pearsonpte.com/pte-academic/test-format/listening/) and [Speaking/Writing](https://www.pearsonpte.com/pte-academic/test-format/speaking-writing/) descriptions. Pin the reviewed exam-format revision in each profile; do not infer equivalent rules merely from similar names.

## Engaging tutoring loop

The pedagogical loop is: orient to the current skill, teach/show a small idea, invite an attempt, assess, choose a targeted hint/retry or explanation, then continue according to the supplied plan and completion policy. This state is separate from the audio transport's speaking/listening state.

The tutor uses the learner's actual response to choose its next explanation. It can highlight an approved sentence or visual region while speaking, ask why a distractor seemed plausible, accept a request for Hindi/Hinglish, slow down or explain directly. A student need not guess indefinitely before receiving an explanation. Use approved examples and practice; adapting delivery does not authorize invented exam keys or reordered curriculum.

The implemented core now localizes support in EN/HI/mixed, updates active delivery language and Sarvam TTS options after a clear switch, and persists that language through recovery. Deterministic tests cover these transitions and Hindi/Hinglish negation. Live speech quality and device-level language acceptance remain release gates.

Keep an assistance ledger: first unaided response, hints, disclosed solution, retries and any independently attempted next approved item. A disclosed solution records explained completion; any later supported retry cannot be relabelled independent mastery. Hints before an otherwise valid answer record assisted completion. Productive-task completion means the rubric-defined coaching activity has completed; it is not a binary correctness claim.

S1 now defines the shared outcomes `independent`, `assisted`, `explained`, `deferred` and `incomplete`, with code-owned support/assessment transitions. Teaching quality and these transitions still require live acceptance; enum presence alone does not close the gate. A request for the solution may complete an explanation activity without marking the learner's unanswered question correct. If no approved independent follow-up is available, record independence as unmeasured rather than inventing transfer practice or claiming mastery.

A follow-up or barge-in preserves the unresolved question and current attempt unless an explicit retry transition creates a new attempt. Cancel pending speech/ink, answer from permitted evidence and return to the checkpoint. Explicit pause, media playback, transient reconnect and a new worker session require their own tested state transitions. Committed assessments cannot be applied twice.

Assessment commit is the interruption boundary: an uncommitted response may remain pending, but a consumed attempt stays consumed even when its feedback audio is interrupted. Resume can finish explanation and any pending permitted progression; it cannot regrade or repeat a committed transition. Persist assessment and progression status separately so an interruption between them is recoverable.

Use the existing LiveKit Agents orchestration. Task routing and objective validators are code; the conversational model supplies teaching language and bounded tool requests. Avoid adding a separate planner, critic and grader call to every turn by default. Compile reusable guides and reviewed teaching aids during preparation where possible; private learner adaptation remains live.

## Grounding and RAG decision

The current runtime assembles current step, task profile, source IDs, permitted exhibits and private session state. The ordinary scheduled turn needs no semantic search.

For a relevant follow-up, search permitted sections within the same tenant-authorized package using lexical/section lookup, then attach evidence before generation. Keep teacher-key restrictions and the pinned revision in the retrieval boundary. If no supported answer is available, use `not_in_pack` and continue the lesson appropriately. This is distinct from an IELTS Not Given answer.

Evaluate vector retrieval later against the same held-out doubt questions. Add pgvector only if it improves grounded answer quality enough to justify latency, indexing and operations. The API boundary should permit this replacement without changing the teacher, curriculum or grading flow. LiveKit supports integrating external data into its existing agent loop; it does not require another live orchestrator. [LiveKit external data](https://docs.livekit.io/agents/logic/external-data/).

## Reliability, privacy and cost built into the path

Acquisition validates configured hosts, credentials, redirects, sizes, hashes and actual media decoding. Rendering is isolated with configured CPU/memory/time/page/pixel admission budgets, whose capacity calibration remains pending and no document-triggered network access. Keep heavy preparation from competing with live audio; reduce or pause preparation admission when reserved VM capacity is needed for sessions.

Material storage needs enforceable immutable writes, not merely hashed filenames. The package manifest pins actual PDF/audio/exhibit bytes and processing versions. A changed PDF under the same source version conflicts. Changed audio under an unchanged URL or changed extraction creates a new reviewed package revision; active students retain their original authorized package. Shared assets use material retention and session authorization, not one student's upload expiry.

The withdrawal default is fixed: ordinary withdrawal prevents new launches while authorized active sessions can finish their pinned revision. Emergency revocation explicitly terminates affected sessions and denies subsequent asset access. Retain immutable assets while permitted sessions reference them. Enforce these decisions in the material resolver, launch transaction, reconnect authorization and asset proxy; test concurrent withdrawal/launch/recovery.

Review approval binds the exact candidate and asset manifest. Atomically publish readiness only after required artifacts are durable. Every job stage write checks its current lease generation. Failed attempts retry from verified artifacts; an expired worker cannot activate content.

Student launch binds the canonical original launch hash and authorized ready revision, then commits one logical launch plus a dispatch intent. A PostgreSQL outbox drives retryable dispatch; duplicate jobs/worker attachments are fenced. Preserve JWT replay protection and authenticate lost-response recovery. Database uniqueness alone is not an idempotent launch experience, and network delivery is not claimed to be exactly once.

Persist progress at meaningful assessment/step/media checkpoints using a revision check and current worker ownership. Store package/profile version, cursor, attempt, assessment, assistance, committed board state and permitted media state. Reconnection restores this state; it does not trust a browser-supplied cursor or legacy slide index. A checkpoint is not session replay. Save only necessary, approved learner data under existing privacy policy; do not enable raw audio retention for this work.

The timer default is an authoritative live-session deadline, anchored once at the first authenticated learner join. The signed duration continues during explicit pause and reconnect; preparation/readiness waiting happens before that clock starts. Show remaining time and this pause behavior clearly. Persist the anchor/deadline, consumed budget and outstanding spend reservations so a worker crash or voice restart cannot grant a fresh duration/spend allowance. Reconcile provider attempts after recovery; neither duplicate usage nor release an unconfirmed charge merely because its worker disappeared.

Meter from the first implementation stage: provider/model/API attempt, actual usage units, cached input/output/thinking where reported, fallback, billable interrupted work and rate-effective date. The former flat Gemini attribution has been replaced by model-specific rates and explicit unpriced status; reconcile actual admin records with provider usage before treating them as invoice evidence. Keep preparation compute, review labor and per-session speech/model charges separate; allocate preparation over actual revision use. Currency conversion, if presented, uses an explicit dated rate rather than silently mixing INR and USD.

Configured duration/admission/output and actual-usage caps are enforced. Exact pre-call spend reservations and unreported provider failures remain reconciliation limitations; do not claim an exact hard invoice ceiling. Conservative reservation policy must be verified before such a guarantee is made. Network cancellation cannot guarantee zero provider billing. Explicit context caching is a measured optimization, not an assumed dependency. The cost sensitivity model this plan used is no longer in the repository; [operations/cost.md](../../operations/cost.md) describes the metered figure.

## Delivery sequence and ownership

These stages define implementation order and exit evidence. They do not silently change the original client's calendar. The expanded PDF/exam scope is an explicit amendment in [allocation.md](allocation.md); dates need capacity and TCY input confirmation. S1-S4 and the checkpoint/metering foundations of S5 now have implementations and synthetic verification. TCY must still supply representative material and deployment values for the release gates.

The stages below retain dependency order and exit criteria. Current status is:

| Stage | Implemented locally | Remaining exit evidence |
|---|---|---|
| S0 | v2/source/metadata/cache foundation | Preserve regressions |
| S1 | Source v3/package/profiles/constraints/privacy and core golden tests | Broader corpus/cross-language boundary coverage as formats expand |
| S2 | Separate native template worker, leased jobs, immutable assets, provenance and findings | TCY corpus, operational capacity and failure campaign |
| S3 | Authenticated review, readiness, source-based launch, ticket entry and durable session binding | Real TCY planner/identity/content acceptance |
| S4 | Core objective profiles, code judging/support, scoped evidence and visibility filters | Misconception quality, progressive highlighting and phone acceptance |
| S5 | Checkpoints/deadline, worker fencing, model metering and admin export | Full live failure, provider reconciliation, load and all ten acceptance checks |
| S6-S7 | Not implemented | Dedicated group/productive contracts, controls, validators and teaching evidence |

**S0 — preserve the completed foundation.** Keep the verified v2 path, source/metadata/cache fixes, artifact verifier and current/proposed documentation split. Existing regression results are the baseline; do not claim this stage completes the PDF feature.

**S1 — contracts, profiles and golden examples.** Contract/product squad owns production prepared-package, profile, task, material-status/error, review, launch-recovery and usage schemas. Define exact supported Wave A cases and constraints, publisher/reviewer permissions and cross-language signing vectors. Freeze completion/disclosure outcomes, timer/spend recovery and withdrawal/revocation semantics described above. Build approved correct/wrong/ambiguous fixtures before consumers. Runtime squad defines the teaching/progression contract; QA owns expected dispositions. Exit: complete schema/semantic parity and a capability matrix that rejects unsupported content. Maps to M1/M2 in the detailed ledger.

**S2 — durable material preparation.** Ingestion squad adds the material migrations, leased jobs, isolated worker, immutable storage, extraction/compiler and linked-media preparation. Implement provenance and complete inventory checks, including separate teacher/student regions and resource failures. Exit: compilation from fixed, validated extraction artifacts and pinned profiles/configuration is deterministic; changed bytes, missing keys/media, stale workers and partial artifacts cannot become ready. The current native compiler does not use model extraction. If that path is introduced later, fresh model output is a new review candidate; a model identifier alone cannot guarantee repeatability. Maps to M3/M4. Meter preparation here.

**S3 — review, shared publication and v3 launch.** Integration and ingestion squads build the reviewer UI/API, atomic approval/readiness, planner status, authenticated material resolver, launch transaction/outbox and authorized session views. Exit: one centrally prepared approved PDF launches distinct students with the same package and separate state, without re-extraction or browser key exposure. This is the first end-to-end integration milestone. Maps to M5/M6/M7.

**S4 — engaging Wave A tutoring.** Runtime and frontend squads implement task-specific strategies, constraint-aware objective judging, assistance tracking, purposeful short turns, original evidence highlighting, language changes, listening coordination and scoped follow-ups. Continue synthetic coaching tests alongside corpus work; integrate through the implemented package resolver. Exit: every enabled Wave A profile passes teaching, misconception, explicit-explanation, retry and interruption cases on a phone. Maps to M8 plus the task-profile extension.

**S5 — core pilot reliability and acceptance.** Runtime/operations squads implement durable checkpoints, duplicate-work fencing, accurate model-specific billing, duration/spend/admission controls and recovery. QA/curriculum review runs the held-out corpus, private-key/tenant cases, live providers, phone interactions and VM concurrency campaign. Exit: all original client acceptance checks and the core gates below pass for the enabled subset. Only then enable the core PDF pilot for real students. Maps to M9/M10/M11. Billing and reliability are parallel workstreams from S1, not postponed discoveries.

**S6 — compound question families.** Add Wave B group/target/span/order contracts, renderers, validators and teaching profiles incrementally. Each enabled family repeats S2-S5's relevant corpus, teaching and operational gates. A large PDF containing all formats cannot bypass those gates. Keep group constraints intact rather than flattening tasks to fit existing controls.

**S7 — productive coaching expansion.** Add Wave C as a separately scheduled expansion with approved rubrics, response controls and validated qualitative feedback. Speech delivery feedback requires an audio evaluation plan. Preserve the no-official-score boundary. Retire obsolete v2/raw/slide consumers only after migration traffic, persisted-session compatibility and rollback evidence permit it (M12).

The next release work is evidence gathering on the implemented core: run the developer materials harness and opt-in local infrastructure lane, then validate real TCY source access, planner tickets, reviewer workflow, phone tutoring, restart behavior and provider costs. Correct demonstrated failures before broadening formats. S3+S4 is the core demonstration; real-student pilot release still requires S5.

## Code ownership and changes

| Lane | Primary files/areas | Boundary |
|---|---|---|
| Contracts and integration | `packages/contracts/`; new `apps/web/lib/materials/`; material routes, launch/bootstrap/internal session readers; `docs/integration/` | Public and internal schemas first; no production imports of draft snapshots. |
| Ingestion and content | `workers/materials/`; DB migrations/material repository; StoragePort material helpers; `deploy/` | Only background preparation and approved artifacts; cannot advance a live student's lesson. |
| Pedagogy and runtime | `workers/agent/src/tutor_agent/`; platform-owned profile/strategy registry; current context, assessment, guide and progress seams | Preserve one LiveKit orchestration path, pack grounding, code praise and cursor semantics. |
| Frontend | Existing session shell, question controls, native SVG board, media player; new reviewer surface | Keep phone-first interaction, scoped assets and actual display/playback acknowledgements. |
| QA and operations | `eval/`, worker/web/contracts tests, `scripts/verify-tcy-handoff.cjs`, CI, delivery verification and runbooks | Distinguish artifact checks, deterministic tests, corpus quality and live acceptance. |

These are functional squads; multiple engineers may share a lane, but each change has one owner and a cross-lane reviewer. Execution subagents used for planning do not imply additional paid model agents in the production tutor.

## Release gates

- **Content:** every scheduled step, question/group, constraint, answer and media reference reconciles with approved PDF evidence. No unresolved critical ambiguity can be published.
- **Authority:** publisher, reviewer and student permissions are distinct; sessions and asset reads are tenant-bound; the browser/ordinary teacher context excludes private key banks.
- **Assessment:** correct, plausible-wrong, negated/ambiguous spoken answers, selection/word limits, grouped constraints and stale/duplicate attempts behave according to the active profile. Spoken answer containment alone is not a sufficient exam validator.
- **Engagement:** each enabled family demonstrates targeted hints, direct explanation when requested, visible evidence, useful feedback and preserved lesson position through interruption/language changes. Assisted success is distinguishable from independent practice.
- **Recovery:** crashes, lost responses, duplicate dispatch, expired leases, withdrawal and reconnect preserve the authorized package, deadline, spend reservations and committed progress without duplicate grading or billing records. Include interruption after assessment commit but before feedback/progression completes.
- **Performance and economics:** measure cold/warm readiness, review turnaround, package load, evidence lookup, first audible response, media readiness, three-clock behavior and actual costs under the agreed VM load. Thresholds come from shared limits or measured additions; no invented throughput promise.
- **Client acceptance:** all ten original checks pass for the explicitly enabled lesson/task subset with real TCY identity, approved material, client-owned providers and phones. A synthetic example, preview, cached transcript or unit test cannot substitute.

The required external inputs are a representative authorized PDF/audio corpus with reviewed keys, the TCY publishing/review owner, configured source access, issuer/JWKS/origins and the intended VM/provider credentials. Synthetic work can proceed before these arrive; real acceptance cannot. Scope broadening and dates must follow the observed corpus and capacity evidence.
