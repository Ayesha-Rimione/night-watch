from __future__ import annotations

import asyncio
import copy
import time

import httpx
import pytest

from app.core import session_manager as sm_module
from app.main import create_app


def make_start(session_id: str = "S-ORD", gap_timeout_ms: int = 200) -> dict:
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


def make_login(session_id: str, seq: int, success: bool = True) -> dict:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "LOGIN",
        "ts": f"2026-12-10T22:00:{seq:02d}+06:00" if seq < 60 else "2026-12-10T22:01:00+06:00",
        "received_at": "2026-12-10T22:02:00+06:00",
        "customer": {
            "id": "C-1",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 100,
            "last_active_days": 1,
            "avg_monthly_out": 10000,
            "home_geo": "Dhaka",
        },
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": success,
    }


def make_client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.asyncio
async def test_in_order_1_2_3() -> None:
    app = create_app()
    async with make_client(app) as client:
        r1 = await client.post("/decide", json=make_start("S-1"))
        r2 = await client.post("/decide", json=make_login("S-1", 2))
        r3 = await client.post("/decide", json=make_login("S-1", 3))
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 200
    assert app.state.session_manager.get_session("S-1").next_seq == 4


@pytest.mark.asyncio
async def test_out_of_order_4_then_3(monkeypatch) -> None:
    processed: list[int] = []
    orig = sm_module.process_event

    def spy(session, event):
        processed.append(event.seq)
        return orig(session, event)

    monkeypatch.setattr(sm_module, "process_event", spy)
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-OOO"))).status_code == 200
        assert (await client.post("/decide", json=make_login("S-OOO", 2))).status_code == 200

        task4 = asyncio.create_task(client.post("/decide", json=make_login("S-OOO", 4)))
        await asyncio.sleep(0.03)
        task3 = asyncio.create_task(client.post("/decide", json=make_login("S-OOO", 3)))

        r4, r3 = await asyncio.gather(task4, task3)

    assert r3.status_code == 200
    assert r4.status_code == 200
    assert processed == [1, 2, 3, 4]


@pytest.mark.asyncio
async def test_30_concurrent_events_reversed_order(monkeypatch) -> None:
    processed: list[int] = []
    orig = sm_module.process_event

    def spy(session, event):
        processed.append(event.seq)
        return orig(session, event)

    monkeypatch.setattr(sm_module, "process_event", spy)
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-30"))).status_code == 200
        seqs = list(range(31, 1, -1))
        tasks = [
            asyncio.create_task(client.post("/decide", json=make_login("S-30", seq)))
            for seq in seqs
        ]
        results = await asyncio.gather(*tasks)

    assert all(r.status_code == 200 for r in results)
    assert processed == list(range(1, 32))


@pytest.mark.asyncio
async def test_lost_seq_timeout_and_stale_seq(monkeypatch) -> None:
    processed: list[int] = []
    orig = sm_module.process_event

    def spy(session, event):
        processed.append(event.seq)
        return orig(session, event)

    monkeypatch.setattr(sm_module, "process_event", spy)
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-LOST", gap_timeout_ms=200))).status_code == 200
        assert (await client.post("/decide", json=make_login("S-LOST", 2))).status_code == 200
        assert (await client.post("/decide", json=make_login("S-LOST", 3))).status_code == 200

        t0 = time.monotonic()
        r5 = await client.post("/decide", json=make_login("S-LOST", 5))
        elapsed = time.monotonic() - t0
        assert r5.status_code == 200
        assert 0.15 <= elapsed < 1.0

        late4_a = await client.post("/decide", json=make_login("S-LOST", 4))
        late4_b = await client.post("/decide", json=make_login("S-LOST", 4))

    assert late4_a.status_code == 409
    assert late4_a.json() == {"error": "STALE_SEQ"}
    assert late4_b.status_code == 409
    assert late4_b.json() == {"error": "STALE_SEQ"}
    assert processed == [1, 2, 3, 5]
    assert 4 not in app.state.session_manager.get_session("S-LOST").responses


@pytest.mark.asyncio
async def test_two_missing_in_a_row_single_timeout() -> None:
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-GAP2", gap_timeout_ms=200))).status_code == 200
        assert (await client.post("/decide", json=make_login("S-GAP2", 2))).status_code == 200
        assert (await client.post("/decide", json=make_login("S-GAP2", 3))).status_code == 200

        t0 = time.monotonic()
        r6 = await client.post("/decide", json=make_login("S-GAP2", 6))
        elapsed = time.monotonic() - t0
        assert r6.status_code == 200
        assert elapsed < 0.6

        r4 = await client.post("/decide", json=make_login("S-GAP2", 4))
        r5 = await client.post("/decide", json=make_login("S-GAP2", 5))

    assert r4.status_code == 409 and r4.json() == {"error": "STALE_SEQ"}
    assert r5.status_code == 409 and r5.json() == {"error": "STALE_SEQ"}
    assert app.state.session_manager.get_session("S-GAP2").given_up == {4, 5}


@pytest.mark.asyncio
async def test_duplicate_and_payload_mismatch_type_aware(monkeypatch) -> None:
    counter = {"n": 0}

    def custom_process(session, event):
        counter["n"] += 1
        return 200, {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [f"CALL-{counter['n']}"],
            "actions": [],
        }

    monkeypatch.setattr(sm_module, "process_event", custom_process)
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-DUP"))).status_code == 200

        ev2 = make_login("S-DUP", 2)
        ev2["extra"] = {"flag": True, "a": 1, "b": 2}
        first = await client.post("/decide", json=ev2)
        assert first.status_code == 200

        # Same payload with different key order returns identical stored body
        ev2_reordered = {
            "extra": {"b": 2, "a": 1, "flag": True},
            "success": ev2["success"],
            "geo": ev2["geo"],
            "device_id": ev2["device_id"],
            "customer": ev2["customer"],
            "received_at": ev2["received_at"],
            "ts": ev2["ts"],
            "type": ev2["type"],
            "seq": ev2["seq"],
            "session_id": ev2["session_id"],
        }
        dup = await client.post("/decide", json=ev2_reordered)
        assert dup.status_code == 200
        assert dup.json() == first.json()
        assert counter["n"] == 2  # only seq 1 and seq 2 ran

        # true != 1
        ev2_int = copy.deepcopy(ev2)
        ev2_int["extra"]["flag"] = 1
        mismatch_bool_int = await client.post("/decide", json=ev2_int)
        assert mismatch_bool_int.status_code == 409
        assert mismatch_bool_int.json() == {"error": "PAYLOAD_MISMATCH"}

        # 1 != 1.0 != "1"
        ev2_float = copy.deepcopy(ev2)
        ev2_float["extra"]["a"] = 1.0
        assert (await client.post("/decide", json=ev2_float)).status_code == 409

        ev2_str = copy.deepcopy(ev2)
        ev2_str["extra"]["a"] = "1"
        assert (await client.post("/decide", json=ev2_str)).status_code == 409


@pytest.mark.asyncio
async def test_duplicate_while_buffered(monkeypatch) -> None:
    processed: list[int] = []

    def spy(session, event):
        processed.append(event.seq)
        return 200, {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [f"SEQ-{event.seq}"],
            "actions": [],
        }

    monkeypatch.setattr(sm_module, "process_event", spy)
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-BUF"))).status_code == 200

        ev3 = make_login("S-BUF", 3)
        t_orig = asyncio.create_task(client.post("/decide", json=ev3))
        await asyncio.sleep(0.03)
        t_dup = asyncio.create_task(client.post("/decide", json=copy.deepcopy(ev3)))

        ev3_diff = make_login("S-BUF", 3, success=False)
        r_mismatch = await client.post("/decide", json=ev3_diff)
        assert r_mismatch.status_code == 409
        assert r_mismatch.json() == {"error": "PAYLOAD_MISMATCH"}

        r_seq2 = await client.post("/decide", json=make_login("S-BUF", 2))
        assert r_seq2.status_code == 200

        r_orig, r_dup = await asyncio.gather(t_orig, t_dup)

    assert r_orig.status_code == 200
    assert r_dup.status_code == 200
    assert r_orig.json() == r_dup.json()
    assert processed == [1, 2, 3]


@pytest.mark.asyncio
async def test_invalid_400_does_not_consume_seq() -> None:
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-VAL"))).status_code == 200
        assert (await client.post("/decide", json=make_login("S-VAL", 2))).status_code == 200

        # Invalid event for seq 3 returns 400 and does NOT consume seq 3
        bad3 = make_login("S-VAL", 3)
        bad3["success"] = "yes"
        r_bad = await client.post("/decide", json=bad3)
        assert r_bad.status_code == 400
        assert r_bad.json() == {"error": "INVALID_FIELD"}

        # seq 4 buffers waiting for seq 3
        t4 = asyncio.create_task(client.post("/decide", json=make_login("S-VAL", 4)))
        await asyncio.sleep(0.03)

        # Valid seq 3 arrives -> both 3 and 4 succeed
        r3 = await client.post("/decide", json=make_login("S-VAL", 3))
        r4 = await t4

    assert r3.status_code == 200
    assert r4.status_code == 200


@pytest.mark.asyncio
async def test_two_sessions_parallel_independent() -> None:
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-A", gap_timeout_ms=500))).status_code == 200
        assert (await client.post("/decide", json=make_start("S-B", gap_timeout_ms=500))).status_code == 200

        # S-A blocks on missing seq 2
        task_a3 = asyncio.create_task(client.post("/decide", json=make_login("S-A", 3)))
        await asyncio.sleep(0.02)

        # S-B completes seq 2 immediately without waiting for S-A
        t0 = time.monotonic()
        r_b2 = await client.post("/decide", json=make_login("S-B", 2))
        assert r_b2.status_code == 200
        assert time.monotonic() - t0 < 0.2

        # Unblock S-A
        r_a2 = await client.post("/decide", json=make_login("S-A", 2))
        r_a3 = await task_a3
        assert r_a2.status_code == 200
        assert r_a3.status_code == 200


@pytest.mark.asyncio
async def test_real_1500ms_gap_timeout() -> None:
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-REAL", gap_timeout_ms=1500))).status_code == 200

        t0 = time.monotonic()
        r3 = await client.post("/decide", json=make_login("S-REAL", 3))
        elapsed = time.monotonic() - t0

    assert r3.status_code == 200
    assert 1.35 <= elapsed < 8.0


@pytest.mark.asyncio
async def test_process_event_exception_during_drain_uses_safe_fallback(monkeypatch) -> None:
    def flaky(session, event):
        if event.seq == 3:
            raise RuntimeError("boom during drain")
        return 200, dict(sm_module.ACK_BODY)

    monkeypatch.setattr(sm_module, "process_event", flaky)
    app = create_app()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-ERR"))).status_code == 200
        t3 = asyncio.create_task(client.post("/decide", json=make_login("S-ERR", 3)))
        await asyncio.sleep(0.02)
        r2 = await client.post("/decide", json=make_login("S-ERR", 2))
        r3 = await t3

    assert r2.status_code == 200
    assert r3.status_code == 200
    assert r3.json() == sm_module.ACK_BODY
