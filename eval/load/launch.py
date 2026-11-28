"""Launching a lesson the way TCY's backend does: a launch, and a token that signs it.

Nothing here talks to a network. ``canonical_json`` is the same encoding as
``canonicalLaunchJson`` in ``packages/contracts/src/lessons.ts``; the test pins it to the
digest in TCY's guide.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
LIMITS = json.loads((REPO_ROOT / "packages/contracts/limits.json").read_text(encoding="utf-8"))

AUDIENCE = "ai-language-tutor"
#: A load learner's id; the report finds its own sessions in the admin list by this prefix.
STUDENT_PREFIX = "load-"


def canonical_json(value: Any) -> str:
    """Object keys sorted recursively, arrays in order, no whitespace."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def launch_sha256(launch: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(launch).encode("utf-8")).hexdigest()


def _segment(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def sign_hs256(claims: dict[str, Any], secret: str) -> str:
    """A compact JWT signed with the deployment's shared secret."""
    header = _segment(canonical_json({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _segment(canonical_json(claims).encode("utf-8"))
    signature = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{_segment(signature)}"


def lesson_launch(
    topic_id: str, category_id: str, student_id: str, minutes: int, run_id: str
) -> dict[str, Any]:
    return {
        "contractVersion": LIMITS["lesson"]["launchContractVersion"],
        "categoryId": category_id,
        "topicId": topic_id,
        "plannerSessionId": f"load-{run_id}-{student_id}",
        "durationMinutes": minutes,
        "student": {"id": student_id, "name": "Load Learner"},
    }


def _times(now: float) -> dict[str, Any]:
    issued = int(now)
    return {
        "aud": AUDIENCE,
        "iat": issued,
        "exp": issued + int(LIMITS["jwt"]["maxTtlSeconds"]),
        "jti": str(uuid.uuid4()),
    }


def student_claims(
    launch: dict[str, Any], *, org: str, issuer: str, now: float | None = None
) -> dict[str, Any]:
    """The claims of a student's token for ``launch`` (docs/integration/launch-and-jwt.md)."""
    return {
        "iss": issuer,
        "org": org,
        "role": "student",
        "mode": LIMITS["enums"]["mode"][0],
        "sub": launch["student"]["id"],
        "sid": launch["plannerSessionId"],
        "topicId": launch["topicId"],
        "locale": launch.get("language", LIMITS["enums"]["locale"][0]),
        "launchSha256": launch_sha256(launch),
        **_times(time.time() if now is None else now),
    }


def admin_claims(*, org: str, issuer: str, now: float | None = None) -> dict[str, Any]:
    """The claims of an administrator's token, for reading the run's session records."""
    return {
        "iss": issuer,
        "org": org,
        "role": "admin",
        "mode": LIMITS["enums"]["mode"][0],
        "sub": "load-run",
        "sid": "load-run",
        "locale": LIMITS["enums"]["locale"][0],
        **_times(time.time() if now is None else now),
    }


def livekit_url(returned: str, base_url: str) -> str:
    """The address a browser on ``base_url`` dials, as ``lib/livekit/clientUrl.ts`` decides it:
    a secure address is used as given; otherwise a page served over HTTPS dials its own host."""
    if returned.startswith("wss:"):
        return returned
    scheme, _, rest = base_url.partition("://")
    host = rest.split("/", 1)[0]
    if host.split(":")[0] in ("localhost", "127.0.0.1"):
        return returned
    return f"wss://{host}" if scheme == "https" else returned


def launch_spacing(per_minute: int) -> float:
    """Seconds between launches that keep one address under the launch rate limit."""
    return LIMITS["session"]["secondsPerMinute"] / per_minute
