"""Run the load: ``python -m eval.load --help``. See ``eval/load/README.md``."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from eval.load import launch as launching
from eval.load import report
from eval.load.launch import LIMITS, REPO_ROOT

CLIPS = REPO_ROOT / "content/tcy/pte-mock-test-1/instructions/repeat-sentence/examples"
OUT_ROOT = REPO_ROOT / "tmp" / "load"
#: Launches a minute from this one address, kept under the launch rate limit.
LAUNCH_HEADROOM = 2
#: After the learners leave, how long the worker takes to notice and write its records.
RECORD_MARGIN_SECONDS = 15


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m eval.load",
        description="Open many real lessons at once and time the tutor. Every session is "
        "billed by the speech and model providers.",
    )
    parser.add_argument("--base-url", required=True, help="the tutor's address, e.g. https://tutor.example.com")
    parser.add_argument("--topic-id", help="a topic already published and ready")
    parser.add_argument("--category-id", help="the category the topic was published under")
    parser.add_argument("--sessions", type=int, default=LIMITS["slo"]["concurrentSessions"])
    parser.add_argument("--minutes", type=int, default=5, help="how long each learner stays")
    parser.add_argument("--org", default="tcy", help="the tenant: the token's org claim")
    parser.add_argument("--issuer", default="https://tcyonline.com", help="the token's iss claim")
    parser.add_argument(
        "--secret-env",
        default="PLATFORM_JWT_HS_SECRET",
        help="NAME of the environment variable holding the deployment's HS256 signing secret",
    )
    parser.add_argument(
        "--launches",
        type=Path,
        help="a file of launches signed elsewhere, one JSON object {platformToken, launch} a "
        "line, for a deployment whose tokens only TCY can sign",
    )
    parser.add_argument(
        "--per-minute", type=int, help="launches a minute (default: under the rate limit)"
    )
    parser.add_argument("--livekit-url", help="dial LiveKit here instead of where a browser would")
    parser.add_argument(
        "--clips", type=Path, default=CLIPS, help="a folder of recordings the learners say"
    )
    parser.add_argument("--insecure", action="store_true", help="accept a self-signed certificate")
    parser.add_argument("--name", help="the report's folder under tmp/load/")
    parser.add_argument(
        "--confirm-spend",
        action="store_true",
        help="required: every session calls the paid speech and model providers",
    )
    return parser.parse_args()


def signed_launches(args: argparse.Namespace, run_id: str) -> list[dict[str, Any]]:
    """One ``{platformToken, launch}`` per learner. Tokens are minted just before use."""
    if args.launches:
        lines = args.launches.read_text(encoding="utf-8").splitlines()
        rows = [json.loads(line) for line in lines if line.strip()]
        return rows[: args.sessions]
    if not args.topic_id or not args.category_id:
        raise SystemExit(
            "give --topic-id and --category-id, or --launches with launches signed elsewhere"
        )
    return [
        {"launch": launching.lesson_launch(
            args.topic_id, args.category_id, f"{launching.STUDENT_PREFIX}{run_id}-{n:03d}",
            args.minutes, run_id,
        )}
        for n in range(1, args.sessions + 1)
    ]


async def one_learner(
    http: Any,
    args: argparse.Namespace,
    secret: str | None,
    body: dict[str, Any],
    clips: list[bytes],
    delay: float,
) -> dict[str, Any]:
    from eval.load.learner import Learner

    await asyncio.sleep(delay)
    launch = body["launch"]
    student = launch["student"]["id"]
    token = body.get("platformToken") or launching.sign_hs256(
        launching.student_claims(launch, org=args.org, issuer=args.issuer), secret or ""
    )
    try:
        async with http.post(
            f"{args.base_url.rstrip('/')}/api/session/initialize",
            json={"platformToken": token, "launch": launch},
        ) as response:
            answer = await response.json(content_type=None)
            if response.status != 200:
                error = f"{response.status} {answer.get('code', '')}".strip()
                return {"learner": student, "error": error}
    except Exception as error:  # noqa: BLE001 - a refused connection is a result, not a crash
        return {"learner": student, "error": type(error).__name__}
    url = args.livekit_url or launching.livekit_url(answer["livekitUrl"], args.base_url)
    try:
        result = await Learner(student, clips).run(url, answer["livekitToken"], args.minutes * 60)
    except Exception as error:  # noqa: BLE001
        result = {"learner": student, "error": f"room {type(error).__name__}"}
    return {**result, "sessionId": answer["sessionId"], "launchedAt": time.time()}


async def session_records(
    http: Any, args: argparse.Namespace, secret: str, run_id: str
) -> list[dict[str, Any]]:
    """This run's rows from the administrator's session list."""
    token = launching.sign_hs256(launching.admin_claims(org=args.org, issuer=args.issuer), secret)
    async with http.get(
        f"{args.base_url.rstrip('/')}/api/admin/session-costs",
        headers={"Authorization": f"Bearer {token}"},
    ) as response:
        if response.status != 200:
            raise RuntimeError(f"session list refused: {response.status}")
        rows = (await response.json())["sessions"]
    mine = f"{launching.STUDENT_PREFIX}{run_id}-"
    return [row for row in rows if str(row.get("studentId", "")).startswith(mine)]


async def run(args: argparse.Namespace) -> int:
    import aiohttp

    from eval.load.learner import load_clip

    secret = os.environ.get(args.secret_env) or None
    if not args.launches and not secret:
        raise SystemExit(
            f"set {args.secret_env} to the deployment's signing secret, or give --launches"
        )
    run_id = uuid.uuid4().hex[:8]
    bodies = signed_launches(args, run_id)
    limit = int(LIMITS["rateLimit"]["sessionInitPerMinutePerIp"])
    per_minute = args.per_minute or max(1, limit - LAUNCH_HEADROOM)
    spacing = launching.launch_spacing(per_minute)
    print(
        f"load      {len(bodies)} sessions of {args.minutes} min on {args.base_url}, "
        f"one launch every {spacing:.1f} s ({(len(bodies) - 1) * spacing / 60:.1f} min to ramp)"
    )
    if not args.confirm_spend:
        print("          every session is billed by the providers; add --confirm-spend to run")
        return 2
    clips = [
        load_clip(path)
        for path in sorted(args.clips.iterdir())
        if path.suffix.lower() in (".mp3", ".wav")
    ]
    if not clips:
        raise SystemExit(f"no recordings in {args.clips}")
    verify: Any = None
    if args.insecure:
        verify = ssl.create_default_context()
        verify.check_hostname = False
        verify.verify_mode = ssl.CERT_NONE
    connector = aiohttp.TCPConnector(ssl=verify, limit=0)
    async with aiohttp.ClientSession(connector=connector) as http:
        learners = await asyncio.gather(
            *(
                one_learner(http, args, secret, body, clips, n * spacing)
                for n, body in enumerate(bodies)
            )
        )
        records = None
        if secret:
            departure = LIMITS["livekit"]["departureTimeoutSeconds"]
            await asyncio.sleep(departure + RECORD_MARGIN_SECONDS)
            try:
                records = await session_records(http, args, secret, run_id)
            except Exception as error:  # noqa: BLE001
                print(f"records   not read: {error}")
    summary = report.summarise(list(learners), records, planned=len(bodies))
    folder = OUT_ROOT / (args.name or f"{time.strftime('%Y%m%dT%H%M%S')}-{run_id}")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.json").write_text(
        json.dumps(
            {"summary": summary, "learners": learners, "records": records},
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    for line in report.lines(summary):
        print(line)
    print(f"report    {folder}")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(arguments())))
