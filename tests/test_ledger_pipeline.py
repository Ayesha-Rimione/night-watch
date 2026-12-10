from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.banking.ledger import RuleResult, is_confirmed_fraud
from app.core import event_processor
from app.main import create_app


def make_customer(cid: str = "C-1") -> dict:
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 365,
        "last_active_days": 2,
        "avg_monthly_out": 20000,
        "home_geo": "Dhaka",
    }


def make_start(
    session_id: str = "S-LED",
    accounts: list | None = None,
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 200,
) -> dict:
    if accounts is None:
        accounts = [
            {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 5000},
        ]
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts,
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


def make_transfer(
    session_id: str = "S-LED",
    seq: int = 2,
    account_id: str = "A-1",
    amount: int = 1000,
    rail: str = "NPSB",
    cp_account_id: str = "X-1",
    ts: str = "2026-12-10T22:10:00+06:00",
    cid: str = "C-1",
) -> dict:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(cid),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": cp_account_id,
            "bank": "Test Bank",
            "name": "Payee",
            "first_seen": None,
        },
    }


def make_credit(
    session_id: str = "S-LED",
    seq: int = 2,
    etype: str = "SALARY_CREDIT",
    account_id: str = "A-1",
    amount: int = 5000,
    ts: str = "2026-12-10T22:15:00+06:00",
) -> dict:
    base = {
        "session_id": session_id,
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
        "customer": make_customer(),
        "account_id": account_id,
        "amount": amount,
    }
    if etype == "SALARY_CREDIT":
        base["source"] = "Acme Corp"
    else:
        base["source_country"] = "AE"
    return base


def make_verdict(
    session_id: str = "S-LED",
    seq: int = 3,
    ref_seq: int = 2,
    verdict: str = "FRAUD",
    ts: str = "2026-12-10T22:20:00+06:00",
) -> dict:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "ANALYST_VERDICT",
        "ts": ts,
        "received_at": ts,
        "ref_seq": ref_seq,
        "verdict": verdict,
    }


def test_credit_increases_balance() -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200

    r2 = client.post("/decide", json=make_credit(seq=2, etype="SALARY_CREDIT", amount=2500))
    b2 = r2.json()
    assert b2["decision"] == "APPROVE"
    assert b2["reason_codes"] == ["NONE"]
    assert b2["matched_rules"] == []
    assert b2["actions"] == []
    assert b2["balance_after"] == 12500
    assert "facts" not in b2
    assert isinstance(b2["explanation"], str) and b2["explanation"]

    r3 = client.post("/decide", json=make_credit(seq=3, etype="REMITTANCE_IN", amount=1500))
    assert r3.json()["balance_after"] == 14000


def test_frozen_decline_then_credit_still_ok(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-FRZ"], ["R-FRZ"], {"x": 1}),
    )
    r2 = client.post("/decide", json=make_transfer(seq=2, amount=500))
    assert r2.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]

    r3 = client.post("/decide", json=make_transfer(seq=3, amount=100))
    b3 = r3.json()
    assert b3["decision"] == "DECLINE"
    assert b3["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert b3["matched_rules"] == []
    assert b3["actions"] == []
    assert b3["balance_after"] == 10000
    assert "facts" not in b3

    r4 = client.post("/decide", json=make_credit(seq=4, etype="REMITTANCE_IN", amount=3000))
    assert r4.json()["decision"] == "APPROVE"
    assert r4.json()["balance_after"] == 13000


def test_insufficient_funds_boundary() -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200

    r2 = client.post("/decide", json=make_transfer(seq=2, amount=10001))
    b2 = r2.json()
    assert b2["decision"] == "DECLINE"
    assert b2["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert b2["matched_rules"] == []
    assert b2["actions"] == []
    assert b2["balance_after"] == 10000
    assert "facts" not in b2

    r3 = client.post("/decide", json=make_transfer(seq=3, amount=10000))
    assert r3.json()["decision"] == "APPROVE"
    assert r3.json()["balance_after"] == 0


def test_decline_without_freeze_does_not_freeze(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("DECLINE", ["CARD_TESTING"], ["R-NOFRZ"], [], {}),
    )
    r2 = client.post("/decide", json=make_transfer(seq=2, amount=500))
    assert r2.json()["decision"] == "DECLINE"
    assert r2.json()["actions"] == []

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("APPROVE", ["NONE"], [], [], {}),
    )
    r3 = client.post("/decide", json=make_transfer(seq=3, amount=500))
    assert r3.json()["decision"] == "APPROVE"
    assert r3.json()["balance_after"] == 9500


def test_hold_reserves_balance_and_exceeded_debits(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start(hold_capacity_per_hour=2)).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("HOLD", ["ACCOUNT_TAKEOVER"], ["R-H1"], [], {"k": 7}),
    )

    r2 = client.post("/decide", json=make_transfer(seq=2, amount=1000, ts="2026-12-10T22:10:00+06:00"))
    assert r2.json()["decision"] == "HOLD"
    assert r2.json()["balance_after"] == 9000

    r3 = client.post("/decide", json=make_transfer(seq=3, amount=1000, ts="2026-12-10T22:20:00+06:00"))
    assert r3.json()["decision"] == "HOLD"
    assert r3.json()["balance_after"] == 8000

    # 3rd hold same hour -> APPROVE + HOLD_CAPACITY_EXCEEDED, matched unchanged, debited
    r4 = client.post("/decide", json=make_transfer(seq=4, amount=1000, ts="2026-12-10T22:30:00+06:00"))
    b4 = r4.json()
    assert b4["decision"] == "APPROVE"
    assert b4["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert b4["matched_rules"] == ["R-H1"]
    assert b4["balance_after"] == 7000
    assert b4["facts"] == {"k": 7}


def test_hold_capacity_resets_next_dhaka_hour_and_verdict_never_restores(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start(hold_capacity_per_hour=2)).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("HOLD", ["ACCOUNT_TAKEOVER"], ["R-H1"], [], {}),
    )
    assert client.post("/decide", json=make_transfer(seq=2, amount=1000, ts="2026-12-10T22:10:00+06:00")).json()["decision"] == "HOLD"
    assert client.post("/decide", json=make_transfer(seq=3, amount=1000, ts="2026-12-10T22:20:00+06:00")).json()["decision"] == "HOLD"

    # Verdict FRAUD resolves hold, capacity must NOT return
    assert client.post("/decide", json=make_verdict(seq=4, ref_seq=2, verdict="FRAUD")).status_code == 200
    r5 = client.post("/decide", json=make_transfer(seq=5, amount=1000, ts="2026-12-10T22:30:00+06:00"))
    assert r5.json()["decision"] == "APPROVE"
    assert r5.json()["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]

    # Next Dhaka hour (23) has fresh capacity
    r6 = client.post("/decide", json=make_transfer(seq=6, amount=1000, ts="2026-12-10T23:05:00+06:00"))
    assert r6.json()["decision"] == "HOLD"


def test_hold_capacity_zero_and_exceeded_does_not_consume(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start("S-ZERO", hold_capacity_per_hour=0)).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("HOLD", ["ACCOUNT_TAKEOVER"], ["R-H1"], [], {}),
    )
    r2 = client.post("/decide", json=make_transfer(session_id="S-ZERO", seq=2, amount=1000))
    assert r2.json()["decision"] == "APPROVE"
    assert r2.json()["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert app.state.session_manager.get_session("S-ZERO").hold_counts == {}


def test_verdict_fraud_releases_legit_captures_repeat_noop(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200
    sess = app.state.session_manager.get_session("S-LED")

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], {}),
    )
    assert client.post("/decide", json=make_transfer(seq=2, amount=2000)).json()["balance_after"] == 8000
    assert client.post("/decide", json=make_transfer(seq=3, amount=1500)).json()["balance_after"] == 6500

    # FRAUD on seq 2 releases 2000
    assert client.post("/decide", json=make_verdict(seq=4, ref_seq=2, verdict="FRAUD")).status_code == 200
    assert sess.balances["A-1"] == 8500
    # Repeat LEGIT on seq 2 -> no change
    assert client.post("/decide", json=make_verdict(seq=5, ref_seq=2, verdict="LEGIT")).status_code == 200
    assert sess.balances["A-1"] == 8500

    # LEGIT on seq 3 captures (balance stays 8500)
    assert client.post("/decide", json=make_verdict(seq=6, ref_seq=3, verdict="LEGIT")).status_code == 200
    assert sess.balances["A-1"] == 8500
    # Repeat FRAUD on seq 3 -> no change
    assert client.post("/decide", json=make_verdict(seq=7, ref_seq=3, verdict="FRAUD")).status_code == 200
    assert sess.balances["A-1"] == 8500


@pytest.mark.asyncio
async def test_verdict_no_effect_cases(monkeypatch) -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.post("/decide", json=make_start(gap_timeout_ms=100))).status_code == 200

        # seq 2: APPROVE
        monkeypatch.setattr(
            event_processor,
            "evaluate_rules",
            lambda _s, _e: RuleResult("APPROVE", ["NONE"], [], [], {}),
        )
        assert (await client.post("/decide", json=make_transfer(seq=2, amount=1000))).status_code == 200

        # seq 3: DECLINE
        monkeypatch.setattr(
            event_processor,
            "evaluate_rules",
            lambda _s, _e: RuleResult("DECLINE", ["MULE_ACTIVITY"], ["R-D"], [], {}),
        )
        assert (await client.post("/decide", json=make_transfer(seq=3, amount=1000))).status_code == 200

        # seq 4 dropped -> seq 5 arrives and skips 4
        r5 = await client.post("/decide", json=make_transfer(seq=5, amount=1000))
        assert r5.status_code == 200

        sess = app.state.session_manager.get_session("S-LED")
        bal_before = sess.balances["A-1"]

        # Verdicts on: non-money (1), APPROVE (2), DECLINE (3), never-processed (4), self (10), future (99)
        for idx, ref in enumerate([1, 2, 3, 4, 10, 99], start=6):
            ver = "LEGIT" if ref in (2, 3) else "FRAUD"
            r = await client.post("/decide", json=make_verdict(seq=idx, ref_seq=ref, verdict=ver))
            assert r.status_code == 200
            assert r.json()["decision"] == "ACK"
        assert sess.balances["A-1"] == bal_before


def test_internal_transfers_approved_held_legit_fraud_declined(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200
    sess = app.state.session_manager.get_session("S-LED")

    # Approved INTERNAL credits receiver at once
    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("APPROVE", ["NONE"], [], [], {}),
    )
    assert client.post("/decide", json=make_transfer(seq=2, amount=1000, rail="INTERNAL", cp_account_id="A-2")).status_code == 200
    assert sess.balances["A-1"] == 9000
    assert sess.balances["A-2"] == 6000

    # Held INTERNAL credits receiver only after LEGIT
    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("HOLD", ["MULE_ACTIVITY"], ["R-M1"], [], {}),
    )
    assert client.post("/decide", json=make_transfer(seq=3, amount=2000, rail="INTERNAL", cp_account_id="A-2")).status_code == 200
    assert sess.balances["A-2"] == 6000
    assert client.post("/decide", json=make_verdict(seq=4, ref_seq=3, verdict="LEGIT")).status_code == 200
    assert sess.balances["A-2"] == 8000

    # Held INTERNAL + FRAUD does NOT credit receiver, releases sender
    assert client.post("/decide", json=make_transfer(seq=5, amount=1500, rail="INTERNAL", cp_account_id="A-2")).status_code == 200
    assert client.post("/decide", json=make_verdict(seq=6, ref_seq=5, verdict="FRAUD")).status_code == 200
    assert sess.balances["A-1"] == 7000
    assert sess.balances["A-2"] == 8000

    # Declined INTERNAL never credits receiver
    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("DECLINE", ["MULE_ACTIVITY"], ["R-D"], [], {}),
    )
    assert client.post("/decide", json=make_transfer(seq=7, amount=500, rail="INTERNAL", cp_account_id="A-2")).status_code == 200
    assert sess.balances["A-1"] == 7000
    assert sess.balances["A-2"] == 8000


def test_fraud_verdict_marks_payee_even_if_transfer_declined(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start()).status_code == 200
    sess = app.state.session_manager.get_session("S-LED")

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("DECLINE", ["MULE_ACTIVITY"], ["R-D1"], [], {}),
    )
    r2 = client.post("/decide", json=make_transfer(seq=2, amount=500, cp_account_id="X-BAD"))
    assert r2.json()["decision"] == "DECLINE"
    assert is_confirmed_fraud(sess, "X-BAD") is False

    assert client.post("/decide", json=make_verdict(seq=3, ref_seq=2, verdict="FRAUD")).status_code == 200
    assert is_confirmed_fraud(sess, "X-BAD") is True


@pytest.mark.asyncio
async def test_30_concurrent_withdrawals_exact_10_approved() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        start = make_start(
            "S-RUSH",
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
        )
        assert (await client.post("/decide", json=start)).status_code == 200

        tasks = [
            asyncio.create_task(
                client.post(
                    "/decide",
                    json=make_transfer(session_id="S-RUSH", seq=s, amount=1000),
                )
            )
            for s in range(31, 1, -1)
        ]
        results = await asyncio.gather(*tasks)

    decisions = [r.json()["decision"] for r in results]
    assert decisions.count("APPROVE") == 10
    assert decisions.count("DECLINE") == 20
    assert app.state.session_manager.get_session("S-RUSH").balances["A-1"] == 0


def test_two_sessions_same_account_ids_independent(monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/decide", json=make_start("S-1")).status_code == 200
    assert client.post("/decide", json=make_start("S-2")).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-F"], ["R-F"], {}),
    )
    r1 = client.post("/decide", json=make_transfer(session_id="S-1", seq=2, amount=1000, cp_account_id="X-F"))
    assert r1.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert client.post("/decide", json=make_verdict(session_id="S-1", seq=3, ref_seq=2, verdict="FRAUD")).status_code == 200

    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("APPROVE", ["NONE"], [], [], {}),
    )
    r2 = client.post("/decide", json=make_transfer(session_id="S-2", seq=2, amount=2000, cp_account_id="X-F"))
    assert r2.json()["decision"] == "APPROVE"
    assert r2.json()["balance_after"] == 8000

    s1 = app.state.session_manager.get_session("S-1")
    s2 = app.state.session_manager.get_session("S-2")
    assert is_confirmed_fraud(s1, "X-F") is True
    assert is_confirmed_fraud(s2, "X-F") is False


def test_amounts_beyond_32_bits() -> None:
    app = create_app()
    client = TestClient(app)
    big = 2**40
    start = make_start(
        "S-BIG",
        accounts=[
            {"account_id": "A-1", "customer_id": "C-1", "balance": big * 2},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 0},
        ],
    )
    assert client.post("/decide", json=start).status_code == 200

    r2 = client.post(
        "/decide",
        json=make_transfer(session_id="S-BIG", seq=2, amount=big + 123, rail="INTERNAL", cp_account_id="A-2"),
    )
    assert r2.json()["decision"] == "APPROVE"
    assert r2.json()["balance_after"] == big - 123
    assert app.state.session_manager.get_session("S-BIG").balances["A-2"] == big + 123
