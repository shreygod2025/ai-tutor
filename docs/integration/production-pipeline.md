# The production pipeline: what TCY's tech team builds against

This is the integration manual for the AI Tutor. It covers what runs on the host, how a lesson gets into the tutor, how a student gets into a lesson, what comes back out, and every HTTP call in that path with its exact JSON. The examples here are the ones the tutor's own test suite checks against its code (`npm run verify:tcy-handoff`), so they are what the code accepts.

Contract version: `tcy.tutor.lesson.v1`.

```text
TCY builds one PDF per topic
        │
        ▼
TCY's server publishes it ──────▶ tutor fetches the PDF, stores its recordings and
  POST /api/lessons                 images, compiles the lesson once, keeps it
        │
        ▼
TCY's server polls ─────────────▶ "preparing" → "ready"
  GET /api/lessons/{topicId}
        │
        ▼
student taps the topic ─────────▶ TCY's server signs a launch; the student's browser
  POST /api/session/launch          posts it; the tutor opens the lesson page
        │
        ▼
the lesson runs on the phone ───▶ voice, board, questions, notes download
        │
        ▼
the session record is written ──▶ TCY's administrator reads cost, erases data
  GET /api/admin/session-costs
  DELETE /api/privacy/...
```

## 1. What runs where

The tutor is one Linux host that TCY owns, running Docker Compose. On it: a reverse proxy that terminates TLS, the web app, the agent worker that speaks and listens, a LiveKit media server, Postgres, Redis and an object store. Two things are reachable from outside:

| Address | Port | Who connects |
|---|---|---|
| `https://TUTOR` | 443 | TCY's server (publish, status, cost, erasure) and the student's browser (launch, the lesson page) |
| LiveKit media | 7881 TCP, 7882 UDP | The student's browser, for audio |

`TUTOR` stands for the tutor's public name throughout. The worker's internal routes are not reachable from outside. No provider key, PDF address, storage key or answer key ever reaches the browser.

What we exchange once, before anything is called:

| Item | Who provides it | What it is for |
|---|---|---|
| Tutor address | Shiftora | `https://TUTOR` |
| Publishing key | Shiftora | A secret TCY's **server** sends when it publishes a topic. It names TCY's tenant |
| Signing key | Agreed together | What TCY's **server** signs each student's launch with. For testing, a shared secret. For the live site, TCY's own private key, with the address of the matching public keys given to us |
| Planner address | TCY | The exact origin students launch from, for example `https://www.tcyonline.com`. A launch from any other origin is refused |
| File host | TCY | The host the PDFs, recordings and images are served from. `www.tcyonline.com` is already allowed; any other host is told to us before use |

The publishing key and the signing key stay on TCY's server. They never appear in a page, in JavaScript or in a link.

## 2. The identifiers

| Parameter | Who sets it | Type | Example | Rule |
|---|---|---|---|---|
| `categoryId` | TCY | string | `"100140"` | Primary key of the category in TCY's database |
| `categoryName` | TCY | string | `"pte"` | The category's name |
| `topicId` | TCY | string | `"688557"` | Primary key of the topic. Identifies the lesson on its own; one topic is one PDF |
| `topicName` | TCY | string | `"Read Aloud"` | Shown to the student as the lesson title |
| `student.id` | TCY | string | `"482913"` | TCY's user id |
| `student.name` | TCY, optional | string | `"Asha Rao"` | The tutor uses the first name |
| `plannerSessionId` | TCY, optional | string | `"planner-2026-10-07-482913-17"` | TCY's id for this sitting, stored with the session record |
| `durationMinutes` | TCY | number | `20` | A whole number from 1 to 90 (`LIMITS.session.blueprint.maxDurationSeconds`): the study planner's planned length, recorded with the session. A lesson takes the time it needs and ends when it is done or the student stops, with a safety stop `LIMITS.session.safetyStopMinutes` (90) after the student first joins |
| `language` | TCY, optional | `en`, `hi`, `mixed` | `"en"` | `en` when left out |
| `pdfUrl` | TCY | https URL | `"https://www.tcyonline.com/ai-tutor/lessons/688557.pdf"` | On the file host; returns the file directly |
| `contractVersion` | fixed | string | `"tcy.tutor.lesson.v1"` | Always this value in a launch |
| `version` | tutor | string | `"4ea40dc2…78bf"` | A fingerprint of the PDF's bytes. TCY never sends it; a changed PDF gets a new one |
| `sessionId` | tutor | string | | The tutor's id for one student's sitting of one topic. It is in the address the student lands on |

**Every id is a string in JSON**, even where it is an integer in TCY's database: `"688557"`, not `688557`. An id is letters, digits, dot, dash and underscore, up to 96 characters, no spaces. Internally the tutor calls a prepared topic a lesson; the two words mean the same thing.

## 3. Build the PDF

Write the lesson as it would be handed to a teacher, in the order it should be taught.

**The document**

- A normal PDF with selectable text. A scanned page, or a page that is one big picture, cannot be read.
- Up to 40 pages and 8 MB. Only the first 50,000 characters of text are used.
- Give each part a short heading, set larger than the body text or wholly in bold, and put the explanation under it. The tutor reads headings by their size and weight across the whole document, so a bigger heading is a bigger part. A numbered heading ("2. How the Question Is Scored") is read as a heading when it is set in bold.
- A table is read as a table: its rows and cells are kept apart, a cell that wraps stays in its column, and a first row set in bold is its header. Scoring tables and step-by-step methods come through as the structure they are.
- A bulleted or numbered list keeps its items, one per bullet or number, with an item that wraps kept whole.
- Emphasis is kept: bold, italic, a colour that is not the body's (a red "Mistake:", a green correction) and words struck through with a line. Use them for what they mean; a colour used only for decoration is ignored when it is a grey.
- Write the questions the tutor should ask, and their answers, in the document. The tutor asks the document's own questions and never invents exam content; a practice block with several questions is asked one question at a time.

**Labels the tutor reads**

The tutor tells teaching, examples, practice, answers and scripts apart by the words a part opens with. Put the label at the start of a heading, or at the start of a line followed by a colon ("Answer: B"), and number a task when there are several ("Practice Task 1", "Exercise 2"). The full vocabulary is `LIMITS.lesson.tasks.labels` for tasks and `LIMITS.lesson.document.roleLabels` for the parts of a lesson; matching ignores case after the first letter.

| What the part is | Labels |
|---|---|
| A worked example | Worked Example, Worked Task, Example Task, Sample Task, Example |
| Practice the student does | Practice Task, Practice Question, Practice Exercise, Practice Item, Practice Activity, Quick Check, Check Your Understanding, Practice, Exercise, Activity, Question, Task, Drill |
| A section of practice | Practice, Quick Practice, Your Turn, Try It, Try This, Quiz, Exercises, Activities, Questions |
| The end of a practice section | Remember, Note, Summary, In Summary, Recap, Key Points, Key Takeaways, Key Takeaway, Scoring Reference, Reference |
| What the student is told to do | Task, Instruction, Instructions, Directions, Your task |
| The answer | Answer key, Answers, Answer, Key, Key points to check, Solutions, Solution, Correct answers, Correct answer, Expected answer |
| A model response | Model response, Model answer, Sample answer, Sample response, Exemplar |
| What a recording says | Transcript, Audio script, Audio script for delivery, Audio text, Script, Recording script, Tapescript |
| Words only for the tutor | AI TUTOR ONLY, Answer guide for the tutor, Tutor note |

A label the tutor does not know does not stop publication: the part is taught as teaching, and a task it cannot read is left out of practice and named in the report. A heading that only mentions a task ("Understand the task") is teaching, not practice.

**Recordings and images**

A recording or an image is a **link inside the PDF**, placed exactly where it belongs in the lesson, on words such as "Play Audio 1". A picture on a page needs no link: a pasted image (a chart for Describe Image, a marked-up sentence) is taken as it is, and a chart or diagram drawn with the PDF's own lines and shapes is rendered to an image when the PDF is published; either is shown beside the text. Icons, bullets, frames, table lines and a logo or decoration repeated on every page are left out. When the reader that turns a PDF into pages changes (`lesson.extractorVersion`), a PDF is read again, drawn figures included, the next time it is published.

- The link must be a real, clickable link. To check, click the words in a PDF reader: a real link opens the file. In the sample PDFs sent so far, "Play Audio 1" is drawn as a label with no link behind it, so nothing can be fetched. Every play button with nothing behind it ("Play Audio", "Play Recording", alone on a line, in a table cell or in brackets) is listed in the publication report with its page.
- The link starts with `https://` and points at the file host.
- Opening the link returns the file itself: no login page, no redirect, no download page.
- Recordings: MP3, WAV, OGG or M4A, up to 32 MB each. Images: PNG, JPEG or WebP, up to 8 MB each.
- Up to 24 linked files and pictures in one lesson, 64 MB in total.

A **recording** gets a play button on the student's screen at the right moment; the tutor knows what it says, never says those words before the student has played it, and judges the student's answer against them. An **image** is drawn on the board when the tutor reaches it. A link to anything else, such as a web page, is treated as ordinary text. If a linked file cannot be fetched, publishing fails and names the link; a lesson is never published with a recording missing.

## 4. Publish a topic

TCY's server sends one request per topic, and again whenever the PDF changes.

```http
POST https://TUTOR/api/lessons
Authorization: Bearer <publishing key>
Content-Type: application/json
```

```json
{
  "categoryId": "100140",
  "categoryName": "pte",
  "topicId": "688557",
  "topicName": "Read Aloud",
  "language": "en",
  "pdfUrl": "https://www.tcyonline.com/ai-tutor/lessons/688557.pdf"
}
```

| Field | Required | Notes |
|---|---|---|
| `categoryId`, `categoryName` | yes | The category the topic belongs to |
| `topicId`, `topicName` | yes | The topic. The name is what the student sees |
| `pdfUrl` | yes | `https://`, on the file host, no login |
| `language` | no | `en`, `hi` or `mixed` (Hinglish). `en` when left out |

No other field is accepted. The tutor fetches the PDF and keeps it, reads its text, fetches and stores every recording and image it links, stores every picture drawn on a page, and starts preparing the lesson. The version is the fingerprint of the PDF's bytes. A picture is shown on the board at the point where the text introduces it, so put a figure right after the sentence that refers to it.

The answer, `202` while preparing, or `200` when this exact PDF was already published, carries the document's `state` and the publication `report`:

```json
{
  "categoryId": "100140",
  "categoryName": "pte",
  "topicId": "688557",
  "topicName": "Read Aloud",
  "version": "4ea40dc28c89bf3b7083e302022bbf6435cc4556804c1d99ece03bcc6abc78bf",
  "status": "ready",
  "state": "approved",
  "report": {
    "blocks": 52,
    "headings": 12,
    "tables": 3,
    "lists": 4,
    "pictures": 0,
    "recordings": { "linked": 2, "unlinked": [{ "page": 3, "label": "Play Audio 3" }] },
    "tasks": [],
    "problems": [
      {
        "page": 3,
        "quote": "Play Audio 3",
        "problem": "this reads as a play button but has no link behind it, so there is no recording to play",
        "severity": "warning"
      }
    ]
  }
}
```

| `report` field | Meaning |
|---|---|
| `blocks`, `headings`, `tables`, `lists`, `pictures` | What the tutor found in the PDF. A heading count of 0, or a table you expected missing, means the layout did not come through: check the headings are larger or bold and the table's cells are apart |
| `recordings.linked` | Links that were fetched and stored as recordings |
| `recordings.unlinked` | Play buttons with no link behind them, with their page. Nothing can be played for these |
| `tasks` | The document's tasks as the tutor reads them, once the lesson is prepared |
| `problems` | Each thing to fix, with the page, the document's own words and a `severity`: `blocking` keeps that part from being taught, `warning` does not |

| `state` | Meaning |
|---|---|
| `approved` | Learners are taught it once its lesson is ready. TCY's documents are approved when published |
| `draft` | Waiting for a reviewer's approval; only for a tenant set up to sign off |
| `withdrawn` | Taken away from new learners; publish it again to bring it back |

**Check a PDF before publishing.** `POST https://TUTOR/api/lessons?validate=true` with the same body reads the PDF and fetches every file it links exactly as publishing does, stores nothing, and answers `200` with `{ categoryId, categoryName, topicId, topicName, version, state, report }`. A PDF publishing would refuse is refused the same way.

| `status` | Meaning | What TCY does |
|---|---|---|
| `preparing` | The tutor is transcribing the recordings, describing the images and building the lesson. Usually under a minute | Ask again in a few seconds |
| `ready` | The lesson can be taught | Show the topic in the planner |
| `failed` | The lesson cannot be taught: it could not be built. `error` says why | Fix the PDF and publish again |

**When publishing is refused** the answer is `{ "code": "...", "message": "..." }`:

| Code | Status | Meaning |
|---|---|---|
| `unauthorized` | 401 | The publishing key is missing or wrong |
| `invalid_request` | 400 | A field is missing, misspelt, of the wrong type or not allowed |
| `json_required` | 415 | The body is not `application/json` |
| `lesson_source_unavailable` | 422 | The PDF could not be fetched from `pdfUrl`: wrong host, a redirect, a login page |
| `not_a_pdf`, `pdf_unreadable`, `pdf_has_no_text` | 422 | Not a PDF, or one with no selectable text |
| `pdf_encrypted` | 422 | Password-protected |
| `pdf_too_large`, `pdf_too_many_pages` | 422 | Over 8 MB or 40 pages |
| `lesson_media_unavailable` | 422 | A linked recording or image could not be fetched. The message names the link and the page |
| `lesson_too_many_links` | 422 | More than 24 linked files |
| `persistence_unavailable` | 503 | The tutor's database or storage is down; retry |

The same codes apply to `?validate=true`, to approving (`401` without the `review` scope, `404` when no document of that version exists) and to withdrawing (`404` when the topic was never published).

## 5. Where a topic stands

```http
GET https://TUTOR/api/lessons/688557
Authorization: Bearer <publishing key>
```

Returns the same body as publishing, for the newest version of that topic. `404 not_found` when the topic was never published. Poll this after publishing until `ready`; a prepare job that was lost is restarted by this call, so polling never waits on nobody.

**Changing a lesson.** Replace the PDF and publish again with the same `topicId`. Students in the middle of a lesson finish on the version they started. New students keep getting the lesson as it was until the new version is `ready`, then get the new one; nobody waits on the start screen for it. If the new PDF fails, students keep getting the last version that worked. Publishing the same PDF twice changes nothing. When the tutor's PDF reader or lesson planner improves, the tutor reads the kept PDF again and plans the lesson again by itself, while students keep the lesson they are taught; `status` shows `preparing` until the new plan is ready, and if it fails the lesson stays as it was and `status` is `ready` again. A failed re-plan is tried again by itself, a few times and some minutes apart (`LIMITS.lesson.prepare.replanAttempts`, `replanRetrySeconds`).

When the tutor's lesson plan itself changes shape (`LIMITS.lesson.blueprintSchemaVersion`), a lesson planned before cannot be taught as it was: it is planned again, `status` is `preparing` meanwhile, and a student who opens it then waits on the start screen while it is prepared. The tutor's operator plans every such lesson again right after the upgrade ([prewarm-lessons.md](../operations/runbooks/prewarm-lessons.md)), so students do not. If an attempt fails, `status` stays `preparing` while attempts remain: the next is made by itself some minutes later, or at once when a student opens the lesson, who then waits on the start screen for it. Only once every attempt (`LIMITS.lesson.prepare.replanAttempts`) has failed is `status` `failed`, with the reason, and a launch refused with `lesson_plan_not_available`; publishing the PDF again starts the attempts again.

**Approve a document.** For a tenant set up to sign off, a published document is a `draft` until a reviewer approves it with a key that has the `review` scope:

```http
POST https://TUTOR/api/lessons/688557/approve
Authorization: Bearer <review key>
Content-Type: application/json

{}
```

`{}` approves the newest published version; `{ "version": "<fingerprint>" }` approves one by its fingerprint. Once its lesson is ready, new students are taught it. TCY's documents are approved when published, so TCY does not need this call.

**Withdraw a topic.** To take a topic away from new students:

```http
POST https://TUTOR/api/lessons/688557/withdraw
Authorization: Bearer <publishing key>
```

A launch of the topic is then refused with `lesson_plan_not_available`; students already in it finish. Publish the topic again to bring it back.

## 6. Launch a student

When a student taps a topic, TCY's server builds two values and the student's browser posts them to the tutor as a form.

**The launch**

```json
{
  "contractVersion": "tcy.tutor.lesson.v1",
  "categoryId": "100140",
  "categoryName": "pte",
  "topicId": "688557",
  "topicName": "Read Aloud",
  "plannerSessionId": "planner-2026-10-07-482913-17",
  "durationMinutes": 20,
  "language": "en",
  "student": { "id": "482913", "name": "Asha Rao" }
}
```

| Field | Required | Notes |
|---|---|---|
| `contractVersion` | yes | Always `tcy.tutor.lesson.v1` |
| `categoryId` | yes | Must be the category the topic was published under |
| `topicId` | yes | The topic to teach |
| `categoryName`, `topicName` | no | Labels; the stored ones are used when left out |
| `durationMinutes` | yes | A whole number from 1 to 90: the planned length. It ends nothing; the lesson takes the time it needs up to the safety stop |
| `student.id` | yes | TCY's user id, as text |
| `student.name` | no | The tutor uses the first name |
| `plannerSessionId` | no | TCY's id for this sitting |
| `language` | no | `en`, `hi` or `mixed`. The token's `locale` when left out |
| `pdfUrl` | no | Read only if the topic was never published: the tutor publishes it from this address and the first student waits while it is prepared. Publish in advance instead |

Send no other field. An unknown field is refused.

**The token**

A JWT signed by TCY's server that says who the student is and which launch it belongs to. It is valid for at most two minutes and can be used once, so it is built when the student taps, not earlier.

| Claim | Value |
|---|---|
| `iss` | The issuer name we agree, for example `https://tcyonline.com` |
| `aud` | `ai-language-tutor` |
| `org` | TCY's organisation name as agreed, for example `tcy` |
| `role` | `student` |
| `mode` | `teach` |
| `sub` | The same value as `student.id` |
| `sid` | TCY's id for this sitting. The same value as `plannerSessionId` when the launch carries one |
| `topicId` | The same value as the launch's `topicId` |
| `locale` | `en`, `hi` or `mixed` |
| `launchSha256` | The fingerprint of the launch, below |
| `iat`, `exp` | Issued-at and expiry, in seconds. `exp` is at most 120 seconds after `iat` |
| `jti` | A new random id for every token |

`launchSha256` stops anyone changing the launch in the browser. It is the SHA-256 of the launch written in one fixed way: keys in alphabetical order at every level, no spaces. For the launch above that text is

```text
{"categoryId":"100140","categoryName":"pte","contractVersion":"tcy.tutor.lesson.v1","durationMinutes":20,"language":"en","plannerSessionId":"planner-2026-10-07-482913-17","student":{"id":"482913","name":"Asha Rao"},"topicId":"688557","topicName":"Read Aloud"}
```

and its SHA-256 is `fe43a60501227ac8b8efe033da650cb1454041e37aac9a5afc902a2bd62f3593`. Check your code against this example before anything else.

In PHP, signing with a shared secret (the testing setup):

```php
<?php
function canonical($value): string {
    if (is_array($value)) {
        ksort($value, SORT_STRING);
        $parts = [];
        foreach ($value as $key => $item) {
            $parts[] = json_encode((string) $key) . ':' . canonical($item);
        }
        return '{' . implode(',', $parts) . '}';
    }
    return json_encode($value, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
}

function base64url(string $bytes): string {
    return rtrim(strtr(base64_encode($bytes), '+/', '-_'), '=');
}

$launch = [
    'contractVersion'  => 'tcy.tutor.lesson.v1',
    'categoryId'       => '100140',             // text, even though it is a number in the database
    'categoryName'     => 'pte',
    'topicId'          => '688557',             // text
    'topicName'        => 'Read Aloud',
    'plannerSessionId' => 'planner-2026-10-07-482913-17',
    'durationMinutes'  => 20,                   // a number, no quotes
    'language'         => 'en',
    'student'          => ['id' => '482913', 'name' => 'Asha Rao'],   // id is text
];

$now = time();
$claims = [
    'iss' => 'https://tcyonline.com',
    'aud' => 'ai-language-tutor',
    'org' => 'tcy',
    'role' => 'student',
    'mode' => 'teach',
    'sub' => $launch['student']['id'],
    'sid' => $launch['plannerSessionId'],
    'topicId' => $launch['topicId'],
    'locale' => $launch['language'],
    'launchSha256' => hash('sha256', canonical($launch)),
    'iat' => $now,
    'exp' => $now + 90,
    'jti' => bin2hex(random_bytes(16)),
];

$head = base64url(json_encode(['alg' => 'HS256', 'typ' => 'JWT']));
$body = base64url(json_encode($claims, JSON_UNESCAPED_SLASHES));
$sign = base64url(hash_hmac('sha256', "$head.$body", SIGNING_SECRET, true));
$platformToken = "$head.$body.$sign";
$launchJson = json_encode($launch, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
```

On the live site the token is signed with TCY's private key instead. Only the last lines change:

```php
$head = base64url(json_encode(['alg' => 'RS256', 'typ' => 'JWT', 'kid' => KEY_ID]));
$body = base64url(json_encode($claims, JSON_UNESCAPED_SLASHES));
openssl_sign("$head.$body", $signature, PRIVATE_KEY_PEM, OPENSSL_ALGO_SHA256);
$platformToken = "$head.$body." . base64url($signature);
```

**The form**

```html
<form method="post" action="https://TUTOR/api/session/launch">
  <input type="hidden" name="platformToken" value="<?= htmlspecialchars($platformToken) ?>">
  <input type="hidden" name="launch" value="<?= htmlspecialchars($launchJson) ?>">
</form>
```

Submit it when the student taps the topic. It must open as a full page, in the same tab or a new one, never inside a frame. The tutor checks the token, opens the topic's current lesson, pins the session to it, sets a session cookie and answers `303` to the lesson page. The student taps **Start lesson**, allows the microphone, and the tutor begins.

What the tutor checks, in order: the launch rate by address, the body size and shape, the token's signature and times, its claims, that its `jti` was never used, that `launchSha256` matches the launch, that `topicId`, `sub`, `sid`, `mode`, `role` and `locale` agree with the launch, that the tenant has room for another lesson, and only then that the topic is published and its category matches. A bad token never makes the tutor fetch a PDF.

**When a launch is refused** the answer is `{ "code": "...", "message": "..." }`:

| Code | Status | Meaning | Fix |
|---|---|---|---|
| `malformed_request` | 400 | A field is missing, misspelt, of the wrong type or not allowed; or `categoryId` is not the category the topic was published under | Compare with the launch above. Ids are text; `durationMinutes` is a number |
| `token_invalid` | 401 | Not signed with the agreed key, or `iss` or `aud` is wrong | Check the signing key and the two claims |
| `token_expired` | 401 | Older than its `exp` | Build the token when the student taps. Check the server clock |
| `token_claims_invalid` | 401 | A claim is missing or has a value that is not allowed | Compare with the claims table |
| `jti_replay` | 401 | The same token was used twice | A new token, with a new `jti`, for every launch |
| `launch_claims_mismatch` | 403 | The token and the launch disagree: `sub`, `topicId`, `sid`, `locale` or `launchSha256` | Build the token from the same launch you send. Check the fingerprint example |
| `lesson_plan_not_available` | 403 | The topic is not published, or failed to prepare | Publish it and wait for `ready` |
| `origin_not_allowed` | 403 | The form was posted from an address we have not agreed | Tell us the planner's address |
| `rate_limited` | 429 | Too many launches from one address in a minute, or TCY already has 100 lessons running | Try again shortly |
| `auth_not_configured`, `jwks_unavailable`, `replay_store_unavailable`, `livekit_unavailable` | 503 | Something on the tutor's side is down | Retry; tell us if it persists |

## 7. The lesson itself

Nothing in this stage is an API call from TCY. The student's browser holds a session cookie and a short-lived room token, talks to the tutor's own routes for the lesson page, and carries audio over LiveKit. The tutor speaks, writes on a board as it speaks, asks the document's questions, judges the answers in code, and can be interrupted at any moment. The student can type, upload a photo or a short PDF, ask for Hindi, and download their notes as a PDF at the end. The lesson ends when its plan is done, when the signed duration runs out, when the student asks to stop, or when the per-session cost cap is reached.

At the end the tutor writes a session record: when it ran and for how long, the final position in the lesson, what it cost on each meter, a written summary of the exchanges, and how fast the tutor answered. Nothing is pushed to TCY when a session ends; the record is read through the calls below. Audio is never recorded.

## 8. Read the cost

An administrator's token is the same JWT as a student's, with `role` set to `admin`. Its `org` is the only tenant it reads. A read may reuse a valid token.

```http
GET https://TUTOR/api/admin/session-costs
GET https://TUTOR/api/admin/session-costs?format=csv
GET https://TUTOR/api/admin/session-costs?cursor=<nextCursor from the previous page>
Authorization: Bearer <administrator token>
```

JSON: `{ "sessions": [ ... ], "nextCursor": "..." }`, newest first, 500 a page. CSV: up to 1,000 newest sessions as an attachment. Each row:

```json
{
  "sessionId": "3f2a9c1e-7b4d-4e0a-9c1f-2d8e5a6b7c90",
  "studentId": "482913",
  "categoryId": "100140",
  "categoryName": "pte",
  "topicId": "688557",
  "topicName": "Read Aloud",
  "startedAt": "2026-10-07T10:20:00.000Z",
  "endedAt": "2026-10-07T10:41:12.000Z",
  "durationSeconds": 1272,
  "inputTokens": 18420,
  "cachedInputTokens": 11200,
  "outputTokens": 2310,
  "sttSeconds": 540,
  "ttsCharacters": 7800,
  "meteredUsd": null,
  "meteredInr": null,
  "inrPerUsd": 95,
  "pricedUsd": 0.0104,
  "unpricedMeters": "tts",
  "pricingStatus": "unpriced",
  "capHit": false,
  "voiceLoopTurns": 31,
  "voiceLoopP50Ms": 640,
  "voiceLoopP95Ms": 1010
}
```

| Field | Meaning |
|---|---|
| `inputTokens`, `cachedInputTokens`, `outputTokens` | The model's usage |
| `sttSeconds`, `ttsCharacters` | Speech heard and speech spoken |
| `meteredUsd`, `meteredInr`, `inrPerUsd` | The session total in dollars, and in rupees at the stated rate. `null` while the lesson runs or while any meter has no confirmed tariff |
| `pricedUsd`, `unpricedMeters` | When a meter is unpriced: the part that is priced, and which meter is missing. Never the session's cost |
| `pricingStatus` | `priced`, `unpriced`, or `in_progress` |
| `capHit` | The session ended at the cost cap |
| `voiceLoopTurns`, `voiceLoopP50Ms`, `voiceLoopP95Ms` | How long the student waited for the tutor to start answering, for half and for 95 in 100 turns |

Until the speech vendor confirms its billing unit, every session's speech-out meter is unpriced and `meteredUsd` is `null`; the priced part is shown beside the missing meter. The same page is at `https://TUTOR/admin/costs` for a person with the token.

## 9. Erase a learner's data

TCY's server calls with an administrator's token. Each token is good for one erasure of one target; mint a new one for every call.

```http
DELETE https://TUTOR/api/privacy/session/{sessionId}
DELETE https://TUTOR/api/privacy/student/{studentId}
Authorization: Bearer <administrator token>
```

| Call | Answers | Rule |
|---|---|---|
| session | `{ "erased": 1 }` | `404` when the session is not TCY's; `409 session_in_progress` while its lesson runs |
| student | `{ "erased": 3, "inProgress": 0 }` | Every session of that student; the ones still running are counted and left. Call again once they end |

Erasing removes who the student was, the lesson's written summary, the launch TCY sent, the lesson's saved progress and the files the student uploaded. The session's timing, cost and reply time stay, under the student id `erased`, so the cost export still reconciles. Sessions older than 365 days are erased the same way without a call; the period is TCY's to set.

## 10. Limits and rules

| Rule | Value |
|---|---|
| Token lifetime | At most 120 seconds from `iat` to `exp`; used once |
| Launches | 20 a minute from one address; 100 lessons running at once per tenant |
| Lesson length | 1 to 90 minutes |
| PDF | Up to 40 pages, 8 MB, 50,000 characters of text, 24 linked files, 64 MB of linked files |
| Recording | MP3, WAV, OGG, M4A; up to 32 MB each |
| Image | PNG, JPEG, WebP; up to 8 MB each |
| Student upload during a lesson | A photo, screenshot, short PDF (4 pages) or text, up to 8 MB |
| Cost cap | 2 USD per session; the tutor says goodbye and ends the lesson at the cap |
| Retention | 365 days, then the learner data is erased |

Three rules that matter more than the rest:

1. **One topic, one PDF, one `topicId`.** When the PDF changes, publish it again.
2. **Recordings and images are real `https://` links inside the PDF**, on the file host, that return the file directly.
3. **The two keys stay on TCY's server.** The browser only ever carries the signed token and the launch.

## Checklist before going live

- [ ] Every lesson PDF has selectable text, and each "Play Audio" is a link that opens the file when clicked.
- [ ] Each topic is published and `GET https://TUTOR/api/lessons/<topicId>` answers `ready`.
- [ ] The fingerprint code gives `fe43a605…f3593` for the example launch.
- [ ] A test student can launch from the planner, land on the lesson, and hear the tutor.
- [ ] In that lesson the recording plays from its play button and the tutor reacts to the answer.
- [ ] The publishing key and the signing key are nowhere in the page source.
- [ ] The cost export shows the session with its category and topic.

The example files beside this guide ([publish](lesson-v1/publish.example.json), [status](lesson-v1/status.example.json), [launch](lesson-v1/launch.example.json), [token claims](lesson-v1/jwt-claims.example.json)) are checked against the tutor's code by `npm run verify:tcy-handoff`. The full route reference, including the routes the browser and the worker call, is [api-reference.md](api-reference.md); every error code is in [errors.md](errors.md); the machine-readable form is [openapi.yaml](openapi.yaml).
