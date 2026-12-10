from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Callable, Iterable

from app.banking.ledger import is_confirmed_fraud

if TYPE_CHECKING:
    from app.core.session_manager import Session
    from app.models.requests import ValidatedEvent

MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


@dataclass(frozen=True)
class FeatureSpec:
    event_types: frozenset[str]
    key_path: tuple[str, ...]
    window_mins: int | None
    agg: str  # "count" | "sum" | "max" | "distinct" | "latest_field" | "mins_since"
    target_path: tuple[str, ...] | None = None
    filter_fn: Callable[[dict[str, Any]], bool] | None = None
    include_current: bool = False
    empty_value: Any = 0


def _get_path(obj: Any, path: tuple[str, ...]) -> Any:
    cur = obj
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
        if cur is None:
            return None
    if isinstance(cur, (list, dict)):
        return None
    return cur


def _type_tag(value: Any) -> tuple[str, Any]:
    tname = type(value).__name__
    if isinstance(value, (list, dict)):
        return (tname, json.dumps(value, sort_keys=True))
    return (tname, value)


def _is_amount_at_least_10000(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return type(amt) is int and amt >= 10000


def _is_amount_at_most_100(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return type(amt) is int and amt <= 100


def _is_failed_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is False


def _is_success_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is True


def _is_new_counterparty_transfer(ev: dict[str, Any]) -> bool:
    return _get_path(ev, ("counterparty", "first_seen")) is None


_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
_TRANSFER_ONLY = frozenset({"TRANSFER"})
_MFS_ONLY = frozenset({"MFS_CASHOUT"})
_CARD_ONLY = frozenset({"CARD_TXN"})
_BILL_ONLY = frozenset({"BILL_PAY"})
_LOGIN_ONLY = frozenset({"LOGIN"})
_DEV_CHANGE_ONLY = frozenset({"DEVICE_CHANGE"})
_PW_RESET_ONLY = frozenset({"PASSWORD_RESET"})
_SIM_SWAP_ONLY = frozenset({"SIM_SWAP"})

FEATURE_SPECS: dict[str, FeatureSpec] = {
    "f.agents_90m": FeatureSpec(_MFS_ONLY, ("account_id",), 90, "distinct", ("agent_id",), include_current=True, empty_value=0),
    "f.bills_20m": FeatureSpec(_BILL_ONLY, ("account_id",), 20, "count", empty_value=0),
    "f.card_30m": FeatureSpec(_CARD_ONLY, ("card_id",), 30, "count", empty_value=0),
    "f.card_cnt_5m": FeatureSpec(_CARD_ONLY, ("card_id",), 5, "count", empty_value=0),
    "f.card_count_10m": FeatureSpec(_CARD_ONLY, ("card_id",), 10, "count", empty_value=0),
    "f.card_max_120m": FeatureSpec(_CARD_ONLY, ("card_id",), 120, "max", ("amount",), include_current=True, empty_value=None),
    "f.card_max_30m": FeatureSpec(_CARD_ONLY, ("card_id",), 30, "max", ("amount",), empty_value=None),
    "f.card_txn_15m": FeatureSpec(_CARD_ONLY, ("card_id",), 15, "count", empty_value=0),
    "f.cash_count_60m": FeatureSpec(_MFS_ONLY, ("customer", "id"), 60, "count", empty_value=0),
    "f.cash_max_45m": FeatureSpec(_MFS_ONLY, ("account_id",), 45, "max", ("amount",), empty_value=None),
    "f.cashouts_10m": FeatureSpec(_MFS_ONLY, ("account_id",), 10, "count", empty_value=0),
    "f.cp_senders_30m": FeatureSpec(_TRANSFER_ONLY, ("counterparty", "account_id"), 30, "distinct", ("account_id",), include_current=True, empty_value=0),
    "f.cust_amt_60m": FeatureSpec(frozenset({"TRANSFER", "LOGIN"}), ("customer", "id"), 60, "sum", ("amount",), empty_value=0),
    "f.dev_big_60m": FeatureSpec(frozenset({"TRANSFER", "MFS_CASHOUT"}), ("device_id",), 60, "count", filter_fn=_is_amount_at_least_10000, empty_value=0),
    "f.dev_fail_30m": FeatureSpec(_LOGIN_ONLY, ("device_id",), 30, "count", filter_fn=_is_failed_login, empty_value=0),
    "f.dev_people_60m": FeatureSpec(frozenset({"LOGIN", "TRANSFER"}), ("device_id",), 60, "distinct", ("customer", "id"), empty_value=0),
    "f.devices_60m": FeatureSpec(_LOGIN_ONLY, ("customer", "id"), 60, "distinct", ("device_id",), empty_value=0),
    "f.failed_25m": FeatureSpec(_LOGIN_ONLY, ("customer", "id"), 25, "count", filter_fn=_is_failed_login, empty_value=0),
    "f.last_memo": FeatureSpec(_TRANSFER_ONLY, ("account_id",), None, "latest_field", ("memo",), empty_value=None),
    "f.last_out_memo": FeatureSpec(frozenset({"TRANSFER", "MFS_CASHOUT"}), ("account_id",), None, "latest_field", ("memo",), empty_value=None),
    "f.last_reset_method": FeatureSpec(_PW_RESET_ONLY, ("customer", "id"), None, "latest_field", ("method",), empty_value=None),
    "f.mins_since_device_change": FeatureSpec(_DEV_CHANGE_ONLY, ("customer", "id"), None, "mins_since", empty_value=None),
    "f.mins_since_fail": FeatureSpec(_LOGIN_ONLY, ("customer", "id"), None, "mins_since", filter_fn=_is_failed_login, empty_value=None),
    "f.mins_since_login": FeatureSpec(_LOGIN_ONLY, ("customer", "id"), None, "mins_since", filter_fn=_is_success_login, empty_value=None),
    "f.mins_since_out": FeatureSpec(_OUT_TYPES, ("account_id",), None, "mins_since", empty_value=None),
    "f.mins_since_reset": FeatureSpec(_PW_RESET_ONLY, ("customer", "id"), None, "mins_since", empty_value=None),
    "f.mins_since_sim_swap": FeatureSpec(_SIM_SWAP_ONLY, ("customer", "id"), None, "mins_since", empty_value=None),
    "f.new_device": FeatureSpec(_DEV_CHANGE_ONLY, ("customer", "id"), None, "latest_field", ("new_device_id",), empty_value=None),
    "f.out_cnt_60m": FeatureSpec(_OUT_TYPES, ("account_id",), 60, "count", empty_value=0),
    "f.out_new_sum_90m": FeatureSpec(_TRANSFER_ONLY, ("account_id",), 90, "sum", ("amount",), filter_fn=_is_new_counterparty_transfer, empty_value=0),
    "f.out_sum_30m_inc": FeatureSpec(_OUT_TYPES, ("account_id",), 30, "sum", ("amount",), include_current=True, empty_value=0),
    "f.payers_60m": FeatureSpec(_TRANSFER_ONLY, ("counterparty", "account_id"), 60, "distinct", ("account_id",), empty_value=0),
    "f.senders_15m": FeatureSpec(_TRANSFER_ONLY, ("counterparty", "account_id"), 15, "distinct", ("account_id",), include_current=True, empty_value=0),
    "f.senders_to_cp_60m": FeatureSpec(_TRANSFER_ONLY, ("counterparty", "account_id"), 60, "distinct", ("account_id",), include_current=True, empty_value=0),
    "f.small_card_10m": FeatureSpec(_CARD_ONLY, ("card_id",), 10, "count", filter_fn=_is_amount_at_most_100, empty_value=0),
    "f.tr_max_60m": FeatureSpec(_TRANSFER_ONLY, ("account_id",), 60, "max", ("amount",), empty_value=None),
}

for _n in (20, 30, 45, 60):
    FEATURE_SPECS[f"f.failed_logins_{_n}m"] = FeatureSpec(
        _LOGIN_ONLY, ("customer", "id"), _n, "count", filter_fn=_is_failed_login, empty_value=0
    )

for _n in (10, 15, 20, 25, 30):
    FEATURE_SPECS[f"f.out_count_{_n}m"] = FeatureSpec(
        _OUT_TYPES, ("account_id",), _n, "count", empty_value=0
    )

for _n in (15, 30, 60, 90):
    FEATURE_SPECS[f"f.out_sum_{_n}m"] = FeatureSpec(
        _OUT_TYPES, ("account_id",), _n, "sum", ("amount",), empty_value=0
    )

BUILTIN_FACT_NAMES = frozenset(
    {
        "account.balance",
        "txn.hour",
        "txn.geo_is_home",
        "txn.amount_pct_of_monthly_avg",
        "counterparty.is_new",
        "counterparty.first_seen_days",
        "counterparty.confirmed_fraud",
        "counterparty.mins_since_beneficiary_add",
    }
)


def _raw_dict(event: ValidatedEvent | dict[str, Any]) -> dict[str, Any]:
    return event if isinstance(event, dict) else event.raw_payload


def _compute_builtin(
    session: Session, raw: dict[str, Any], cur_dt: datetime, cur_epoch: int, name: str
) -> Any:
    etype = raw.get("type")

    if name == "account.balance":
        if etype not in MONEY_OUT_TYPES:
            return None
        acct = raw.get("account_id")
        return session.balances.get(acct) if type(acct) is str else None

    if name == "txn.hour":
        if etype not in MONEY_OUT_TYPES:
            return None
        return cur_dt.hour

    if name == "txn.geo_is_home":
        if etype not in MONEY_OUT_TYPES:
            return None
        geo = raw.get("geo")
        home_geo = _get_path(raw, ("customer", "home_geo"))
        if type(geo) is not str or type(home_geo) is not str:
            return None
        return geo == home_geo

    if name == "txn.amount_pct_of_monthly_avg":
        if etype not in MONEY_OUT_TYPES:
            return None
        amount = raw.get("amount")
        avg = _get_path(raw, ("customer", "avg_monthly_out"))
        if type(amount) is not int or type(avg) is not int:
            return None
        return (amount * 100) // max(1, avg)

    if etype != "TRANSFER":
        return None

    if name == "counterparty.is_new":
        cp = raw.get("counterparty")
        if not isinstance(cp, dict) or "first_seen" not in cp:
            return None
        return cp["first_seen"] is None

    if name == "counterparty.first_seen_days":
        fs = _get_path(raw, ("counterparty", "first_seen"))
        if type(fs) is not str:
            return None
        return (cur_dt.date() - date.fromisoformat(fs)).days

    if name == "counterparty.confirmed_fraud":
        cp_acct = _get_path(raw, ("counterparty", "account_id"))
        if type(cp_acct) is not str:
            return None
        return is_confirmed_fraud(session, cp_acct)

    if name == "counterparty.mins_since_beneficiary_add":
        cust_id = _get_path(raw, ("customer", "id"))
        cp_acct = _get_path(raw, ("counterparty", "account_id"))
        if cust_id is None or cp_acct is None:
            return None
        cust_tag = _type_tag(cust_id)
        cp_tag = _type_tag(cp_acct)
        entries = session.history_by_type.get("BENEFICIARY_ADD", ())
        for _seq, past_epoch, past_raw in reversed(entries):
            p_cust = _get_path(past_raw, ("customer", "id"))
            p_ben = _get_path(past_raw, ("beneficiary", "account_id"))
            if p_cust is not None and p_ben is not None:
                if _type_tag(p_cust) == cust_tag and _type_tag(p_ben) == cp_tag:
                    return (cur_epoch - past_epoch) // 60
        return None

    return None


def _compute_feature(
    session: Session, raw: dict[str, Any], cur_epoch: int, spec: FeatureSpec
) -> Any:
    cur_key = _get_path(raw, spec.key_path)
    if cur_key is None:
        return None
    cur_key_tag = _type_tag(cur_key)

    # Latest-event aggregations (no window)
    if spec.agg in ("latest_field", "mins_since"):
        best_seq = -1
        best_epoch = -1
        best_raw: dict[str, Any] | None = None
        for etype in spec.event_types:
            entries = session.history_by_type.get(etype, ())
            for past_seq, past_epoch, past_raw in reversed(entries):
                p_key = _get_path(past_raw, spec.key_path)
                if p_key is None or _type_tag(p_key) != cur_key_tag:
                    continue
                if spec.filter_fn is not None and not spec.filter_fn(past_raw):
                    continue
                if past_seq > best_seq:
                    best_seq = past_seq
                    best_epoch = past_epoch
                    best_raw = past_raw
                break

        if best_raw is None:
            return spec.empty_value
        if spec.agg == "mins_since":
            return (cur_epoch - best_epoch) // 60
        assert spec.target_path is not None
        return _get_path(best_raw, spec.target_path)

    # Windowed aggregations: [t - W, t] inclusive
    assert spec.window_mins is not None
    min_epoch = cur_epoch - spec.window_mins * 60
    max_epoch = cur_epoch

    qualifying: list[dict[str, Any]] = []
    for etype in spec.event_types:
        entries = session.history_by_type.get(etype, ())
        for _past_seq, past_epoch, past_raw in reversed(entries):
            if past_epoch < min_epoch:
                break
            if past_epoch > max_epoch:
                continue
            p_key = _get_path(past_raw, spec.key_path)
            if p_key is None or _type_tag(p_key) != cur_key_tag:
                continue
            if spec.filter_fn is not None and not spec.filter_fn(past_raw):
                continue
            qualifying.append(past_raw)

    if spec.include_current:
        cur_type = raw.get("type")
        if cur_type in spec.event_types and (spec.filter_fn is None or spec.filter_fn(raw)):
            qualifying.append(raw)

    if spec.agg == "count":
        return len(qualifying)

    if spec.agg == "distinct":
        assert spec.target_path is not None
        seen: set[tuple[str, Any]] = set()
        for ev in qualifying:
            val = _get_path(ev, spec.target_path)
            if val is not None:
                seen.add(_type_tag(val))
        return len(seen)

    if spec.agg == "sum":
        assert spec.target_path is not None
        total = 0
        for ev in qualifying:
            val = _get_path(ev, spec.target_path)
            if type(val) is int:
                total += val
        return total

    if spec.agg == "max":
        assert spec.target_path is not None
        best: int | None = None
        for ev in qualifying:
            val = _get_path(ev, spec.target_path)
            if type(val) is int:
                if best is None or val > best:
                    best = val
        return best

    return spec.empty_value


def compute_fact(session: Session, event: ValidatedEvent | dict[str, Any], name: str) -> Any:
    """Compute a single event.<path>, built-in fact, or f.* feature; returns None if missing."""
    raw = _raw_dict(event)

    if name.startswith("event."):
        path = tuple(name[6:].split("."))
        if not path or any(p == "" for p in path):
            return None
        return _get_path(raw, path)

    cur_dt = datetime.fromisoformat(raw["ts"])
    cur_epoch = int(cur_dt.timestamp())

    if name in BUILTIN_FACT_NAMES:
        return _compute_builtin(session, raw, cur_dt, cur_epoch, name)

    spec = FEATURE_SPECS.get(name)
    if spec is not None:
        return _compute_feature(session, raw, cur_epoch, spec)

    return None


def compute_facts(
    session: Session, event: ValidatedEvent | dict[str, Any], names: Iterable[str]
) -> dict[str, Any]:
    """Compute every requested fact/feature name (None for missing)."""
    return {name: compute_fact(session, event, name) for name in names}
