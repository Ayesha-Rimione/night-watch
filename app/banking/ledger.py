from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.session_manager import Session
    from app.models.requests import ValidatedEvent


@dataclass
class EventRecord:
    seq: int
    event: dict[str, Any]
    event_type: str
    decision: str
    amount: int | None = None
    account_id: str | None = None
    hold_open: bool = False
    rail: str | None = None
    counterparty_account_id: str | None = None


@dataclass
class RuleResult:
    decision: str
    reasons: list[str] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)
    freeze_ids: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)


def dhaka_hour_key(ts: str) -> str:
    """Return YYYY-MM-DDTHH key in Dhaka (+06:00) from validated timestamp."""
    return ts[:13]


def is_confirmed_fraud(session: Session, account_id: str) -> bool:
    """Return True if analysts have confirmed this payee account_id as fraud."""
    return account_id in session.fraud_payees


def credit_account(session: Session, account_id: str, amount: int) -> int:
    """Credit amount to account_id (even if frozen) and return updated balance."""
    new_balance = session.balances[account_id] + amount
    session.balances[account_id] = new_balance
    if account_id in session.accounts:
        session.accounts[account_id].balance = new_balance
    return new_balance


def debit_account(session: Session, account_id: str, amount: int) -> int:
    """Debit or reserve amount from account_id and return updated available balance."""
    new_balance = session.balances[account_id] - amount
    session.balances[account_id] = new_balance
    if account_id in session.accounts:
        session.accounts[account_id].balance = new_balance
    return new_balance


def freeze_account(session: Session, account_id: str) -> None:
    session.frozen.add(account_id)
    if account_id in session.accounts:
        session.accounts[account_id].frozen = True


def apply_analyst_verdict(session: Session, event: ValidatedEvent) -> None:
    """Resolve an open hold and/or mark a TRANSFER payee as confirmed fraud."""
    raw = event.raw_payload
    ref_seq = raw["ref_seq"]
    verdict = raw["verdict"]

    rec = session.records.get(ref_seq)
    if rec is None:
        return

    if rec.decision == "HOLD" and rec.hold_open:
        if verdict == "FRAUD":
            if rec.account_id is not None and rec.amount is not None:
                credit_account(session, rec.account_id, rec.amount)
            rec.hold_open = False
        elif verdict == "LEGIT":
            rec.hold_open = False
            if (
                rec.event_type == "TRANSFER"
                and rec.rail == "INTERNAL"
                and rec.counterparty_account_id is not None
                and rec.amount is not None
            ):
                credit_account(session, rec.counterparty_account_id, rec.amount)

    if (
        verdict == "FRAUD"
        and rec.event_type == "TRANSFER"
        and rec.counterparty_account_id is not None
    ):
        session.fraud_payees.add(rec.counterparty_account_id)
