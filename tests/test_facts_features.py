from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.banking.ledger import RuleResult
from app.core import event_processor
from app.core.session_manager import SessionManager
from app.core.validation import parse_and_validate_event
from app.engine.fact_calculator import FEATURE_SPECS, compute_fact, compute_facts
from app.models.requests import ValidatedEvent

BASE_TS = datetime.fromisoformat("2026-12-10T23:00:00+06:00")


def ts_str(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def make_customer(cid: str = "C-1", home_geo: str = "Dhaka", avg: int = 30000) -> dict:
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 400,
        "last_active_days": 1,
        "avg_monthly_out": avg,
        "home_geo": home_geo,
    }


def start_session(session_id: str = "S-F") -> tuple[SessionManager, object]:
    sm = SessionManager()
    start_ev = ValidatedEvent(
        session_id=session_id,
        seq=1,
        type="SESSION_START",
        ts=ts_str(BASE_TS - timedelta(hours=3)),
        received_at=ts_str(BASE_TS - timedelta(hours=3)),
        raw_payload={
            "session_id": session_id,
            "seq": 1,
            "type": "SESSION_START",
            "ts": ts_str(BASE_TS - timedelta(hours=3)),
            "received_at": ts_str(BASE_TS - timedelta(hours=3)),
            "config": {
                "night_start": ts_str(BASE_TS - timedelta(hours=3)),
                "night_end": ts_str(BASE_TS + timedelta(hours=3)),
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 200,
                "accounts": [
                    {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                    {"account_id": "A-2", "customer_id": "C-2", "balance": 100000},
                ],
                "rules": {
                    "version": "R-1",
                    "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [],
                },
            },
        },
    )
    sess = sm.get_or_create_session(session_id, __import__("app.models.requests", fromlist=["SessionConfig"]).SessionConfig.model_validate(start_ev.raw_payload["config"]))
    event_processor.process_event(sess, start_ev)
    return sm, sess


def add_hist(sess, seq: int, etype: str, dt: datetime, **fields) -> dict:
    raw = {
        "session_id": sess.session_id,
        "seq": seq,
        "type": etype,
        "ts": ts_str(dt),
        "received_at": ts_str(dt),
        **fields,
    }
    sess.history.append({"event": raw, "decision": "ACK"})
    sess.history_by_type.setdefault(etype, []).append((seq, int(dt.timestamp()), raw))
    return raw


def make_qualifying_fields(spec_name: str, *, key_val=None, cid="C-1", acct="A-1", cp="X-1", card="CARD-1", dev="D-1", agent="AG-1", amount: int | None = None, success=False, memo="hi", method="SMS_OTP", new_dev="D-NEW", first_seen=None):
    spec = FEATURE_SPECS[spec_name]
    etype = "TRANSFER" if "TRANSFER" in spec.event_types else sorted(spec.event_types)[0]
    if spec.key_path == ("account_id",) and key_val is not None:
        acct = key_val
    elif spec.key_path == ("customer", "id") and key_val is not None:
        cid = key_val
    elif spec.key_path == ("card_id",) and key_val is not None:
        card = key_val
    elif spec.key_path == ("device_id",) and key_val is not None:
        dev = key_val
    elif spec.key_path == ("counterparty", "account_id") and key_val is not None:
        cp = key_val

    if amount is None:
        if spec_name == "f.dev_big_60m":
            amount = 10000
        elif spec_name == "f.small_card_10m":
            amount = 100
        else:
            amount = 500
    if spec_name == "f.mins_since_login":
        success = True

    base = {"customer": make_customer(cid)}
    if etype == "TRANSFER":
        ev = {
            **base,
            "account_id": acct,
            "amount": amount,
            "rail": "NPSB",
            "device_id": dev,
            "geo": "Dhaka",
            "counterparty": {
                "account_id": cp,
                "bank": "Bank",
                "name": "Payee",
                "first_seen": first_seen,
            },
            "memo": memo,
        }
    elif etype == "MFS_CASHOUT":
        ev = {
            **base,
            "account_id": acct,
            "amount": amount,
            "agent_id": agent,
            "geo": "Dhaka",
            "memo": memo,
        }
    elif etype == "CARD_TXN":
        ev = {
            **base,
            "account_id": acct,
            "amount": amount,
            "card_id": card,
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
            "entry_mode": "POS",
        }
    elif etype == "BILL_PAY":
        ev = {
            **base,
            "account_id": acct,
            "amount": amount,
            "biller_category": "ELECTRICITY",
        }
    elif etype == "LOGIN":
        ev = {
            **base,
            "device_id": dev,
            "geo": "Dhaka",
            "success": success,
        }
    elif etype == "DEVICE_CHANGE":
        ev = {
            **base,
            "old_device_id": "D-OLD",
            "new_device_id": new_dev,
        }
    elif etype == "PASSWORD_RESET":
        ev = {
            **base,
            "device_id": dev,
            "method": method,
        }
    elif etype == "SIM_SWAP":
        ev = base
    else:
        ev = base
    return etype, ev


def test_exactly_49_features_registered() -> None:
    assert len(FEATURE_SPECS) == 49


@pytest.mark.parametrize("fname", sorted(FEATURE_SPECS.keys()))
def test_every_feature_keyword(fname: str) -> None:
    spec = FEATURE_SPECS[fname]

    # 1. Empty value on fresh session when key is present
    _, sess = start_session()
    cur_etype, cur_fields = make_qualifying_fields(fname, amount=250, agent="AG-CUR", acct="A-1")
    cur_ev = {"session_id": "S-F", "seq": 10, "type": cur_etype, "ts": ts_str(BASE_TS), "received_at": ts_str(BASE_TS), **cur_fields}

    val_empty = compute_fact(sess, cur_ev, fname)
    if spec.include_current:
        if spec.agg in ("count", "distinct"):
            assert val_empty == 1
        elif spec.agg in ("sum", "max"):
            assert val_empty == 250
    else:
        assert val_empty == spec.empty_value

    # 2. Missing current key -> None (even for 0-empty features)
    cur_no_key = {
        "session_id": "S-F",
        "seq": 10,
        "type": "SESSION_END",
        "ts": ts_str(BASE_TS),
        "received_at": ts_str(BASE_TS),
    }
    assert compute_fact(sess, cur_no_key, fname) is None

    # 3. Different key ignored
    _, sess_other = start_session()
    p_etype, p_fields = make_qualifying_fields(fname, key_val="OTHER-KEY")
    add_hist(sess_other, 2, p_etype, BASE_TS - timedelta(minutes=1), **p_fields)
    if not spec.include_current:
        assert compute_fact(sess_other, cur_ev, fname) == spec.empty_value

    # 4. Windowed boundary: t-W-1s excluded, t-W included
    if spec.window_mins is not None:
        q_amount = 10000 if fname == "f.dev_big_60m" else (100 if fname == "f.small_card_10m" else 500)
        _, sess_w = start_session()
        w = spec.window_mins
        p_out_type, p_out_fields = make_qualifying_fields(fname, amount=q_amount, agent="AG-OUT")
        add_hist(sess_w, 2, p_out_type, BASE_TS - timedelta(minutes=w, seconds=1), **p_out_fields)
        if not spec.include_current:
            assert compute_fact(sess_w, cur_ev, fname) == spec.empty_value

        _, sess_in = start_session()
        in_acct = "A-IN" if spec.key_path != ("account_id",) else "A-1"
        p_in_type, p_in_fields = make_qualifying_fields(fname, amount=q_amount, agent="AG-IN", acct=in_acct)
        add_hist(sess_in, 2, p_in_type, BASE_TS - timedelta(minutes=w), **p_in_fields)
        res_in = compute_fact(sess_in, cur_ev, fname)
        if spec.agg in ("count", "distinct"):
            assert res_in == (2 if spec.include_current else 1)
        elif spec.agg == "sum":
            assert res_in == (750 if spec.include_current else q_amount)
        elif spec.agg == "max":
            assert res_in == q_amount

    # 5. mins_since floor rounding (59s -> 0, 60s -> 1)
    if spec.agg == "mins_since":
        _, sess_59 = start_session()
        p_t, p_f = make_qualifying_fields(fname)
        add_hist(sess_59, 2, p_t, BASE_TS - timedelta(seconds=59), **p_f)
        assert compute_fact(sess_59, cur_ev, fname) == 0

        _, sess_60 = start_session()
        add_hist(sess_60, 2, p_t, BASE_TS - timedelta(seconds=60), **p_f)
        assert compute_fact(sess_60, cur_ev, fname) == 1

    # 6. distinct type-strictness: 1, "1", True, 1.0 are 4 distinct values
    if spec.agg == "distinct":
        _, sess_d = start_session()
        for idx, val in enumerate([1, "1", True, 1.0], start=2):
            if spec.target_path == ("agent_id",):
                pt, pf = make_qualifying_fields(fname, agent=val)
            elif spec.target_path == ("account_id",):
                pt, pf = make_qualifying_fields(fname, acct=val)
            elif spec.target_path == ("customer", "id"):
                pt, pf = make_qualifying_fields(fname, cid=val)
            else:
                pt, pf = make_qualifying_fields(fname, dev=val)
            add_hist(sess_d, idx, pt, BASE_TS - timedelta(minutes=1), **pf)
        # cur_ev uses a 5th distinct string value ("AG-CUR" / "A-1" / "D-1")
        expected = 5 if spec.include_current else 4
        assert compute_fact(sess_d, cur_ev, fname) == expected


def test_last_memo_and_last_out_memo_no_fallback_on_missing() -> None:
    _, sess = start_session()
    t1, f1 = make_qualifying_fields("f.last_memo", memo="first-memo")
    add_hist(sess, 2, t1, BASE_TS - timedelta(minutes=10), **f1)
    # Latest transfer has no memo key -> must return None, not "first-memo"!
    t2, f2 = make_qualifying_fields("f.last_memo", memo=None)
    del f2["memo"]
    add_hist(sess, 3, t2, BASE_TS - timedelta(minutes=5), **f2)

    cur_t, cur_f = make_qualifying_fields("f.last_memo")
    cur_ev = {"session_id": "S-F", "seq": 4, "type": cur_t, "ts": ts_str(BASE_TS), "received_at": ts_str(BASE_TS), **cur_f}
    assert compute_fact(sess, cur_ev, "f.last_memo") is None

    # Latest MFS_CASHOUT with memo overrides for f.last_out_memo
    m1, mf1 = make_qualifying_fields("f.cashouts_10m", memo="cash-memo")
    add_hist(sess, 4, m1, BASE_TS - timedelta(minutes=2), **mf1)
    assert compute_fact(sess, cur_ev, "f.last_out_memo") == "cash-memo"
    assert compute_fact(sess, cur_ev, "f.last_memo") is None


def test_unlisted_windows_and_unknown_features_missing() -> None:
    _, sess = start_session()
    cur_t, cur_f = make_qualifying_fields("f.out_count_10m")
    cur_ev = {"session_id": "S-F", "seq": 2, "type": cur_t, "ts": ts_str(BASE_TS), "received_at": ts_str(BASE_TS), **cur_f}
    for bad in ("f.out_count_35m", "f.failed_logins_15m", "f.out_sum_45m", "f.risk_score"):
        assert compute_fact(sess, cur_ev, bad) is None


def test_event_paths_and_builtins() -> None:
    _, sess = start_session()
    # Add beneficiary add 59s ago and 120s ago
    add_hist(
        sess,
        2,
        "BENEFICIARY_ADD",
        BASE_TS - timedelta(seconds=120),
        customer=make_customer("C-1"),
        beneficiary={"account_id": "X-1", "bank": "B", "name": "N"},
    )
    add_hist(
        sess,
        3,
        "BENEFICIARY_ADD",
        BASE_TS - timedelta(seconds=59),
        customer=make_customer("C-1"),
        beneficiary={"account_id": "X-1", "bank": "B", "name": "N"},
    )
    sess.fraud_payees.add("X-FRAUD")

    tr = {
        "session_id": "S-F",
        "seq": 4,
        "type": "TRANSFER",
        "ts": ts_str(BASE_TS),
        "received_at": ts_str(BASE_TS),
        "customer": make_customer("C-1", home_geo="Rajshahi", avg=0),
        "account_id": "A-1",
        "amount": 155,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Rajshahi",
        "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": "2026-12-08"},
        "memo": "",
    }
    facts = compute_facts(
        sess,
        tr,
        [
            "event.memo",
            "event.missing_field",
            "event.customer.segment",
            "account.balance",
            "txn.hour",
            "txn.geo_is_home",
            "txn.amount_pct_of_monthly_avg",
            "counterparty.is_new",
            "counterparty.first_seen_days",
            "counterparty.confirmed_fraud",
            "counterparty.mins_since_beneficiary_add",
        ],
    )
    assert facts == {
        "event.memo": "",
        "event.missing_field": None,
        "event.customer.segment": "SALARIED",
        "account.balance": 100000,
        "txn.hour": 23,
        "txn.geo_is_home": True,
        "txn.amount_pct_of_monthly_avg": 15500,  # 155*100 // max(1, 0)
        "counterparty.is_new": False,
        "counterparty.first_seen_days": 2,
        "counterparty.confirmed_fraud": False,
        "counterparty.mins_since_beneficiary_add": 0,  # floor(59/60)
    }

    # Array element addressing returns None
    assert compute_fact(sess, {"ts": ts_str(BASE_TS), "config": {"accounts": [{"account_id": "A-1"}]}}, "event.config.accounts.0.account_id") is None

    # Confirmed fraud True
    tr["counterparty"]["account_id"] = "X-FRAUD"
    assert compute_fact(sess, tr, "counterparty.confirmed_fraud") is True

    # Built-ins missing on BILL_PAY / LOGIN
    bill = {
        "session_id": "S-F",
        "seq": 5,
        "type": "BILL_PAY",
        "ts": ts_str(BASE_TS),
        "received_at": ts_str(BASE_TS),
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 100,
        "biller_category": "GAS",
    }
    assert compute_fact(sess, bill, "txn.geo_is_home") is None
    assert compute_fact(sess, bill, "counterparty.is_new") is None
    assert compute_fact(sess, bill, "account.balance") == 100000

    login = {
        "session_id": "S-F",
        "seq": 6,
        "type": "LOGIN",
        "ts": ts_str(BASE_TS),
        "received_at": ts_str(BASE_TS),
        "customer": make_customer("C-1"),
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": True,
    }
    assert compute_fact(sess, login, "account.balance") is None
    assert compute_fact(sess, login, "txn.hour") is None


def test_history_includes_declined_and_pre_rules_update(monkeypatch) -> None:
    sm, sess = start_session()
    monkeypatch.setattr(
        event_processor,
        "evaluate_rules",
        lambda _s, _e: RuleResult("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-1"], [], {}),
    )
    # seq 2: DECLINE'd transfer
    t_raw = {
        "session_id": "S-F",
        "seq": 2,
        "type": "TRANSFER",
        "ts": ts_str(BASE_TS - timedelta(minutes=5)),
        "received_at": ts_str(BASE_TS - timedelta(minutes=5)),
        "customer": make_customer("C-1"),
        "account_id": "A-1",
        "amount": 2000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
    }
    event_processor.process_event(sess, parse_and_validate_event(json.dumps(t_raw).encode(), sm))

    # seq 3: RULES_UPDATE
    ru_raw = {
        "session_id": "S-F",
        "seq": 3,
        "type": "RULES_UPDATE",
        "ts": ts_str(BASE_TS - timedelta(minutes=2)),
        "received_at": ts_str(BASE_TS - timedelta(minutes=2)),
        "rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
    }
    event_processor.process_event(sess, parse_and_validate_event(json.dumps(ru_raw).encode(), sm))

    # seq 4: new transfer sees seq 2 even though declined and before RULES_UPDATE
    cur = {
        **t_raw,
        "seq": 4,
        "ts": ts_str(BASE_TS),
        "received_at": ts_str(BASE_TS),
    }
    assert compute_fact(sess, cur, "f.out_count_10m") == 1
    assert compute_fact(sess, cur, "f.out_sum_15m") == 2000


def test_filter_edge_cases() -> None:
    _, sess = start_session()
    # f.cust_amt_60m skips LOGIN (no amount) and sums TRANSFER
    _, login_f = make_qualifying_fields("f.failed_25m", success=True)
    add_hist(sess, 2, "LOGIN", BASE_TS - timedelta(minutes=10), **login_f)
    _, tr_f = make_qualifying_fields("f.out_new_sum_90m", amount=1200, first_seen=None)
    add_hist(sess, 3, "TRANSFER", BASE_TS - timedelta(minutes=10), **tr_f)
    _, tr_old = make_qualifying_fields("f.out_new_sum_90m", amount=3000, first_seen="2026-01-01")
    add_hist(sess, 4, "TRANSFER", BASE_TS - timedelta(minutes=10), **tr_old)
    _, tr_small = make_qualifying_fields("f.out_new_sum_90m", amount=9999, first_seen=None)
    add_hist(sess, 5, "TRANSFER", BASE_TS - timedelta(minutes=10), **tr_small)
    _, card_big = make_qualifying_fields("f.small_card_10m", amount=101)
    add_hist(sess, 6, "CARD_TXN", BASE_TS - timedelta(minutes=2), **card_big)
    _, card_ok = make_qualifying_fields("f.small_card_10m", amount=100)
    add_hist(sess, 7, "CARD_TXN", BASE_TS - timedelta(minutes=2), **card_ok)

    cur_tr = {"session_id": "S-F", "seq": 8, "type": "TRANSFER", "ts": ts_str(BASE_TS), "received_at": ts_str(BASE_TS), **tr_f}
    assert compute_fact(sess, cur_tr, "f.cust_amt_60m") == 1200 + 3000 + 9999
    assert compute_fact(sess, cur_tr, "f.out_new_sum_90m") == 1200 + 9999
    assert compute_fact(sess, cur_tr, "f.dev_big_60m") == 0  # 9999 < 10000

    cur_card = {"session_id": "S-F", "seq": 9, "type": "CARD_TXN", "ts": ts_str(BASE_TS), "received_at": ts_str(BASE_TS), **card_ok}
    assert compute_fact(sess, cur_card, "f.small_card_10m") == 1


def test_night_0_fact_values() -> None:
    data = json.loads(Path("problem_set/Night_Watch_Night_0.json").read_text(encoding="utf-8"))
    sm = SessionManager()
    deliveries = sorted(data["deliveries"], key=lambda d: d["event"]["seq"])

    sess = None
    for d in deliveries:
        raw = d["event"]
        ev = parse_and_validate_event(json.dumps(raw).encode(), sm)
        if ev.type == "SESSION_START":
            from app.models.requests import SessionConfig

            sess = sm.get_or_create_session(ev.session_id, SessionConfig.model_validate(raw["config"]))
        if ev.seq == 6:
            got = compute_facts(
                sess,
                ev,
                ["f.mins_since_sim_swap", "counterparty.is_new", "f.out_count_10m", "f.failed_logins_45m"],
            )
            assert got == {
                "f.mins_since_sim_swap": 15,
                "counterparty.is_new": True,
                "f.out_count_10m": 0,
                "f.failed_logins_45m": 2,
            }
            break
        event_processor.process_event(sess, ev)
