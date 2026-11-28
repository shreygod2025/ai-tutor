import asyncio
import json
import threading
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from tutor_agent.checkpoint import CheckpointClient, CheckpointConflict
from tutor_agent.config import PROVIDERS
from tutor_agent.limits import COST, MATERIALS
from tutor_agent.usage import (
    merge_rows,
    output_reservation,
    price_llm,
    usage_rows,
)


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return json.dumps(self.payload).encode()


@pytest.mark.parametrize("cancellations", [1, 2])
def test_cancelled_save_waits_for_commit_before_next_revision(monkeypatch, cancellations):
    started = threading.Event()
    release = threading.Event()
    bodies = []
    client = CheckpointClient(
        base_url="http://internal.invalid", secret="fixture-secret",
        session_id="session", tenant_id="tenant",
    )

    def urlopen(request, **_kwargs):
        body = json.loads(request.data)
        bodies.append(body)
        revision = len(bodies)
        if revision == 1:
            started.set()
            assert release.wait(MATERIALS["checkpoint"]["requestTimeoutSeconds"])
        assert body["expectedRevision"] == revision - 1
        return Response({"revision": revision, "workerId": client.worker_id})

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)

    async def run():
        first = asyncio.create_task(client.write("save"))
        try:
            await asyncio.to_thread(started.wait)
            for _ in range(cancellations):
                first.cancel()
                await asyncio.sleep(0)
            assert not first.done(), "cancellation must not release an in-flight commit"
            second = asyncio.create_task(client.write("save"))
            await asyncio.sleep(0)
            assert len(bodies) == 1
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        await second
        assert client.current["revision"] == 2

    asyncio.run(run())


def test_checkpoint_lost_response_retry_reuses_exact_operation(monkeypatch):
    bodies = []
    client = CheckpointClient(
        base_url="http://internal.invalid",
        secret="fixture-secret",
        session_id="session",
        tenant_id="tenant",
    )

    def urlopen(request, **_kwargs):
        body = json.loads(request.data)
        bodies.append(body)
        assert request.headers["Authorization"] == "Bearer fixture-secret"
        if len(bodies) == 1:
            raise OSError("response lost after server commit")
        return Response({"revision": 1, "workerId": client.worker_id, "leaseGeneration": 1})

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)
    monkeypatch.setattr("tutor_agent.checkpoint.asyncio.sleep", no_sleep)
    asyncio.run(client.write("claim"))
    assert bodies[0] == bodies[1]
    assert client.current["revision"] == 1


@pytest.mark.parametrize("code", [401, 403, 404, 409, 410])
def test_checkpoint_authority_or_deadline_failures_never_retry(monkeypatch, code):
    calls = []

    def urlopen(request, **_kwargs):
        calls.append(request)
        raise HTTPError(request.full_url, code, "rejected", {}, None)

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)
    client = CheckpointClient(
        base_url="http://internal.invalid",
        secret="fixture-secret",
        session_id="session",
        tenant_id="tenant",
    )
    with pytest.raises(CheckpointConflict):
        asyncio.run(client.write("save"))
    assert len(calls) == 1


def test_cached_input_is_subtracted_from_full_input_and_output_stays_total():
    row = {
        "provider": PROVIDERS["llm"]["provider"],
        "model": PROVIDERS["llm"]["model"],
        "inputTokens": 1000,
        "cachedInputTokens": 800,
        "outputTokens": 100,
    }
    price = price_llm(row)
    rate = next(rate for rate in COST["modelRates"] if rate["model"] == row["model"])
    expected = (
        200 * rate["inputUsdPerMillionTokens"]
        + 800 * rate["cachedInputUsdPerMillionTokens"]
        + 100 * rate["outputUsdPerMillionTokens"]
    ) / COST["tokensPerMillion"]
    assert price["meteredUsd"] == pytest.approx(expected)
    metric = SimpleNamespace(
        type="llm_usage",
        provider=row["provider"],
        model=row["model"],
        input_tokens=1000,
        input_cached_tokens=800,
        output_tokens=100,
        reasoning_tokens=70,
    )
    assert usage_rows(SimpleNamespace(model_usage=[metric])) == [row]


def test_recovery_adds_new_process_usage_to_saved_base_once():
    saved = [
        {
            "provider": PROVIDERS["llm"]["provider"],
            "model": PROVIDERS["llm"]["model"],
            "inputTokens": 20,
            "cachedInputTokens": 10,
            "outputTokens": 5,
        }
    ]
    current = [{**saved[0], "inputTokens": 7, "cachedInputTokens": 0, "outputTokens": 2}]
    first = merge_rows(saved, current)
    repeated = merge_rows(saved, current)
    assert first == repeated
    assert first[0]["inputTokens"] == 27
    assert first[0]["outputTokens"] == 7


def test_unknown_model_is_explicitly_unpriced_and_invalid_cache_counter_rejects():
    row = {
        "provider": "unknown",
        "model": "unknown",
        "inputTokens": 10,
        "cachedInputTokens": 0,
        "outputTokens": 3,
    }
    assert price_llm(row)["pricingStatus"] == "unpriced"
    assert price_llm(row)["meteredUsd"] is None
    with pytest.raises(ValueError, match="subset"):
        price_llm({
            **row, "provider": PROVIDERS["llm"]["provider"],
            "model": PROVIDERS["llm"]["model"], "cachedInputTokens": 20,
        })


def test_output_reservation_covers_every_configured_model_attempt_and_rejects_unknown():
    from tutor_agent.limits import SESSION

    models = [PROVIDERS["llm"]["model"]]
    tokens = SESSION["llm"]["maxOutputTokens"]
    attempts = 1 + SESSION["llm"]["maxRetries"]
    provider = PROVIDERS["llm"]["provider"]
    total = output_reservation(provider, models, tokens=tokens, attempts=attempts)
    expected = sum(
        rate["outputUsdPerMillionTokens"] for rate in COST["modelRates"] if rate["model"] in models
    ) * tokens * attempts / COST["tokensPerMillion"]
    assert total == pytest.approx(expected)
    with pytest.raises(ValueError, match="unpriced"):
        output_reservation(provider, ["unknown"], tokens=tokens, attempts=attempts)


def test_live_snapshot_is_taken_after_waiting_for_checkpoint_lock():
    async def exercise():
        client = CheckpointClient(
            base_url="http://fixture", secret="fixture", session_id="s", tenant_id="t"
        )
        state = {"step": "before"}
        bodies = []
        async def request(body):
            bodies.append(body)
            return {"revision": 1, "workerId": client.worker_id}
        client._request = request
        await client._lock.acquire()
        pending = asyncio.create_task(client.write("save", lambda: dict(state)))
        await asyncio.sleep(0)
        state["step"] = "committed"
        client._lock.release()
        await pending
        assert bodies[0]["checkpoint"] == {"step": "committed"}
    asyncio.run(exercise())


def test_claim_waits_out_a_lease_the_previous_worker_still_holds(monkeypatch):
    """A replacement worker is dispatched only once no tutor is in the room, so a lease
    the previous worker still holds is a dead worker's (renewed every leaseSeconds/3,
    never released): the claim waits for it to run out instead of crashing the job."""
    calls = []
    slept = []

    def urlopen(request, **_kwargs):
        calls.append(request)
        if request.data is None:
            return Response({"revision": 7})
        if len([c for c in calls if c.data is not None]) < 3:
            raise HTTPError(request.full_url, 409, "worker_lease_held", {}, None)
        return Response({"revision": 8, "workerId": client.worker_id, "leaseGeneration": 2})

    async def no_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)
    monkeypatch.setattr("tutor_agent.checkpoint.asyncio.sleep", no_sleep)
    client = CheckpointClient(
        base_url="http://internal.invalid", secret="fixture-secret",
        session_id="session", tenant_id="tenant",
    )
    saved = asyncio.run(client.claim())
    assert saved["revision"] == 8
    assert client.current["revision"] == 8
    # Every try reads the checkpoint again first: the revision it claims against is current.
    assert [c.data is None for c in calls] == [True, False, True, False, True, False]
    assert sum(slept) >= 2 * MATERIALS["checkpoint"]["retrySeconds"]


def test_claim_gives_up_once_the_lease_window_has_passed(monkeypatch):
    calls = []

    def urlopen(request, **_kwargs):
        calls.append(request)
        if request.data is None:
            return Response({"revision": 7})
        raise HTTPError(request.full_url, 409, "worker_lease_held", {}, None)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)
    monkeypatch.setattr("tutor_agent.checkpoint.asyncio.sleep", no_sleep)
    client = CheckpointClient(
        base_url="http://internal.invalid", secret="fixture-secret",
        session_id="session", tenant_id="tenant",
    )
    with pytest.raises(CheckpointConflict):
        asyncio.run(client.claim())
    policy = MATERIALS["checkpoint"]
    writes = [c for c in calls if c.data is not None]
    assert len(writes) == policy["leaseSeconds"] // policy["retrySeconds"] + 1


@pytest.mark.parametrize("code", [401, 403, 404, 410])
def test_claim_never_waits_on_an_authority_or_deadline_refusal(monkeypatch, code):
    calls = []

    def urlopen(request, **_kwargs):
        calls.append(request)
        if request.data is None:
            return Response({"revision": 7})
        raise HTTPError(request.full_url, code, "rejected", {}, None)

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)
    client = CheckpointClient(
        base_url="http://internal.invalid", secret="fixture-secret",
        session_id="session", tenant_id="tenant",
    )
    with pytest.raises(CheckpointConflict):
        asyncio.run(client.claim())
    assert len([c for c in calls if c.data is not None]) == 1
