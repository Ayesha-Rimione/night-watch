from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, Any, Callable

from app.banking.ledger import RuleResult
from app.engine.fact_calculator import compute_fact, compute_facts
from app.engine.rule_compiler import CompiledRule, CompiledRuleset
from app.models.requests import RuleDefault

if TYPE_CHECKING:
    from app.core.session_manager import Session
    from app.models.requests import ValidatedEvent

_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _same_json_type(a: Any, b: Any) -> bool:
    """Strict JSON type equality: bool is NOT int."""
    return type(a) is type(b)


def _is_strict_int(v: Any) -> bool:
    return type(v) is int


def _eval_leaf(fact_name: str, op: str, expected: Any, get_fact: Callable[[str], Any]) -> bool:
    fv = get_fact(fact_name)

    if op == "is_missing":
        return fv is None

    if fv is None:
        return False

    if op == "eq":
        return _same_json_type(fv, expected) and fv == expected

    if op == "neq":
        if not _same_json_type(fv, expected):
            return False
        return fv != expected

    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_strict_int(fv) and _is_strict_int(expected)):
            return False
        if op == "gt":
            return fv > expected
        if op == "gte":
            return fv >= expected
        if op == "lt":
            return fv < expected
        return fv <= expected

    if op == "in":
        if not isinstance(expected, list):
            return False
        return any(_same_json_type(fv, el) and fv == el for el in expected)

    if op == "not_in":
        if not isinstance(expected, list):
            return False
        return not any(_same_json_type(fv, el) and fv == el for el in expected)

    if op == "contains_any":
        if type(fv) is not str or not isinstance(expected, list):
            return False
        fv_norm = unicodedata.normalize("NFC", fv).lower()
        for el in expected:
            if type(el) is str:
                el_norm = unicodedata.normalize("NFC", el).lower()
                if el_norm in fv_norm:
                    return True
        return False

    return False


def eval_condition(cond: dict[str, Any], get_fact: Callable[[str], Any]) -> bool:
    """Evaluate a compiled condition AST against get_fact(name) -> value | None."""
    if "fact" in cond:
        return _eval_leaf(cond["fact"], cond["op"], cond.get("value"), get_fact)
    if "all" in cond:
        return all(eval_condition(child, get_fact) for child in cond["all"])
    if "any" in cond:
        return any(eval_condition(child, get_fact) for child in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], get_fact)
    return False


def combine_matches(
    matched_rules: list[CompiledRule],
    default: RuleDefault,
) -> tuple[str, list[str], list[str]]:
    """Combine matched rules into (decision, reason_codes, freeze_ids).

    Isolated function so multi-match combination policy can be swapped cleanly.
    """
    if not matched_rules:
        return default.decision, [default.reason], []

    decision = max(
        (r.then.decision for r in matched_rules),
        key=lambda d: _SEVERITY[d],
    )

    reasons: list[str] = []
    seen: set[str] = set()
    for r in matched_rules:
        reason = r.then.reason
        if reason != "NONE" and reason not in seen:
            seen.add(reason)
            reasons.append(reason)
    if not reasons:
        reasons = ["NONE"]

    freeze_ids = [
        r.id for r in matched_rules if r.then.decision == "DECLINE" and r.then.freeze
    ]
    return decision, reasons, freeze_ids


def evaluate_compiled_ruleset(
    session: Session,
    event: ValidatedEvent,
    compiled: CompiledRuleset,
) -> RuleResult:
    """Evaluate a CompiledRuleset for an event reaching pipeline step 4."""
    facts = compute_facts(session, event, compiled.fact_names)

    def get_fact(name: str) -> Any:
        if name in facts:
            return facts[name]
        if name.startswith("unknown:"):
            return None
        return compute_fact(session, event, name)

    matched_rules: list[CompiledRule] = []
    for rule in compiled.rules:
        if eval_condition(rule.when, get_fact):
            matched_rules.append(rule)
            if rule.stop:
                break

    decision, reasons, freeze_ids = combine_matches(matched_rules, compiled.default)
    return RuleResult(
        decision=decision,
        reasons=reasons,
        matched=[r.id for r in matched_rules],
        freeze_ids=freeze_ids,
        facts=facts,
    )
