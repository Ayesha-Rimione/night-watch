from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from pydantic import ValidationError

from app.core.errors import ApiError
from app.core.session_manager import SessionManager
from app.models.requests import (
    BeneficiaryBlock,
    CustomerBlock,
    MerchantBlock,
    RulesetInput,
    SessionConfig,
    ValidatedEvent,
)

ALL_EVENT_TYPES = frozenset(
    {
        "ANALYST_VERDICT",
        "BENEFICIARY_ADD",
        "BILL_PAY",
        "CARD_TXN",
        "DEVICE_CHANGE",
        "LOGIN",
        "MFS_CASHOUT",
        "PASSWORD_RESET",
        "REMITTANCE_IN",
        "RULES_UPDATE",
        "SALARY_CREDIT",
        "SESSION_END",
        "SESSION_START",
        "SIM_SWAP",
        "TRANSFER",
    }
)

MONEY_EVENT_TYPES = frozenset(
    {
        "BILL_PAY",
        "CARD_TXN",
        "MFS_CASHOUT",
        "REMITTANCE_IN",
        "SALARY_CREDIT",
        "TRANSFER",
    }
)

VALID_RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
VALID_ENTRY_MODES = frozenset({"ONLINE", "POS"})
VALID_VERDICTS = frozenset({"FRAUD", "LEGIT"})

REQUIRED_FIELDS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "ANALYST_VERDICT": ("ref_seq", "verdict"),
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "CARD_TXN": ("customer", "account_id", "amount", "card_id", "merchant", "entry_mode"),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
    "RULES_UPDATE": ("rules",),
    "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "SESSION_END": (),
    "SESSION_START": ("config",),
    "SIM_SWAP": ("customer",),
    "TRANSFER": ("customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"),
}

ENVELOPE_FIELDS = ("session_id", "seq", "type", "ts", "received_at")
CUSTOMER_FIELDS = (
    "id",
    "segment",
    "age_band",
    "account_age_days",
    "last_active_days",
    "avg_monthly_out",
    "home_geo",
)

DHAKA_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\+06:00$")
ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _reject_json_constant(_value: str) -> Any:
    raise ValueError("Non-standard JSON constant")


def _is_strict_int(value: Any) -> bool:
    return type(value) is int


def _is_strict_str(value: Any) -> bool:
    return type(value) is str


def _is_strict_bool(value: Any) -> bool:
    return type(value) is bool


def _is_valid_dhaka_ts(value: Any) -> bool:
    if not _is_strict_str(value):
        return False
    if not DHAKA_TS_RE.match(value):
        return False
    try:
        datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True


def _is_valid_iso_date(value: Any) -> bool:
    if not _is_strict_str(value):
        return False
    if not ISO_DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _require_keys(obj: dict[str, Any], keys: tuple[str, ...]) -> None:
    for key in keys:
        if key not in obj or obj[key] is None:
            raise ApiError(400, "MISSING_FIELD")


def _check_rules_presence(rules_obj: Any) -> None:
    if not isinstance(rules_obj, dict):
        return
    _require_keys(rules_obj, ("version", "default", "rules"))
    default_obj = rules_obj["default"]
    if isinstance(default_obj, dict):
        _require_keys(default_obj, ("decision", "reason"))
    rules_list = rules_obj["rules"]
    if isinstance(rules_list, list):
        for rule in rules_list:
            if isinstance(rule, dict):
                _require_keys(rule, ("id", "priority", "enabled", "text"))


def _check_per_type_presence(event_type: str, data: dict[str, Any]) -> None:
    _require_keys(data, REQUIRED_FIELDS_BY_TYPE[event_type])

    if "customer" in REQUIRED_FIELDS_BY_TYPE[event_type]:
        cust = data["customer"]
        if isinstance(cust, dict):
            _require_keys(cust, CUSTOMER_FIELDS)

    if event_type == "TRANSFER":
        cp = data["counterparty"]
        if isinstance(cp, dict):
            _require_keys(cp, ("account_id", "bank", "name"))
            if "first_seen" not in cp:
                raise ApiError(400, "MISSING_FIELD")
    elif event_type == "BENEFICIARY_ADD":
        ben = data["beneficiary"]
        if isinstance(ben, dict):
            _require_keys(ben, ("account_id", "bank", "name"))
    elif event_type == "CARD_TXN":
        merch = data["merchant"]
        if isinstance(merch, dict):
            _require_keys(merch, ("id", "category", "country"))
    elif event_type == "SESSION_START":
        cfg = data["config"]
        if isinstance(cfg, dict):
            _require_keys(
                cfg,
                (
                    "night_start",
                    "night_end",
                    "hold_capacity_per_hour",
                    "gap_timeout_ms",
                    "accounts",
                    "rules",
                ),
            )
            if isinstance(cfg["accounts"], list):
                for acc in cfg["accounts"]:
                    if isinstance(acc, dict):
                        _require_keys(acc, ("account_id", "customer_id", "balance"))
            _check_rules_presence(cfg["rules"])
    elif event_type == "RULES_UPDATE":
        _check_rules_presence(data["rules"])


def _validate_customer(cust: Any) -> None:
    if not isinstance(cust, dict):
        raise ApiError(400, "INVALID_FIELD")
    try:
        parsed = CustomerBlock.model_validate(cust)
    except ValidationError as exc:
        raise ApiError(400, "INVALID_FIELD") from exc
    if parsed.account_age_days < 0 or parsed.last_active_days < 0 or parsed.avg_monthly_out < 0:
        raise ApiError(400, "INVALID_FIELD")


def _validate_rules_obj(rules_obj: Any) -> None:
    if not isinstance(rules_obj, dict):
        raise ApiError(400, "INVALID_FIELD")
    try:
        RulesetInput.model_validate(rules_obj)
    except ValidationError as exc:
        raise ApiError(400, "INVALID_FIELD") from exc


def _validate_types_and_values(event_type: str, data: dict[str, Any]) -> None:
    if not _is_strict_str(data["session_id"]):
        raise ApiError(400, "INVALID_FIELD")
    if not _is_strict_int(data["seq"]) or data["seq"] < 1:
        raise ApiError(400, "INVALID_FIELD")
    if not _is_valid_dhaka_ts(data["ts"]) or not _is_valid_dhaka_ts(data["received_at"]):
        raise ApiError(400, "INVALID_FIELD")

    if "customer" in REQUIRED_FIELDS_BY_TYPE[event_type]:
        _validate_customer(data["customer"])

    if event_type in MONEY_EVENT_TYPES:
        if not _is_strict_str(data["account_id"]):
            raise ApiError(400, "INVALID_FIELD")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "SESSION_START":
        cfg = data["config"]
        if not isinstance(cfg, dict):
            raise ApiError(400, "INVALID_FIELD")
        if not _is_valid_dhaka_ts(cfg["night_start"]) or not _is_valid_dhaka_ts(cfg["night_end"]):
            raise ApiError(400, "INVALID_FIELD")
        _validate_rules_obj(cfg["rules"])
        try:
            parsed_cfg = SessionConfig.model_validate(cfg)
        except ValidationError as exc:
            raise ApiError(400, "INVALID_FIELD") from exc
        if parsed_cfg.hold_capacity_per_hour < 0 or parsed_cfg.gap_timeout_ms < 0:
            raise ApiError(400, "INVALID_FIELD")
        if any(acc.balance < 0 for acc in parsed_cfg.accounts):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "RULES_UPDATE":
        _validate_rules_obj(data["rules"])

    elif event_type == "ANALYST_VERDICT":
        if not _is_strict_int(data["ref_seq"]) or data["ref_seq"] < 1:
            raise ApiError(400, "INVALID_FIELD")
        if not _is_strict_str(data["verdict"]) or data["verdict"] not in VALID_VERDICTS:
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "BENEFICIARY_ADD":
        if not isinstance(data["beneficiary"], dict):
            raise ApiError(400, "INVALID_FIELD")
        try:
            BeneficiaryBlock.model_validate(data["beneficiary"])
        except ValidationError as exc:
            raise ApiError(400, "INVALID_FIELD") from exc

    elif event_type == "BILL_PAY":
        if not _is_strict_str(data["biller_category"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "CARD_TXN":
        if not _is_strict_str(data["card_id"]):
            raise ApiError(400, "INVALID_FIELD")
        if not isinstance(data["merchant"], dict):
            raise ApiError(400, "INVALID_FIELD")
        try:
            MerchantBlock.model_validate(data["merchant"])
        except ValidationError as exc:
            raise ApiError(400, "INVALID_FIELD") from exc
        if not _is_strict_str(data["entry_mode"]) or data["entry_mode"] not in VALID_ENTRY_MODES:
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "DEVICE_CHANGE":
        if not _is_strict_str(data["old_device_id"]) or not _is_strict_str(data["new_device_id"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "LOGIN":
        if not _is_strict_str(data["device_id"]) or not _is_strict_str(data["geo"]):
            raise ApiError(400, "INVALID_FIELD")
        if not _is_strict_bool(data["success"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "MFS_CASHOUT":
        if not _is_strict_str(data["agent_id"]) or not _is_strict_str(data["geo"]):
            raise ApiError(400, "INVALID_FIELD")
        if "memo" in data and data["memo"] is not None and not _is_strict_str(data["memo"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "PASSWORD_RESET":
        if not _is_strict_str(data["device_id"]) or not _is_strict_str(data["method"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "REMITTANCE_IN":
        if not _is_strict_str(data["source_country"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "SALARY_CREDIT":
        if not _is_strict_str(data["source"]):
            raise ApiError(400, "INVALID_FIELD")

    elif event_type == "TRANSFER":
        if not _is_strict_str(data["rail"]) or data["rail"] not in VALID_RAILS:
            raise ApiError(400, "INVALID_FIELD")
        if not _is_strict_str(data["device_id"]) or not _is_strict_str(data["geo"]):
            raise ApiError(400, "INVALID_FIELD")
        cp = data["counterparty"]
        if not isinstance(cp, dict):
            raise ApiError(400, "INVALID_FIELD")
        if not (
            _is_strict_str(cp["account_id"])
            and _is_strict_str(cp["bank"])
            and _is_strict_str(cp["name"])
        ):
            raise ApiError(400, "INVALID_FIELD")
        if cp["first_seen"] is not None and not _is_valid_iso_date(cp["first_seen"]):
            raise ApiError(400, "INVALID_FIELD")
        if "memo" in data and data["memo"] is not None and not _is_strict_str(data["memo"]):
            raise ApiError(400, "INVALID_FIELD")


def parse_and_validate_event(
    raw_body: bytes,
    session_manager: SessionManager,
) -> ValidatedEvent:
    """Validate raw request bytes in exact spec order and return a ValidatedEvent."""
    try:
        decoded = raw_body.decode("utf-8")
        data = json.loads(decoded, parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ApiError(400, "MALFORMED_JSON") from exc

    if not isinstance(data, dict):
        raise ApiError(400, "MALFORMED_JSON")

    _require_keys(data, ENVELOPE_FIELDS)

    event_type = data["type"]
    if not _is_strict_str(event_type) or event_type not in ALL_EVENT_TYPES:
        raise ApiError(400, "UNKNOWN_TYPE")

    _check_per_type_presence(event_type, data)
    _validate_types_and_values(event_type, data)

    session_id = data["session_id"]
    if event_type != "SESSION_START":
        session = session_manager.get_session(session_id)
        if session is None:
            raise ApiError(400, "UNKNOWN_SESSION")

        if event_type in MONEY_EVENT_TYPES:
            if data["account_id"] not in session.accounts:
                raise ApiError(400, "UNKNOWN_ACCOUNT")
            if event_type == "TRANSFER" and data["rail"] == "INTERNAL":
                if data["counterparty"]["account_id"] not in session.accounts:
                    raise ApiError(400, "UNKNOWN_ACCOUNT")

    return ValidatedEvent(
        session_id=session_id,
        seq=data["seq"],
        type=event_type,
        ts=data["ts"],
        received_at=data["received_at"],
        raw_payload=data,
    )
