"""Authenticated worker-to-web bridge for the final cursor and cost tape."""

from __future__ import annotations

import asyncio
import json
from urllib.request import Request, urlopen


async def post_session_record(record: object, *, base_url: str, secret: str) -> None:
    payload = record.as_payload()  # type: ignore[attr-defined]
    url = f"{base_url.rstrip('/')}/api/session/{payload['sessionId']}/end"

    def send() -> None:
        request = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=5) as response:  # noqa: S310 - configured internal URL
            if response.status not in {200, 204}:
                raise RuntimeError(f"session-end callback returned {response.status}")

    await asyncio.to_thread(send)


__all__ = ["post_session_record"]
