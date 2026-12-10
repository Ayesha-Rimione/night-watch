from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def make_session_start(session_id: str = "S-100", accounts: list | None = None) -> dict:
    if accounts is None:
        accounts = [
            {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 10000},
        ]
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:01+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": accounts,
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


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


def make_transfer(
    session_id: str = "S-100",
    seq: int = 2,
    account_id: str = "A-1",
    rail: str = "NPSB",
    cp_account_id: str = "X-999",
    amount: int = 1000,
) -> dict:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": "2026-12-10T22:05:00+06:00",
        "received_at": "2026-12-10T22:05:01+06:00",
        "customer": make_customer(),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": cp_account_id,
            "bank": "Test Bank",
            "name": "Receiver",
            "first_seen": None,
        },
        "memo": "rent",
    }


@pytest.fixture()
def app():
    return create_app()


@pytest.fixture()
def client(app):
    return TestClient(app)


def test_health(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "raw_body",
    [
        b"not json at all",
        b"[1, 2, 3]",
        b'"just a string"',
        b"123",
        b"null",
        b'{"session_id": "S-1", "amount": NaN}',
    ],
)
def test_malformed_json(client: TestClient, raw_body: bytes) -> None:
    resp = client.post("/decide", content=raw_body, headers={"Content-Type": "application/json"})
    assert resp.status_code == 400
    assert resp.json() == {"error": "MALFORMED_JSON"}


def test_missing_field_cases(client: TestClient) -> None:
    client.post("/decide", json=make_session_start())

    # Missing envelope field
    ev = make_transfer()
    del ev["ts"]
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}

    # Null envelope field
    ev = make_transfer()
    ev["session_id"] = None
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}

    # Missing per-type field
    ev = make_transfer()
    del ev["amount"]
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}

    # Null required per-type field
    ev = make_transfer()
    ev["geo"] = None
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}

    # Missing nested customer field
    ev = make_transfer()
    del ev["customer"]["home_geo"]
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}

    # Missing rule field inside SESSION_START
    bad_start = make_session_start("S-BAD")
    bad_start["config"]["rules"]["rules"] = [
        {"id": "R-1", "priority": 10, "enabled": True}
    ]
    resp = client.post("/decide", json=bad_start)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}


def test_invalid_field_cases(client: TestClient) -> None:
    client.post("/decide", json=make_session_start())

    invalid_mutations = [
        lambda e: e.__setitem__("amount", True),
        lambda e: e.__setitem__("amount", False),
        lambda e: e.__setitem__("amount", 5.0),
        lambda e: e.__setitem__("amount", 0),
        lambda e: e.__setitem__("amount", -500),
        lambda e: e.__setitem__("rail", "SWIFT"),
        lambda e: e.__setitem__("ts", "not-a-timestamp"),
        lambda e: e.__setitem__("ts", "2026-02-30T22:05:00+06:00"),
        lambda e: e.__setitem__("ts", "2026-12-10T22:05:00Z"),
        lambda e: e.__setitem__("ts", "2026-12-10T22:05:00+00:00"),
        lambda e: e.__setitem__("received_at", "2026-12-10T22:05:00+05:30"),
        lambda e: e.__setitem__("seq", 0),
        lambda e: e.__setitem__("seq", True),
        lambda e: e.__setitem__("memo", 123),
        lambda e: e["counterparty"].__setitem__("first_seen", "2026-02-29"),
        lambda e: e["customer"].__setitem__("avg_monthly_out", -1),
        lambda e: e["customer"].__setitem__("account_age_days", True),
        lambda e: e["customer"].__setitem__("segment", "VIP"),
    ]

    for mutate in invalid_mutations:
        ev = copy.deepcopy(make_transfer())
        mutate(ev)
        resp = client.post("/decide", json=ev)
        assert resp.status_code == 400
        assert resp.json() == {"error": "INVALID_FIELD"}

    # Non-boolean success on LOGIN
    login_ev = {
        "session_id": "S-100",
        "seq": 2,
        "type": "LOGIN",
        "ts": "2026-12-10T22:05:00+06:00",
        "received_at": "2026-12-10T22:05:01+06:00",
        "customer": make_customer(),
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": 1,
    }
    resp = client.post("/decide", json=login_ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "INVALID_FIELD"}

    # ANALYST_VERDICT invalid ref_seq and verdict
    for bad_verdict in (
        {"ref_seq": 0, "verdict": "FRAUD"},
        {"ref_seq": True, "verdict": "FRAUD"},
        {"ref_seq": 1, "verdict": "UNKNOWN"},
    ):
        av = {
            "session_id": "S-100",
            "seq": 2,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:05:00+06:00",
            "received_at": "2026-12-10T22:05:01+06:00",
            **bad_verdict,
        }
        resp = client.post("/decide", json=av)
        assert resp.status_code == 400
        assert resp.json() == {"error": "INVALID_FIELD"}


def test_huge_int_amount_allowed(client: TestClient) -> None:
    client.post(
        "/decide",
        json=make_session_start(
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10**18 + 500}]
        ),
    )
    ev = make_transfer(amount=10**18)
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 200
    body = resp.json()
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 500


def test_unknown_type(client: TestClient) -> None:
    ev = make_transfer()
    ev["type"] = "WIRE_TRANSFER"
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 400
    assert resp.json() == {"error": "UNKNOWN_TYPE"}


def test_unknown_session(client: TestClient) -> None:
    resp = client.post("/decide", json=make_transfer(session_id="S-MISSING"))
    assert resp.status_code == 400
    assert resp.json() == {"error": "UNKNOWN_SESSION"}


def test_unknown_account_and_internal_counterparty(client: TestClient) -> None:
    client.post("/decide", json=make_session_start())

    # Unknown sender account
    resp = client.post("/decide", json=make_transfer(account_id="A-999"))
    assert resp.status_code == 400
    assert resp.json() == {"error": "UNKNOWN_ACCOUNT"}

    # INTERNAL transfer to unknown counterparty account
    resp = client.post(
        "/decide",
        json=make_transfer(account_id="A-1", rail="INTERNAL", cp_account_id="X-999"),
    )
    assert resp.status_code == 400
    assert resp.json() == {"error": "UNKNOWN_ACCOUNT"}

    # INTERNAL transfer to known A-2 account succeeds
    resp = client.post(
        "/decide",
        json=make_transfer(seq=2, account_id="A-1", rail="INTERNAL", cp_account_id="A-2"),
    )
    assert resp.status_code == 200

    # NPSB transfer to external X-999 succeeds
    resp = client.post(
        "/decide",
        json=make_transfer(seq=3, account_id="A-1", rail="NPSB", cp_account_id="X-999"),
    )
    assert resp.status_code == 200


def test_memo_variants_valid(client: TestClient) -> None:
    client.post("/decide", json=make_session_start())

    ev_absent = make_transfer(seq=2)
    del ev_absent["memo"]
    assert client.post("/decide", json=ev_absent).status_code == 200

    ev_null = make_transfer(seq=3)
    ev_null["memo"] = None
    assert client.post("/decide", json=ev_null).status_code == 200

    ev_empty = make_transfer(seq=4)
    ev_empty["memo"] = ""
    assert client.post("/decide", json=ev_empty).status_code == 200


def test_first_seen_null_valid_and_absent_missing_field(client: TestClient) -> None:
    client.post("/decide", json=make_session_start())

    ev_null = make_transfer(seq=2)
    ev_null["counterparty"]["first_seen"] = None
    assert client.post("/decide", json=ev_null).status_code == 200

    ev_date = make_transfer(seq=3)
    ev_date["counterparty"]["first_seen"] = "2026-01-15"
    assert client.post("/decide", json=ev_date).status_code == 200

    ev_absent = make_transfer(seq=4)
    del ev_absent["counterparty"]["first_seen"]
    resp = client.post("/decide", json=ev_absent)
    assert resp.status_code == 400
    assert resp.json() == {"error": "MISSING_FIELD"}


def test_extra_unknown_fields_ignored(client: TestClient) -> None:
    start = make_session_start()
    start["debug_tag"] = "ignore-me"
    assert client.post("/decide", json=start).status_code == 200

    ev = make_transfer()
    ev["extra_top"] = {"nested": [1, 2, 3]}
    ev["customer"]["extra_cust"] = 42
    resp = client.post("/decide", json=ev)
    assert resp.status_code == 200
    body = resp.json()
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body["balance_after"] == 49000
    assert body["facts"] == {}


def test_rejected_event_leaves_no_state(app, client: TestClient) -> None:
    # Bad SESSION_START does not create a session
    bad_start = make_session_start("S-NONE")
    del bad_start["config"]["night_end"]
    resp = client.post("/decide", json=bad_start)
    assert resp.status_code == 400
    assert app.state.session_manager.get_session("S-NONE") is None

    # Valid SESSION_START creates session, rejected transfer does not mutate it
    assert client.post("/decide", json=make_session_start("S-CLEAN")).status_code == 200
    session = app.state.session_manager.get_session("S-CLEAN")
    assert session is not None
    assert session.next_seq == 2
    assert session.accounts["A-1"].balance == 50000

    bad_ev = make_transfer(session_id="S-CLEAN", seq=2, amount=-10)
    assert client.post("/decide", json=bad_ev).status_code == 400
    assert session.next_seq == 2
    assert len(session.event_history) == 1
    assert len(session.responses) == 1
    assert session.accounts["A-1"].balance == 50000


def test_two_sessions_isolated(app, client: TestClient) -> None:
    s1 = make_session_start(
        "S-1",
        accounts=[{"account_id": "A-101", "customer_id": "C-101", "balance": 1000}],
    )
    s2 = make_session_start(
        "S-2",
        accounts=[{"account_id": "A-202", "customer_id": "C-202", "balance": 9000}],
    )
    assert client.post("/decide", json=s1).status_code == 200
    assert client.post("/decide", json=s2).status_code == 200

    # Account from S-1 does not exist in S-2
    resp = client.post("/decide", json=make_transfer(session_id="S-2", account_id="A-101"))
    assert resp.status_code == 400
    assert resp.json() == {"error": "UNKNOWN_ACCOUNT"}

    # Account in S-2 works
    resp = client.post("/decide", json=make_transfer(session_id="S-2", account_id="A-202"))
    assert resp.status_code == 200

    sess1 = app.state.session_manager.get_session("S-1")
    sess2 = app.state.session_manager.get_session("S-2")
    assert sess1 is not sess2
    assert set(sess1.accounts.keys()) == {"A-101"}
    assert set(sess2.accounts.keys()) == {"A-202"}


def test_internal_crash_returns_json_error(app, monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr("app.api.routes.parse_and_validate_event", boom)
    crash_client = TestClient(app, raise_server_exceptions=False)
    resp = crash_client.post("/decide", json={})
    assert resp.status_code == 500
    assert resp.json() == {"error": "INTERNAL_ERROR"}


def test_all_event_types_valid(client: TestClient) -> None:
    assert client.post("/decide", json=make_session_start()).status_code == 200
    base = {
        "session_id": "S-100",
        "seq": 2,
        "ts": "2026-12-10T22:05:00+06:00",
        "received_at": "2026-12-10T22:05:01+06:00",
    }
    events = [
        {**base, "type": "ANALYST_VERDICT", "ref_seq": 1, "verdict": "LEGIT"},
        {
            **base,
            "type": "BENEFICIARY_ADD",
            "customer": make_customer(),
            "beneficiary": {"account_id": "X-1", "bank": "Bank", "name": "Ben"},
        },
        {
            **base,
            "type": "BILL_PAY",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 500,
            "biller_category": "ELECTRICITY",
        },
        {
            **base,
            "type": "CARD_TXN",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 300,
            "card_id": "CARD-1",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
            "entry_mode": "POS",
        },
        {
            **base,
            "type": "DEVICE_CHANGE",
            "customer": make_customer(),
            "old_device_id": "D-1",
            "new_device_id": "D-2",
        },
        {
            **base,
            "type": "MFS_CASHOUT",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 1000,
            "agent_id": "AG-1",
            "geo": "Dhaka",
        },
        {
            **base,
            "type": "PASSWORD_RESET",
            "customer": make_customer(),
            "device_id": "D-1",
            "method": "SMS_OTP",
        },
        {
            **base,
            "type": "REMITTANCE_IN",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 5000,
            "source_country": "MY",
        },
        {
            **base,
            "type": "RULES_UPDATE",
            "rules": {
                "version": "R-2",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
        {
            **base,
            "type": "SALARY_CREDIT",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 25000,
            "source": "Employer Ltd",
        },
        {**base, "type": "SIM_SWAP", "customer": make_customer()},
        {**base, "type": "SESSION_END"},
    ]
    money_types = {"BILL_PAY", "CARD_TXN", "MFS_CASHOUT", "REMITTANCE_IN", "SALARY_CREDIT"}
    for idx, ev in enumerate(events, start=2):
        ev["seq"] = idx
        resp = client.post("/decide", json=ev)
        assert resp.status_code == 200, ev["type"]
        if ev["type"] in money_types:
            assert resp.json()["decision"] == "APPROVE"
            assert "balance_after" in resp.json()
        else:
            assert resp.json() == {
                "decision": "ACK",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
            }

