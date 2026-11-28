"""The session's one checkpoint writer: requests never wait, the newest state wins, and only
the session's end awaits durability."""

import asyncio
import json
import logging

import pytest

from support import run_virtual
from tutor_agent.checkpoint import (
    CheckpointClient,
    CheckpointConflict,
    CheckpointUnwritable,
    CheckpointWriter,
)
from tutor_agent.limits import MATERIALS

#: A checkpoint write as production measured it from the web's region to the database's.
SAVE_SECONDS = 1.75


def test_requests_return_at_once_and_everything_asked_during_a_write_goes_out_in_the_next():
    async def run():
        version = 0
        snapshots = []

        async def write(full):
            snapshots.append((version, full))
            await asyncio.sleep(SAVE_SECONDS)

        writer = CheckpointWriter(write)
        loop = asyncio.get_running_loop()
        started = loop.time()
        writer.request()
        # A request is never waited on: no time has passed.
        assert loop.time() == started and writer.dirty
        await asyncio.sleep(0)
        for version in range(1, 30):
            writer.request()  # thirty more changes while the first write is in flight
            await asyncio.sleep(0.05)
        await writer.flush()
        # The first write took the state when it began; the rest were one more write, of
        # the newest state; the flush's own write found nothing newer to add.
        assert snapshots[0] == (0, True)
        assert snapshots[1] == (29, True)
        assert len(snapshots) <= 3 and not writer.dirty

    run_virtual(run())


def test_flush_waits_through_a_write_that_began_after_it():
    async def run():
        done = []

        async def write(full):
            await asyncio.sleep(SAVE_SECONDS)
            done.append(asyncio.get_running_loop().time())

        writer = CheckpointWriter(write)
        writer.request()
        await asyncio.sleep(1.0)  # a write is in flight
        before = asyncio.get_running_loop().time()
        await writer.flush()
        # The write in flight did not hold the flushed state: the flush waited for the next.
        assert len(done) == 2 and done[-1] >= before + SAVE_SECONDS

    run_virtual(run())


def test_a_conflict_stops_the_writer_and_reaches_every_waiter():
    async def run():
        writes = []

        async def write(full):
            writes.append(full)
            await asyncio.sleep(SAVE_SECONDS)
            raise CheckpointConflict("worker ownership lost", 409)

        writer = CheckpointWriter(write)
        first = asyncio.create_task(writer.flush())
        second = asyncio.create_task(writer.flush())
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert all(isinstance(error, CheckpointConflict) for error in results)
        writer.request()
        with pytest.raises(CheckpointConflict):
            await writer.flush()
        assert writes == [True]

    run_virtual(run())


def test_a_session_that_ended_stops_the_writer_and_releases_its_waiters():
    async def run():
        writes = []

        async def write(full):
            writes.append(full)
            await asyncio.sleep(SAVE_SECONDS)
            return False

        writer = CheckpointWriter(write)
        await asyncio.gather(writer.flush(), writer.flush())
        writer.request()
        await writer.flush()
        assert writes == [True]

    run_virtual(run())


def test_a_failed_write_is_tried_again_and_releases_the_session_end_meanwhile():
    async def run():
        attempts = []

        async def write(full):
            attempts.append(asyncio.get_running_loop().time())
            await asyncio.sleep(SAVE_SECONDS)
            if len(attempts) == 1:
                raise OSError("connection reset")

        writer = CheckpointWriter(write, retry_seconds=1.0)
        writer.request()
        # The end's flush is released by the failed attempt (best effort), not held for ever.
        await writer.flush()
        await asyncio.sleep(10)
        # The change was written once storage answered again.
        assert len(attempts) >= 2 and not writer.dirty and writer.writes >= 1

    run_virtual(run())


class _Response:
    def __init__(self, body: dict) -> None:
        self._raw = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self, _limit: int) -> bytes:
        return self._raw


def _client(monkeypatch, sent: list[bool]) -> CheckpointClient:
    """A real client whose HTTP is answered in the loop: ``sent`` records, for each post
    that reached the network, whether it carried a checkpoint."""
    client = CheckpointClient(
        base_url="http://fixture.invalid", secret="fixture",
        session_id="session", tenant_id="tenant",
    )

    def urlopen(request, timeout):
        sent.append("checkpoint" in json.loads(request.data))
        return _Response({"revision": len(sent), "workerId": client.worker_id})

    async def inline(send):
        return send()

    monkeypatch.setattr("tutor_agent.checkpoint.urlopen", urlopen)
    monkeypatch.setattr(asyncio, "to_thread", inline)
    return client


def test_a_checkpoint_over_the_transport_budget_is_not_retried_and_the_lease_is_renewed(
    caplog, monkeypatch,
):
    """A lesson whose checkpoint is over the transport budget fails the same way however
    often it is sent: it is logged once, saying what is not saved, never retried as it is,
    and the lease is still renewed. The lesson's next change is tried afresh."""
    budget = int(MATERIALS["checkpoint"]["maxPayloadBytes"])
    sent: list[bool] = []

    async def run():
        client = _client(monkeypatch, sent)
        attempts: list[bool] = []

        async def write(full):
            attempts.append(full)
            await client.write("save", (lambda: {"board": "x" * budget}) if full else None)

        writer = CheckpointWriter(
            write, retry_seconds=1.0, clock=lambda: asyncio.get_running_loop().time(),
        )
        writer.request()
        await asyncio.sleep(30)
        # Never tried again as it is (a transient failure is, every retry_seconds).
        assert attempts == [True] and sent == []
        errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
        assert len(errors) == 1
        assert "exceeds transport budget" in errors[0] and "is not saved" in errors[0]
        # The heartbeat still renews the lease, with a write that carries no checkpoint.
        writer.renew(quiet_seconds=10)
        await asyncio.sleep(1)
        assert attempts == [True, False] and sent == [False]
        # The next change is tried afresh; the failure is not logged again.
        writer.request()
        await asyncio.sleep(5)
        assert attempts == [True, False, True]
        # A full write that owed the lease too: the lease goes out at once without it.
        writer.request()
        writer.renew(quiet_seconds=0)
        await asyncio.sleep(5)
        assert attempts[-2:] == [True, False] and sent == [False, False]
        assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 1
        await writer.flush()  # the session's end is released, never held
        await writer.close()
        assert writer.dirty  # what was not saved is still known as unsaved

    run_virtual(run())


def test_a_snapshot_that_cannot_be_taken_is_a_checkpoint_that_cannot_be_written(monkeypatch):
    sent: list[bool] = []

    async def run():
        client = _client(monkeypatch, sent)

        def broken():
            raise AttributeError("'NoneType' object has no attribute 'snapshot'")

        with pytest.raises(CheckpointUnwritable) as caught:
            await client.write("save", broken)
        assert isinstance(caught.value.__cause__, AttributeError) and sent == []
        # The lease alone still goes out.
        await client.write("save", None)
        assert sent == [False]

    run_virtual(run())


@pytest.mark.parametrize("value", [float("nan"), object(), "half an emoji \ud83d"])
def test_a_checkpoint_json_cannot_carry_is_unwritable_and_never_sent(monkeypatch, value):
    sent: list[bool] = []

    async def run():
        client = _client(monkeypatch, sent)
        with pytest.raises(CheckpointUnwritable):
            await client.write("save", {"usage": {"value": value}})
        assert sent == []

    run_virtual(run())


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_checkpoint_the_web_app_refuses_as_sent_is_unwritable_at_once(monkeypatch, status):
    from urllib.error import HTTPError

    posts: list[int] = []

    async def run():
        client = _client(monkeypatch, [])

        def refused(request, timeout):
            posts.append(1)
            raise HTTPError(request.full_url, status, "refused", {}, None)

        monkeypatch.setattr("tutor_agent.checkpoint.urlopen", refused)
        with pytest.raises(CheckpointUnwritable):
            await client.write("save", {"board": "as it was"})
        assert posts == [1]  # never sent again: the same body is refused the same way

    run_virtual(run())


def test_the_lease_is_renewed_while_checkpoints_keep_failing_on_the_way():
    """Full writes fail every time (the web app answers 500 for that body): the lease the
    heartbeat asked for still goes out, so the session's record is not fenced off."""

    async def run():
        attempts: list[bool] = []

        async def write(full):
            attempts.append(full)
            await asyncio.sleep(0.1)
            if full:
                raise OSError("HTTP Error 500")

        writer = CheckpointWriter(
            write, retry_seconds=1.0, clock=lambda: asyncio.get_running_loop().time(),
            min_interval=0,
        )
        writer.renew(quiet_seconds=0)
        writer.request()
        await asyncio.sleep(5)
        assert attempts[:2] == [True, False]  # the lease went out right after the failure
        assert attempts.count(True) >= 3  # and the checkpoint is still tried again
        await writer.close()

    run_virtual(run())


def test_a_lease_only_write_never_releases_the_session_ends_checkpoint():
    """The session's end asked for its checkpoint while a full write that owed the lease was
    failing: the lease that goes out next carries no checkpoint, so it must not release the
    end's wait; the end's own checkpoint is tried."""

    async def run():
        #: Writes that had ended, with when each began.
        ended: list[tuple[bool, float]] = []
        loop = asyncio.get_running_loop()

        async def write(full):
            began = loop.time()
            try:
                await asyncio.sleep(SAVE_SECONDS)
                if full:
                    raise CheckpointUnwritable("checkpoint exceeds transport budget")
            finally:
                ended.append((full, began))

        writer = CheckpointWriter(write, retry_seconds=1.0, clock=loop.time)
        writer.renew(quiet_seconds=0)
        writer.request()
        await asyncio.sleep(0.1)  # the full write that owes the lease is in flight
        asked = loop.time()
        await writer.flush()
        # By the time the end's wait is over, a checkpoint asked for after it was tried.
        assert any(full and began >= asked for full, began in ended), ended
        await writer.close()

    run_virtual(run())


def test_the_learners_words_reach_a_checkpoint_as_postgres_can_keep_them():
    """A NUL (Postgres's jsonb refuses it) or half an emoji in what the learner said or
    shared is made storable where the lesson enters the checkpoint, as the journal does."""
    from support import SessionRig
    from tutor_agent.checkpoint import lesson_snapshot

    async def run():
        rig = SessionRig()
        rig.live.remember_file(
            "upload-1", kind="document", asked="read\x00 this", about="page\x00 one \ud83d",
        )
        saved = json.dumps(lesson_snapshot(rig.state), ensure_ascii=False)
        assert "\x00" not in saved and "\ud83d" not in saved
        assert "read this" in saved and "page one �" in saved
        saved.encode("utf-8")  # every string is encodable
        await rig.close()

    run_virtual(run())


def test_the_lease_is_renewed_without_a_checkpoint_only_when_nothing_was_written_lately():
    async def run():
        writes = []

        async def write(full):
            writes.append(full)
            await asyncio.sleep(SAVE_SECONDS)

        writer = CheckpointWriter(write, clock=lambda: asyncio.get_running_loop().time())
        writer.request()
        await asyncio.sleep(SAVE_SECONDS + 0.1)
        writer.renew(quiet_seconds=10)  # a write landed moments ago: nothing to renew
        await asyncio.sleep(SAVE_SECONDS + 0.1)
        assert writes == [True]
        await asyncio.sleep(10)
        writer.renew(quiet_seconds=10)
        await asyncio.sleep(SAVE_SECONDS + 0.1)
        assert writes == [True, False]

    run_virtual(run())


def test_close_drops_a_retry_and_ends_the_writer():
    async def run():
        async def write(full):
            raise OSError("down")

        writer = CheckpointWriter(write, retry_seconds=60)
        writer.request()
        await asyncio.sleep(1)
        await writer.close()
        assert not writer.writing
        writer.request()
        await writer.flush()  # a closed writer has nothing to wait for

    run_virtual(run())


def test_the_newest_state_is_written_through_the_client_revision_lock():
    async def run():
        client = CheckpointClient(
            base_url="http://fixture.invalid", secret="fixture",
            session_id="session", tenant_id="tenant",
        )
        version = 0
        bodies = []

        async def request(body):
            bodies.append(body)
            await asyncio.sleep(SAVE_SECONDS)
            return {"revision": len(bodies), "workerId": client.worker_id}

        client._request = request

        async def write(full):
            await client.write(
                "save", (lambda: {"version": version}) if full else None
            )

        writer = CheckpointWriter(write)
        writer.request()
        await asyncio.sleep(0.5)
        version = 1
        writer.request()
        version = 2
        writer.request()
        await writer.flush()
        # Each write took the state when it began, against the revision before it.
        assert [body.get("checkpoint") for body in bodies[:2]] == [{"version": 0}, {"version": 2}]
        assert [body["expectedRevision"] for body in bodies] == list(range(len(bodies)))
        writer.renew()
        await asyncio.sleep(SAVE_SECONDS + 0.1)
        assert "checkpoint" not in bodies[-1]

    run_virtual(run())


def test_background_changes_are_written_once_per_minimum_interval_and_a_turn_at_once():
    """Usage ticks every fifth of a second asked for a save each (live, 3 Nov 2026: about
    80 a minute per session). They are written once per ``min_interval``, the newest state
    each time; a turn's boundary is written at once, and so is the session's end."""
    interval = 5.0

    async def run():
        loop = asyncio.get_running_loop()
        began: list[tuple[float, bool]] = []

        async def write(full):
            began.append((loop.time(), full))
            await asyncio.sleep(0.4)

        writer = CheckpointWriter(write, clock=loop.time, min_interval=interval)
        for _ in range(150):  # thirty seconds of usage ticks
            writer.request()
            await asyncio.sleep(0.2)
        assert 1 <= len(began) <= 30 / interval + 1
        starts = [at for at, _full in began]
        assert all(b - a >= interval for a, b in zip(starts, starts[1:], strict=False))
        # A turn's boundary does not wait for the interval.
        await asyncio.sleep(1.0)
        asked = loop.time()
        writer.request(prompt=True)
        await asyncio.sleep(0.1)
        assert began[-1][0] - asked < 0.1
        # Nor does the session's end.
        writer.request()
        asked = loop.time()
        await writer.flush()
        assert loop.time() - asked < interval
        await writer.close()

    run_virtual(run())
