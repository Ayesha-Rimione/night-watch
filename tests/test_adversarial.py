from __future__ import annotations

import asyncio
import copy
import time

import httpx
import pytest

from app.main import create_app
from scripts.run_night0 import run_night0


def make_customer(cid: str = "C-1", avg: int = 20000, home_geo: str = "Dhaka") -> dict:
    return {
        "id": cid,
        "segment": "ELDERLY",
        "age_band": "60+",
        "account_age_days": 900,
        "last_active_days": 3,
        "avg_monthly_out": avg,
        "home_geo": home_geo,
    }


def make_start(
    session_id: str,
    rules: list[dict],
    *,
    balance: int = 100000,
    hold_cap: int = 5,
    gap_ms: int = 200,
    default_decision: str = "APPROVE",
    default_reason: str = "NONE",
) -> dict:
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_cap,
            "gap_timeout_ms": gap_ms,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": balance},
                {"account_id": "A-2", "customer_id": "C-2", "balance": balance},
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": default_decision, "reason": default_reason},
                "rules": rules,
            },
        },
    }


def make_transfer(
    session_id: str,
    seq: int,
    *,
    amount: int = 1000,
    ts: str = "2026-12-10T22:10:00+06:00",
    rail: str = "NPSB",
    cp_id: str = "X-1",
    first_seen: str | None = None,
    memo: str | None = "ok",
    include_memo: bool = True,
) -> dict:
    ev = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(),
        "account_id": "A-1",
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": cp_id,
            "bank": "Bank",
            "name": "Payee",
            "first_seen": first_seen,
        },
    }
    if include_memo:
        ev["memo"] = memo
    return ev


def make_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://adv")


@pytest.mark.asyncio
async def test_night0_script_100_percent() -> None:
    rc = await run_night0()
    assert rc == 0


@pytest.mark.asyncio
async def test_30_concurrent_requests_with_compiled_rules() -> None:
    app = create_app()
    rules = [
        {
            "id": "R-BIG",
            "priority": 10,
            "enabled": True,
            "text": "If the amount is 5000 Taka or more, hold it as an account takeover, and don't check any further rules.",
        }
    ]
    t0 = time.perf_counter()
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-30C", rules, balance=10000, hold_cap=50))).status_code == 200
        tasks = [
            asyncio.create_task(
                client.post(
                    "/decide",
                    json=make_transfer("S-30C", s, amount=1000, ts=f"2026-12-10T22:10:{s:02d}+06:00"),
                )
            )
            for s in range(31, 1, -1)
        ]
        resps = await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0
    decisions = [r.json()["decision"] for r in resps]
    assert decisions.count("APPROVE") == 10
    assert decisions.count("DECLINE") == 20
    assert app.state.session_manager.get_session("S-30C").balances["A-1"] == 0


@pytest.mark.asyncio
async def test_multiple_simultaneous_sessions_isolated() -> None:
    app = create_app()
    rules_a = [
        {
            "id": "R-A",
            "priority": 10,
            "enabled": True,
            "text": "If the amount is 500 or more, decline it as card testing and freeze the account, and don't check any further rules.",
        }
    ]
    rules_b = [
        {
            "id": "R-B",
            "priority": 10,
            "enabled": True,
            "text": "If the amount is 500 or more, approve it with no fraud reason, and keep checking the rest.",
        }
    ]
    async with make_client(app) as client:
        await asyncio.gather(
            client.post("/decide", json=make_start("S-A", rules_a, gap_ms=150)),
            client.post("/decide", json=make_start("S-B", rules_b, gap_ms=150)),
        )
        # S-A blocks on gap seq 2 while S-B runs seq 2,3 immediately
        t_a3 = asyncio.create_task(client.post("/decide", json=make_transfer("S-A", 3, amount=1000)))
        r_b2 = await client.post("/decide", json=make_transfer("S-B", 2, amount=1000))
        r_a2 = await client.post("/decide", json=make_transfer("S-A", 2, amount=1000))
        r_a3 = await t_a3

    assert r_b2.json()["decision"] == "APPROVE"
    assert r_a2.json()["decision"] == "DECLINE"
    assert r_a2.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert r_a3.json()["reason_codes"] == ["ACCOUNT_FROZEN"]


@pytest.mark.asyncio
async def test_duplicate_across_rules_update_and_payload_mismatch() -> None:
    app = create_app()
    r1 = [
        {
            "id": "R-1",
            "priority": 10,
            "enabled": True,
            "text": "If the amount is 1000 or more, approve it with no fraud reason, and don't check any further rules.",
        }
    ]
    r2 = [
        {
            "id": "R-2",
            "priority": 10,
            "enabled": True,
            "text": "If the amount is 1000 or more, decline it as an account takeover, and don't check any further rules.",
        }
    ]
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-DUP-RU", r1))).status_code == 200
        ev2 = make_transfer("S-DUP-RU", 2, amount=1500)
        first = await client.post("/decide", json=ev2)
        assert first.json()["decision"] == "APPROVE"

        ru = {
            "session_id": "S-DUP-RU",
            "seq": 3,
            "type": "RULES_UPDATE",
            "ts": "2026-12-10T22:15:00+06:00",
            "received_at": "2026-12-10T22:15:00+06:00",
            "rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": r2},
        }
        assert (await client.post("/decide", json=ru)).status_code == 200

        # Duplicate of seq 2 MUST still return APPROVE even after RULES_UPDATE
        dup = await client.post("/decide", json=copy.deepcopy(ev2))
        assert dup.status_code == 200
        assert dup.json() == first.json()

        # Different payload on seq 2 -> 409 PAYLOAD_MISMATCH
        bad = copy.deepcopy(ev2)
        bad["amount"] = 1501
        assert (await client.post("/decide", json=bad)).status_code == 409


@pytest.mark.asyncio
async def test_holds_freezes_and_confirmed_fraud_verdicts_e2e() -> None:
    app = create_app()
    rules = [
        {
            "id": "R-CF",
            "priority": 5,
            "enabled": True,
            "text": "If the payee is a confirmed fraudster, decline it as an account takeover and freeze the account, and don't check any further rules.",
        },
        {
            "id": "R-NEW",
            "priority": 10,
            "enabled": True,
            "text": "If the payee is new, hold it for the analysts as mule activity, and keep checking the rest.",
        },
    ]
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-CF", rules, balance=50000))).status_code == 200

        # seq 2: new payee -> HOLD
        r2 = await client.post("/decide", json=make_transfer("S-CF", 2, amount=10000, cp_id="X-FRAUD"))
        assert r2.json()["decision"] == "HOLD"
        assert r2.json()["balance_after"] == 40000

        # seq 3: ANALYST_VERDICT FRAUD -> releases 10000 AND marks X-FRAUD
        v3 = {
            "session_id": "S-CF",
            "seq": 3,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:15:00+06:00",
            "received_at": "2026-12-10T22:15:00+06:00",
            "ref_seq": 2,
            "verdict": "FRAUD",
        }
        assert (await client.post("/decide", json=v3)).status_code == 200

        # seq 4: another transfer to X-FRAUD -> R-CF matches -> DECLINE + FREEZE, balance restored to 50000
        r4 = await client.post("/decide", json=make_transfer("S-CF", 4, amount=5000, cp_id="X-FRAUD"))
        b4 = r4.json()
        assert b4["decision"] == "DECLINE"
        assert b4["matched_rules"] == ["R-CF"]
        assert b4["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert b4["balance_after"] == 50000
        assert b4["facts"]["counterparty.confirmed_fraud"] is True

        # seq 5: next transfer from A-1 -> ACCOUNT_FROZEN
        r5 = await client.post("/decide", json=make_transfer("S-CF", 5, amount=100, cp_id="X-GOOD"))
        assert r5.json()["reason_codes"] == ["ACCOUNT_FROZEN"]

        # seq 6: salary credit into frozen A-1 still works
        sal = {
            "session_id": "S-CF",
            "seq": 6,
            "type": "SALARY_CREDIT",
            "ts": "2026-12-10T22:25:00+06:00",
            "received_at": "2026-12-10T22:25:00+06:00",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 5000,
            "source": "Corp",
        }
        r6 = await client.post("/decide", json=sal)
        assert r6.json()["decision"] == "APPROVE"
        assert r6.json()["balance_after"] == 55000


@pytest.mark.asyncio
async def test_large_amounts_and_time_window_boundaries_e2e() -> None:
    app = create_app()
    big_thresh = 10**12
    rules = [
        {
            "id": "R-WIN",
            "priority": 10,
            "enabled": True,
            "text": f"If both the amount is {big_thresh} Taka or more and the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, hold it as mule activity, and keep checking the rest.",
        }
    ]
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-WIN", rules, balance=big_thresh * 5))).status_code == 200

        # seq 2 at 22:00:00
        assert (await client.post("/decide", json=make_transfer("S-WIN", 2, amount=100, ts="2026-12-10T22:00:00+06:00"))).status_code == 200
        # seq 3 at 22:10:00 (exact t - 10m boundary -> seq 2 included!)
        r3 = await client.post("/decide", json=make_transfer("S-WIN", 3, amount=big_thresh, ts="2026-12-10T22:10:00+06:00"))
        assert r3.json()["decision"] == "HOLD"
        assert r3.json()["facts"]["f.out_count_10m"] == 1

        # seq 4 at 22:20:01 (seq 3 is 10m 1s ago -> excluded!)
        r4 = await client.post("/decide", json=make_transfer("S-WIN", 4, amount=big_thresh, ts="2026-12-10T22:20:01+06:00"))
        assert r4.json()["decision"] == "APPROVE"
        assert r4.json()["facts"]["f.out_count_10m"] == 0


@pytest.mark.asyncio
async def test_missing_null_wrong_type_and_multi_match_stop_false_true() -> None:
    app = create_app()
    rules = [
        {
            "id": "R-MISS-NEQ",
            "priority": 5,
            "enabled": True,
            "text": "If the memo is not equal to \"ok\", decline it as card testing, and keep checking the rest.",
        },
        {
            "id": "R-TYPE-MISMATCH",
            "priority": 6,
            "enabled": True,
            "text": "If whether the payee is new equals the number 1, decline it as card testing, and keep checking the rest.",
        },
        {
            "id": "R-HOLD-CONT",
            "priority": 10,
            "enabled": True,
            "text": "If it is not the case that the memo is not equal to \"ok\", hold it as a social engineering scam, and keep checking the rest.",
        },
        {
            "id": "R-DEC-STOP",
            "priority": 20,
            "enabled": True,
            "text": "If the payee is new, decline it as an account takeover and freeze the account, and don't check any further rules.",
        },
        {
            "id": "R-SKIPPED",
            "priority": 30,
            "enabled": True,
            "text": "If the customer's SIM was swapped 60 minutes ago or less, approve it with no fraud reason, and keep checking the rest.",
        },
    ]
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-MULTI", rules))).status_code == 200
        # memo=None:
        # - R-MISS-NEQ (memo neq "ok") -> FALSE (missing/null makes neq false!)
        # - R-TYPE-MISMATCH (bool == 1) -> FALSE
        # - R-HOLD-CONT (not(memo neq "ok")) -> TRUE! (HOLD, SOCIAL_ENGINEERING_SCAM, stop=False)
        # - R-DEC-STOP (is_new == true) -> TRUE! (DECLINE, ACCOUNT_TAKEOVER, freeze=True, stop=True)
        # - R-SKIPPED -> skipped by stop=True, but f.mins_since_sim_swap still in facts!
        r2 = await client.post("/decide", json=make_transfer("S-MULTI", 2, memo=None))
        b2 = r2.json()
        assert b2["decision"] == "DECLINE"
        assert b2["matched_rules"] == ["R-HOLD-CONT", "R-DEC-STOP"]
        assert b2["reason_codes"] == ["SOCIAL_ENGINEERING_SCAM", "ACCOUNT_TAKEOVER"]
        assert b2["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert b2["facts"] == {
            "counterparty.is_new": True,
            "f.mins_since_sim_swap": None,
        }


@pytest.mark.asyncio
async def test_nested_english_conditions_and_bangla_contains_any() -> None:
    app = create_app()
    rules = [
        {
            "id": "R-NEST",
            "priority": 10,
            "enabled": True,
            "text": (
                "Hold it for the analysts as a social engineering scam when all of these: "
                "both elderly customers and aged 60 or more, "
                "and either it is not the case that sent by RTGS or the memo contains any of these, ignoring case: \"বোনাস\", \"INVEST\". "
                "Keep checking the rest."
            ),
        }
    ]
    async with make_client(app) as client:
        assert (await client.post("/decide", json=make_start("S-NEST", rules))).status_code == 200
        r2 = await client.post(
            "/decide",
            json=make_transfer("S-NEST", 2, rail="RTGS", memo="Urgent বোনাস payment"),
        )
        assert r2.json()["decision"] == "HOLD"
        assert r2.json()["matched_rules"] == ["R-NEST"]
