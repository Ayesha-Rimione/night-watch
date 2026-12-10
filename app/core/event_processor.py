from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.banking.ledger import (
    EventRecord,
    RuleResult,
    apply_analyst_verdict,
    credit_account,
    debit_account,
    dhaka_hour_key,
    freeze_account,
)
from app.engine.rule_compiler import CompiledRuleset, CompileError, compile_ruleset
from app.engine.rule_evaluator import evaluate_compiled_ruleset
from app.models.requests import RuleDefault, RulesetInput, ValidatedEvent

if TYPE_CHECKING:
    from app.core.session_manager import Session

MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def evaluate_rules(session: Session, event: ValidatedEvent) -> RuleResult:
    """Evaluate the live compiled ruleset for an event reaching step 4."""
    compiled = session.compiled_ruleset
    if compiled is None:
        default = (
            session.ruleset.default
            if session.ruleset is not None
            else RuleDefault(decision="APPROVE", reason="NONE")
        )
        compiled = CompiledRuleset(version="empty", default=default, rules=(), fact_names=())
    return evaluate_compiled_ruleset(session, event, compiled)


def _plain_ack() -> dict[str, Any]:
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def _record_event(
    session: Session,
    event: ValidatedEvent,
    decision: str,
    *,
    amount: int | None = None,
    account_id: str | None = None,
    hold_open: bool = False,
    rail: str | None = None,
    counterparty_account_id: str | None = None,
) -> None:
    session.history.append({"event": event.raw_payload, "decision": decision})
    ts_epoch = int(datetime.fromisoformat(event.ts).timestamp())
    session.history_by_type.setdefault(event.type, []).append(
        (event.seq, ts_epoch, event.raw_payload)
    )
    session.records[event.seq] = EventRecord(
        seq=event.seq,
        event=event.raw_payload,
        event_type=event.type,
        decision=decision,
        amount=amount,
        account_id=account_id,
        hold_open=hold_open,
        rail=rail,
        counterparty_account_id=counterparty_account_id,
    )


def process_event(session: Session, event: ValidatedEvent) -> tuple[int, dict[str, Any]]:
    """Run the banking decision pipeline for a single in-order event."""
    raw = event.raw_payload
    etype = event.type

    # 1. Non-money events
    if etype not in MONEY_IN_TYPES and etype not in MONEY_OUT_TYPES:
        if etype == "SESSION_START":
            try:
                session.compiled_ruleset = compile_ruleset(session.ruleset)
            except CompileError:
                default = (
                    session.ruleset.default
                    if session.ruleset is not None
                    else RuleDefault(decision="APPROVE", reason="NONE")
                )
                session.compiled_ruleset = CompiledRuleset(
                    version=session.ruleset.version if session.ruleset else "empty",
                    default=default,
                    rules=(),
                    fact_names=(),
                )
                _record_event(session, event, "ACK")
                return 422, {"error": "COMPILATION_FAILED"}
        elif etype == "RULES_UPDATE":
            new_ruleset = RulesetInput.model_validate(raw["rules"])
            try:
                compiled = compile_ruleset(new_ruleset)
            except CompileError:
                _record_event(session, event, "ACK")
                return 422, {"error": "COMPILATION_FAILED"}
            session.ruleset = new_ruleset
            session.compiled_ruleset = compiled
        elif etype == "ANALYST_VERDICT":
            apply_analyst_verdict(session, event)

        _record_event(session, event, "ACK")
        return 200, _plain_ack()

    account_id: str = raw["account_id"]
    amount: int = raw["amount"]

    # 2. Money coming in (SALARY_CREDIT / REMITTANCE_IN)
    if etype in MONEY_IN_TYPES:
        bal = credit_account(session, account_id, amount)
        _record_event(session, event, "APPROVE", amount=amount, account_id=account_id)
        return 200, {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": bal,
            "explanation": f"APPROVE {etype} credit of {amount} to {account_id}; balance_after={bal}.",
        }

    # 3. Money-out events (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY)
    rail = raw.get("rail") if etype == "TRANSFER" else None
    cp_account_id = raw["counterparty"]["account_id"] if etype == "TRANSFER" else None

    # 3a. Frozen account check
    if account_id in session.frozen:
        bal = session.balances[account_id]
        _record_event(
            session,
            event,
            "DECLINE",
            amount=amount,
            account_id=account_id,
            rail=rail,
            counterparty_account_id=cp_account_id,
        )
        return 200, {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": bal,
            "explanation": f"DECLINE {etype} from {account_id}: account is frozen.",
        }

    # 3b. Sufficient available balance check
    if session.balances[account_id] < amount:
        bal = session.balances[account_id]
        _record_event(
            session,
            event,
            "DECLINE",
            amount=amount,
            account_id=account_id,
            rail=rail,
            counterparty_account_id=cp_account_id,
        )
        return 200, {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": bal,
            "explanation": f"DECLINE {etype} from {account_id}: insufficient funds ({bal} < {amount}).",
        }

    # 3c. Evaluate rules
    rule_result = evaluate_rules(session, event)
    decision = rule_result.decision
    reason_codes = list(rule_result.reasons) if rule_result.reasons else ["NONE"]
    matched_rules = list(rule_result.matched)
    facts = dict(rule_result.facts)

    # 3d. Hold capacity check (Dhaka clock hour)
    if decision == "HOLD":
        hour_key = dhaka_hour_key(event.ts)
        used = session.hold_counts.get(hour_key, 0)
        if used >= session.config.hold_capacity_per_hour:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            session.hold_counts[hour_key] = used + 1

    # 3e. Freeze check
    actions: list[dict[str, str]] = []
    if decision == "DECLINE" and rule_result.freeze_ids:
        freeze_account(session, account_id)
        actions = [{"type": "FREEZE", "account_id": account_id}]

    # 3f. Apply money effect
    hold_open = False
    if decision == "APPROVE":
        debit_account(session, account_id, amount)
        if etype == "TRANSFER" and rail == "INTERNAL" and cp_account_id is not None:
            credit_account(session, cp_account_id, amount)
    elif decision == "HOLD":
        debit_account(session, account_id, amount)
        hold_open = True

    # 3g. Final balance_after, explanation, record
    bal = session.balances[account_id]
    _record_event(
        session,
        event,
        decision,
        amount=amount,
        account_id=account_id,
        hold_open=hold_open,
        rail=rail,
        counterparty_account_id=cp_account_id,
    )
    matched_desc = ",".join(matched_rules) if matched_rules else "default"
    reasons_desc = ",".join(reason_codes)
    facts_desc = ", ".join(
        f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in facts.items()
    )
    explanation = (
        f"{decision} by {matched_desc} ({reasons_desc}); facts: {facts_desc}."
        if facts_desc
        else f"{decision} by {matched_desc} ({reasons_desc}); balance_after={bal}."
    )
    return 200, {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": bal,
        "facts": facts,
        "explanation": explanation,
    }
