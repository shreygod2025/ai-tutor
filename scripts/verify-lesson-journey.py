#!/usr/bin/env python3
"""Walk a RUNNING tutor the way a TCY reviewer will, and report what they would see.

This is the only gate that talks to a deployment. Everything else in this
repository checks files; this presses the buttons. Point it at localhost before a
release, and at the Railway URL after one, BEFORE that URL is sent to TCY:

    python scripts/verify-lesson-journey.py
    python scripts/verify-lesson-journey.py --base-url https://<app>.up.railway.app \
        --demo-password "$TCY_DEMO_PASSWORD"

WHAT IT WALKS, in order:

  1. THE PAGE. It loads, and it is the lesson picker rather than an error page.
  2. AN UPLOADED LESSON PLAN. A real PDF, and then a DIFFERENT real PDF, launched
     with the picker's FULL set of controls — learner name, lesson length, model,
     voice — because a route that silently refuses one of them is a route the
     page cannot actually drive. The reply must carry the lesson's title and the
     learner's name back. Two documents must produce two lessons: the PDF parser
     detaches the buffer it is handed, and a digest taken afterwards is the digest
     of nothing, which gives every upload one shared lesson id. That regression is
     invisible in the UI and is caught here by comparing the two ids.
  3. REFUSALS. A file that is not a PDF is refused with a sentence the uploader
     can act on, and never with an internal error code.
  4. THE DOOR. With a demo password configured, an unauthenticated request is
     refused — checked last so a failure here cannot be mistaken for a broken
     lesson.

WHAT IT DOES NOT SAY. Nothing about speech, the board, or teaching quality: this
walks the lane up to the point where LiveKit takes over. A green run means a
reviewer can start every lesson the page offers and see the right lesson start.
It is not an acceptance test for the tutor.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMITS = json.loads((ROOT / "packages/contracts/limits.json").read_text(encoding="utf-8"))

#: The lesson controls the picker can set, all at once. A route that refuses any
#: of them is refusing the page itself, which is the bug this set exists to find.
LEARNER_NAME = "Reviewer"
DURATION_MINUTES = 20
PREFERENCES = {
    "llmProvider": LIMITS["enums"]["llmProvider"][0],
    "rumikVoice": LIMITS["enums"]["rumikVoice"][1],
}

#: Two real, checked-in TCY chapter PDFs. Used as stand-in lesson plans because
#: they are the only real PDFs in the repository, and because two DIFFERENT ones
#: are what proves two uploads do not collapse into one lesson.
INSTRUCTIONS = ROOT / "content/tcy/pte-mock-test-1/instructions"
UPLOAD_PDFS = (
    INSTRUCTIONS / "read-aloud/PTE_Read_Aloud_Concise_Chapter-3.pdf",
    INSTRUCTIONS / "repeat-sentence/PTE_Repeat_Sentence_Concise_Chapter.pdf",
)

TIMEOUT_SECONDS = 120

failures: list[str] = []
notes: list[str] = []


def fail(message: str) -> None:
    failures.append(message)
    print(f"verify-lesson-journey: FAIL {message}", file=sys.stderr)


def note(message: str) -> None:
    notes.append(message)
    print(f"verify-lesson-journey: NOTE {message}")


class Reply:
    """One HTTP reply, already read, with the body parsed when it is JSON."""

    def __init__(self, status: int, body: bytes, content_type: str) -> None:
        self.status = status
        self.body = body
        self.content_type = content_type

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    @property
    def json(self) -> dict:
        try:
            parsed = json.loads(self.body)
        except (ValueError, UnicodeDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}


class Client:
    """Just enough HTTP for this walk, with the demo credential attached."""

    def __init__(self, base_url: str, password: str | None) -> None:
        self.base_url = base_url.rstrip("/")
        self.password = password

    def _headers(self, extra: dict[str, str], authenticate: bool) -> dict[str, str]:
        headers = dict(extra)
        if authenticate and self.password:
            token = base64.b64encode(f"team:{self.password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        return headers

    def request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        authenticate: bool = True,
    ) -> Reply:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            method=method,
            headers=self._headers(headers or {}, authenticate),
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return Reply(
                    response.status, response.read(), response.headers.get("content-type", "")
                )
        except urllib.error.HTTPError as error:
            return Reply(error.code, error.read(), error.headers.get("content-type", ""))
        except OSError as error:
            # Unreachable is a failure of the deployment, not of this script, and
            # it must not look like a passing check.
            fail(f"{method} {path} could not be reached: {error}")
            return Reply(0, b"", "")

    def get(self, path: str, **kwargs) -> Reply:
        return self.request("GET", path, **kwargs)

    def post_json(self, path: str, payload: dict, **kwargs) -> Reply:
        return self.request(
            "POST",
            path,
            body=json.dumps(payload).encode(),
            headers={"content-type": "application/json"},
            **kwargs,
        )

    def post_upload(self, path: str, filename: str, content: bytes, options: dict) -> Reply:
        """multipart/form-data, hand-built: the PDF's bytes are the request."""
        boundary = f"----journey{uuid.uuid4().hex}"
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        )
        tail = (
            f"\r\n--{boundary}\r\n"
            'Content-Disposition: form-data; name="options"\r\n\r\n'
            f"{json.dumps(options)}\r\n"
            f"--{boundary}--\r\n"
        )
        return self.request(
            "POST",
            path,
            body=head.encode() + content + tail.encode(),
            headers={"content-type": f"multipart/form-data; boundary={boundary}"},
        )


def lesson_options() -> dict:
    return {
        "learnerName": LEARNER_NAME,
        "durationMinutes": DURATION_MINUTES,
        "preferences": PREFERENCES,
    }


def check_started(label: str, reply: Reply) -> dict | None:
    """A lesson that started: 200, a session id, and the learner's own name back."""
    if reply.status != 200:
        code = reply.json.get("code") or reply.text[:160]
        fail(f"{label}: the lesson did not start (HTTP {reply.status} {code})")
        return None
    body = reply.json
    if not body.get("sessionId"):
        fail(f"{label}: started with no sessionId")
        return None
    if body.get("studentFirstName") != LEARNER_NAME:
        fail(
            f"{label}: the tutor was not told the learner's name "
            f"(got {body.get('studentFirstName')!r})"
        )
    if not body.get("lessonTitle"):
        fail(f"{label}: started with no lesson title, so the session header has nothing to show")
    if body.get("preferences", {}).get("rumikVoice") != PREFERENCES["rumikVoice"]:
        fail(f"{label}: the chosen speaker was not carried into the session")
    print(
        f"verify-lesson-journey: {label} -> {body.get('lessonTitle')!r} "
        f"session={body['sessionId'][:8]}"
    )
    return body


def check_page(client: Client) -> None:
    reply = client.get("/")
    if reply.status != 200:
        fail(f"the lesson page answered HTTP {reply.status}")
        return
    text = reply.text
    for expected in ("Set up your lesson", "Upload a PDF"):
        if expected not in text:
            fail(f"the lesson page does not render {expected!r}; it is not the picker")
    print("verify-lesson-journey: page — the lesson picker renders")


def check_upload(client: Client) -> None:
    documents = [(path.name, path.read_bytes()) for path in UPLOAD_PDFS if path.is_file()]
    if len(documents) < 2:
        note("fewer than two checked-in PDFs were found; the collision check was NOT run")
        return
    started: list[dict] = []
    for filename, content in documents:
        reply = client.post_upload(
            LIMITS["paths"]["devLessonPlanUpload"], filename, content, lesson_options()
        )
        body = check_started(f"upload/{filename}", reply)
        if body:
            started.append(body)
    if len(started) == 2:
        first, second = started
        # The regression this exists for: a digest taken after the PDF parser has
        # detached the buffer is the digest of an empty array, so every upload
        # lands on one lesson id and one bench student.
        if first.get("lessonPlanId") == second.get("lessonPlanId"):
            fail(
                "two different lesson plans produced the SAME lesson id "
                f"({first.get('lessonPlanId')}) — the upload is not being digested"
            )
        if first.get("lessonTitle") == second.get("lessonTitle"):
            fail("two different lesson plans produced the same lesson title")


def check_refusals(client: Client) -> None:
    reply = client.post_upload(
        LIMITS["paths"]["devLessonPlanUpload"], "notes.pdf", b"this is not a PDF", lesson_options()
    )
    if reply.status == 200:
        fail("a file that is not a PDF was accepted as a lesson plan")
        return
    message = reply.json.get("message", "")
    if not message or " " not in message:
        fail(
            f"a rejected upload answered {reply.json or reply.text[:120]!r}, which gives the "
            "uploader nothing to act on"
        )
    else:
        print(f"verify-lesson-journey: refusal — {message!r}")


def check_door(client: Client) -> None:
    if not client.password:
        note(
            "no --demo-password was given, so the deployment's front door was NOT checked. "
            "On a deployment reachable from the internet, run this with the password."
        )
        return
    reply = client.get("/", authenticate=False)
    if reply.status != 401:
        fail(f"an unauthenticated request to the page answered HTTP {reply.status}, not 401")
        return
    reply = client.post_upload(
        LIMITS["paths"]["devLessonPlanUpload"], "notes.pdf", b"", lesson_options()
    )
    if reply.status == 200:
        fail("an unauthenticated request started a lesson")
    print("verify-lesson-journey: door — unauthenticated requests are refused")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:3000")
    parser.add_argument(
        "--demo-password",
        default=None,
        help="the team-demo password (username 'team'); required on a deployment that sets one",
    )
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="skip the uploaded-lesson-plan lane",
    )
    args = parser.parse_args()

    started = time.monotonic()
    client = Client(args.base_url, args.demo_password)
    print(f"verify-lesson-journey: walking {client.base_url}\n")

    check_page(client)
    if args.skip_upload:
        notes.append("--skip-upload: the uploaded-lesson-plan lane was NOT walked")
    else:
        check_upload(client)
        check_refusals(client)
    check_door(client)

    report = {
        "baseUrl": client.base_url,
        "notes": notes,
        "failures": failures,
        "passed": not failures,
        "excluded": [
            "speech, the board and teaching quality (LiveKit takes over after this point)",
            "TCY staging issuer/JWKS admission",
        ],
        "elapsedSeconds": round(time.monotonic() - started, 2),
    }
    destination = ROOT / "output" / "verification" / "lesson-journey.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nVerification manifest: {destination.relative_to(ROOT).as_posix()}")
    if failures:
        print(f"verify-lesson-journey: {len(failures)} failure(s)", file=sys.stderr)
        return 1
    print("verify-lesson-journey: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
