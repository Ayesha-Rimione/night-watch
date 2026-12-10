from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


EventType = Literal[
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
]

CustomerSegment = Literal[
    "STUDENT",
    "SALARIED",
    "BUSINESS",
    "ELDERLY",
    "EXPAT_FAMILY",
    "GENERAL",
]

AgeBand = Literal["18-25", "26-35", "36-45", "46-59", "60+"]
RailType = Literal["NPSB", "BEFTN", "RTGS", "INTERNAL"]
EntryMode = Literal["ONLINE", "POS"]
VerdictType = Literal["FRAUD", "LEGIT"]
RuleDecision = Literal["APPROVE", "HOLD", "DECLINE"]
FraudReason = Literal[
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
]


class CustomerBlock(StrictModel):
    id: str
    segment: CustomerSegment
    age_band: AgeBand
    account_age_days: int
    last_active_days: int
    avg_monthly_out: int
    home_geo: str


class CounterpartyBlock(StrictModel):
    account_id: str
    bank: str
    name: str
    first_seen: Optional[str]


class BeneficiaryBlock(StrictModel):
    account_id: str
    bank: str
    name: str


class MerchantBlock(StrictModel):
    id: str
    category: str
    country: str


class AccountConfig(StrictModel):
    account_id: str
    customer_id: str
    balance: int


class RuleDefault(StrictModel):
    decision: RuleDecision
    reason: FraudReason


class RawRule(StrictModel):
    id: str
    priority: int
    enabled: bool
    text: str


class RulesetInput(StrictModel):
    version: str
    default: RuleDefault
    rules: list[RawRule]


class SessionConfig(StrictModel):
    night_start: str
    night_end: str
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: list[AccountConfig]
    rules: RulesetInput


class ValidatedEvent(StrictModel):
    """Normalized container for a validated incoming event."""

    session_id: str
    seq: int
    type: EventType
    ts: str
    received_at: str
    raw_payload: dict
