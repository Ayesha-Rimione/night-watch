from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.engine.rule_compiler import CompiledRule, CompileError, RuleThen, compile_rule_text, compile_ruleset
from app.engine.rule_evaluator import combine_matches, eval_condition
from app.main import create_app
from app.models.requests import RuleDefault


def test_night_0_r1_and_r2_exact_match_rl_1_7() -> None:
    data = json.loads(Path("problem_set/Night_Watch_Night_0.json").read_text(encoding="utf-8"))
    r1_json = data["deliveries"][0]["event"]["config"]["rules"]
    r2_json = data["deliveries"][4]["event"]["rules"]

    expected_r1_rule = {
        "id": "R-ATO-02",
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
        "stop": True,
    }

    expected_r2_rules = [
        expected_r1_rule,
        {
            "id": "R-ATO-03",
            "when": {
                "all": [
                    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                ]
            },
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
            "stop": False,
        },
    ]

    c1 = compile_ruleset(r1_json)
    assert [r.to_dict() for r in c1.rules] == [expected_r1_rule]

    c2 = compile_ruleset(r2_json)
    assert [r.to_dict() for r in c2.rules] == expected_r2_rules


REWORDING_CASES: list[tuple[str, dict]] = [
    # 1. Outcome first, 1 sentence, gte "at least"
    (
        "Decline it as card testing when the amount is at least 5000 Taka, and don't check any further rules.",
        {
            "id": "T-1",
            "when": {"fact": "event.amount", "op": "gte", "value": 5000},
            "then": {"decision": "DECLINE", "reason": "CARD_TESTING"},
            "stop": True,
        },
    ),
    # 2. Outcome first, 2 sentences, freeze
    (
        "Decline it as an account takeover and freeze the account when the customer's SIM was swapped 30 minutes ago or less. Once that matches, don't check any further rules.",
        {
            "id": "T-2",
            "when": {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 30},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
            "stop": True,
        },
    ),
    # 3. Condition first, lte "no more than", approve + NONE + continue
    (
        "If the amount is no more than 1000 Taka, then approve it with no fraud reason, and keep checking the rest.",
        {
            "id": "T-3",
            "when": {"fact": "event.amount", "op": "lte", "value": 1000},
            "then": {"decision": "APPROVE", "reason": "NONE"},
            "stop": False,
        },
    ),
    # 4. Condition first, gt "more than", two sentences
    (
        "If the amount is more than 25000 Taka. Hold it for the analysts as a social engineering scam, and keep checking the rest.",
        {
            "id": "T-4",
            "when": {"fact": "event.amount", "op": "gt", "value": 25000},
            "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM"},
            "stop": False,
        },
    ),
    # 5. lt "less than"
    (
        "If the available balance is less than 500 Taka, decline it as dormant reactivation, and keep checking the rest.",
        {
            "id": "T-5",
            "when": {"fact": "account.balance", "op": "lt", "value": 500},
            "then": {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION"},
            "stop": False,
        },
    ),
    # 6. neq "is not equal to"
    (
        "If the transfer rail is not equal to \"INTERNAL\", hold it as mule activity, and don't check any further rules.",
        {
            "id": "T-6",
            "when": {"fact": "event.rail", "op": "neq", "value": "INTERNAL"},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
            "stop": True,
        },
    ),
    # 7. neq "is something other than"
    (
        "If the merchant's country is something other than \"BD\", hold it for the analysts as card testing, and keep checking the rest.",
        {
            "id": "T-7",
            "when": {"fact": "event.merchant.country", "op": "neq", "value": "BD"},
            "then": {"decision": "HOLD", "reason": "CARD_TESTING"},
            "stop": False,
        },
    ),
    # 8. in list
    (
        "If the transfer rail is one of \"NPSB\", \"BEFTN\" or \"RTGS\", approve it with no fraud reason, and keep checking the rest.",
        {
            "id": "T-8",
            "when": {"fact": "event.rail", "op": "in", "value": ["NPSB", "BEFTN", "RTGS"]},
            "then": {"decision": "APPROVE", "reason": "NONE"},
            "stop": False,
        },
    ),
    # 9. not_in 1-element list
    (
        "If the merchant's country is none of these: \"BD\", hold it as card testing, and keep checking the rest.",
        {
            "id": "T-9",
            "when": {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]},
            "then": {"decision": "HOLD", "reason": "CARD_TESTING"},
            "stop": False,
        },
    ),
    # 10. contains_any with Bangla, spaces, case preserved
    (
        "If the memo contains any of these, ignoring case: \"Cash\", \"ইনভেস্ট বোনাস\", \"urgent fee\", hold it as a social engineering scam, and keep checking the rest.",
        {
            "id": "T-10",
            "when": {"fact": "event.memo", "op": "contains_any", "value": ["Cash", "ইনভেস্ট বোনাস", "urgent fee"]},
            "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM"},
            "stop": False,
        },
    ),
    # 11. is_missing
    (
        "If the memo is missing or null, approve it with no fraud reason, and keep checking the rest.",
        {
            "id": "T-11",
            "when": {"fact": "event.memo", "op": "is_missing", "value": None},
            "then": {"decision": "APPROVE", "reason": "NONE"},
            "stop": False,
        },
    ),
    # 12. Typed number mismatch ("the number 1")
    (
        "If whether the payee is new equals the number 1, decline it as an account takeover, and don't check any further rules.",
        {
            "id": "T-12",
            "when": {"fact": "counterparty.is_new", "op": "eq", "value": 1},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"},
            "stop": True,
        },
    ),
    # 13. Typed string mismatch ("the string \"7000\"")
    (
        "If the amount equals the string \"7000\", decline it as card testing, and don't check any further rules.",
        {
            "id": "T-13",
            "when": {"fact": "event.amount", "op": "eq", "value": "7000"},
            "then": {"decision": "DECLINE", "reason": "CARD_TESTING"},
            "stop": True,
        },
    ),
    # 14. Empty value list (in)
    (
        "If the transfer rail is one of an empty list of values, which is never true, decline it as mule activity, and don't check any further rules.",
        {
            "id": "T-14",
            "when": {"fact": "event.rail", "op": "in", "value": []},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
            "stop": True,
        },
    ),
    # 15. Empty condition list (all = true)
    (
        "If all of an empty list of conditions are met, which is always true, approve it with no fraud reason, and keep checking the rest.",
        {
            "id": "T-15",
            "when": {"all": []},
            "then": {"decision": "APPROVE", "reason": "NONE"},
            "stop": False,
        },
    ),
    # 16. "it is not the case that" over a group ("both ... and ...")
    (
        "If it is not the case that both the transfer rail is \"INTERNAL\" and the amount is less than 5000, hold it as mule activity, and keep checking the rest.",
        {
            "id": "T-16",
            "when": {
                "not": {
                    "all": [
                        {"fact": "event.rail", "op": "eq", "value": "INTERNAL"},
                        {"fact": "event.amount", "op": "lt", "value": 5000},
                    ]
                }
            },
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
            "stop": False,
        },
    ),
    # 17. 3-level nesting: all of these -> both -> either
    (
        "Hold it for the analysts as a social engineering scam when all of these: both elderly customers and the amount is 20000 Taka or more, and either the payee is new or the memo contains any of these, ignoring case: \"loan\". Keep checking the rest.",
        {
            "id": "T-17",
            "when": {
                "all": [
                    {
                        "all": [
                            {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
                            {"fact": "event.amount", "op": "gte", "value": 20000},
                        ]
                    },
                    {
                        "any": [
                            {"fact": "counterparty.is_new", "op": "eq", "value": True},
                            {"fact": "event.memo", "op": "contains_any", "value": ["loan"]},
                        ]
                    },
                ]
            },
            "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM"},
            "stop": False,
        },
    ),
    # 18. Plain enum: sent by RTGS & aged 60 or more
    (
        "If both sent by RTGS and aged 60 or more, hold it as a social engineering scam, and keep checking the rest.",
        {
            "id": "T-18",
            "when": {
                "all": [
                    {"fact": "event.rail", "op": "eq", "value": "RTGS"},
                    {"fact": "event.customer.age_band", "op": "eq", "value": "60+"},
                ]
            },
            "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM"},
            "stop": False,
        },
    ),
    # 19. Plain enum: aged 26-35 & card used online
    (
        "If both aged 26-35 and the card was used online, hold it as card testing, and keep checking the rest.",
        {
            "id": "T-19",
            "when": {
                "all": [
                    {"fact": "event.customer.age_band", "op": "eq", "value": "26-35"},
                    {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"},
                ]
            },
            "then": {"decision": "HOLD", "reason": "CARD_TESTING"},
            "stop": False,
        },
    ),
    # 20. Multiple windows: f.out_count_25m vs f.out_cnt_60m
    (
        "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 25 minutes before this event is 4 or more, decline it as mule activity, and don't check any further rules.",
        {
            "id": "T-20",
            "when": {"fact": "f.out_count_25m", "op": "gte", "value": 4},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
            "stop": True,
        },
    ),
    # 21. f.out_cnt_60m
    (
        "If the number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before this event is 10 or more, hold it as mule activity, and keep checking the rest.",
        {
            "id": "T-21",
            "when": {"fact": "f.out_cnt_60m", "op": "gte", "value": 10},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
            "stop": False,
        },
    ),
    # 22. f.out_sum_30m_inc vs f.out_sum_30m
    (
        "If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event, including this one, is 100000 Taka or more, decline it as dormant reactivation, and don't check any further rules.",
        {
            "id": "T-22",
            "when": {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 100000},
            "then": {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION"},
            "stop": True,
        },
    ),
    # 23. f.out_sum_30m (excluding current)
    (
        "If the sum of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event is 80000 Taka or more, hold it as dormant reactivation, and keep checking the rest.",
        {
            "id": "T-23",
            "when": {"fact": "f.out_sum_30m", "op": "gte", "value": 80000},
            "then": {"decision": "HOLD", "reason": "DORMANT_REACTIVATION"},
            "stop": False,
        },
    ),
    # 24. f.senders_to_cp_60m vs f.payers_60m
    (
        "If the number of different accounts sending transfers to the same payee account in the 60 minutes before this event, including this one, is 3 or more, hold it as mule activity, and keep checking the rest.",
        {
            "id": "T-24",
            "when": {"fact": "f.senders_to_cp_60m", "op": "gte", "value": 3},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
            "stop": False,
        },
    ),
    # 25. f.payers_60m (current excluded)
    (
        "If the number of different accounts among earlier transfers to the same payee account in the 60 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest.",
        {
            "id": "T-25",
            "when": {"fact": "f.payers_60m", "op": "gte", "value": 2},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
            "stop": False,
        },
    ),
    # 26. f.small_card_10m
    (
        "If the number of earlier card payments of the same card whose amount is at most 100 in the 10 minutes before this event is 3 or more, decline it as card testing, freeze the account, and don't check any further rules.",
        {
            "id": "T-26",
            "when": {"fact": "f.small_card_10m", "op": "gte", "value": 3},
            "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
            "stop": True,
        },
    ),
    # 27. f.dev_big_60m
    (
        "If the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 in the 60 minutes before this event is 2 or more, hold it as an account takeover, and keep checking the rest.",
        {
            "id": "T-27",
            "when": {"fact": "f.dev_big_60m", "op": "gte", "value": 2},
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
            "stop": False,
        },
    ),
    # 28. counterparty.confirmed_fraud + any one of these
    (
        "If any one of these: the payee is a confirmed fraudster, or the customer's password was reset 15 minutes ago or less, decline it as an account takeover and freeze the account, and don't check any further rules.",
        {
            "id": "T-28",
            "when": {
                "any": [
                    {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
                    {"fact": "f.mins_since_reset", "op": "lte", "value": 15},
                ]
            },
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
            "stop": True,
        },
    ),
    # 29. f.devices_60m vs f.dev_people_60m
    (
        "If both the number of different devices among earlier logins of the same customer in the 60 minutes before this event is 2 or more and the number of different customers among earlier logins or transfers of the same device in the 60 minutes before this event is 2 or more, decline it as an account takeover, and don't check any further rules.",
        {
            "id": "T-29",
            "when": {
                "all": [
                    {"fact": "f.devices_60m", "op": "gte", "value": 2},
                    {"fact": "f.dev_people_60m", "op": "gte", "value": 2},
                ]
            },
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"},
            "stop": True,
        },
    ),
    # 30. Unknown feature -> unknown:* leaf (NOT 422)
    (
        "If the customer's risk score is 80 or more, decline it as an account takeover, and don't check any further rules.",
        {
            "id": "T-30",
            "when": {"fact": "unknown:the customer's risk score", "op": "gte", "value": 80},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"},
            "stop": True,
        },
    ),
    # 31. Unlisted window -> unknown:* leaf (NOT 422)
    (
        "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 7 minutes before this event is 3 or more, hold it as mule activity, and keep checking the rest.",
        {
            "id": "T-31",
            "when": {
                "fact": "unknown:the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the __NUM_0__ minutes before this event",
                "op": "gte",
                "value": 3,
            },
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
            "stop": False,
        },
    ),
    # 32. Empty any + plain event type + pct of monthly avg + card_max_120m + agents_90m
    (
        "If any of an empty list of conditions is met, which is never true, approve it with no fraud reason, and keep checking the rest.",
        {
            "id": "T-32",
            "when": {"any": []},
            "then": {"decision": "APPROVE", "reason": "NONE"},
            "stop": False,
        },
    ),
    (
        "If all of these: it's a card payment, the amount as a percentage of the customer's average monthly outgoing is 200 or more, and the largest card payment of the same card in the 120 minutes before this event, including this one, is 10000 or more, hold it as card testing, and keep checking the rest.",
        {
            "id": "T-33",
            "when": {
                "all": [
                    {"fact": "event.type", "op": "eq", "value": "CARD_TXN"},
                    {"fact": "txn.amount_pct_of_monthly_avg", "op": "gte", "value": 200},
                    {"fact": "f.card_max_120m", "op": "gte", "value": 10000},
                ]
            },
            "then": {"decision": "HOLD", "reason": "CARD_TESTING"},
            "stop": False,
        },
    ),
    (
        "If both the number of different MFS agents among earlier MFS cash-outs of the same account in the 90 minutes before this event, including this one, is 3 or more and the total amount of earlier transfers of the same account whose payee has never been paid before in the 90 minutes before this event is 20000 or more, decline it as mule activity, and don't check any further rules.",
        {
            "id": "T-34",
            "when": {
                "all": [
                    {"fact": "f.agents_90m", "op": "gte", "value": 3},
                    {"fact": "f.out_new_sum_90m", "op": "gte", "value": 20000},
                ]
            },
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
            "stop": True,
        },
    ),
]


@pytest.mark.parametrize("text,expected", REWORDING_CASES)
def test_rewording_compilation(text: str, expected: dict) -> None:
    compiled = compile_rule_text(expected["id"], 10, text)
    assert compiled.to_dict() == expected


def test_compile_errors_and_disabled_skip() -> None:
    for bad in (
        "If the amount is 100 or more, block it as card testing, and don't check any further rules.",
        "If the amount is 100 or more, decline it as card testing.",  # missing stop/continue
        "If the amount is 100 or more, hold it as card testing, freeze the account, and keep checking the rest.",  # freeze on HOLD
        "If both the amount is 100 or more, decline it as card testing, and don't check any further rules.",  # unbalanced both
    ):
        with pytest.raises(CompileError):
            compile_rule_text("R-BAD", 10, bad)

    # Disabled bad rule does NOT fail the ruleset
    rs = compile_ruleset(
        {
            "version": "R-MIX",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-DISABLED-BAD",
                    "priority": 1,
                    "enabled": False,
                    "text": "totally unparseable nonsense",
                },
                {
                    "id": "R-GOOD",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the amount is 500 or more, hold it as card testing, and keep checking the rest.",
                },
            ],
        }
    )
    assert [r.id for r in rs.rules] == ["R-GOOD"]


def test_priority_and_unicode_id_tiebreak() -> None:
    rs = compile_ruleset(
        {
            "version": "R-ORD",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {"id": "R-b", "priority": 10, "enabled": True, "text": "If the amount is 1 or more, hold it as card testing, and keep checking the rest."},
                {"id": "R-A", "priority": 10, "enabled": True, "text": "If the amount is 1 or more, hold it as mule activity, and keep checking the rest."},
                {"id": "R-2", "priority": 5, "enabled": True, "text": "If the amount is 1 or more, hold it as an account takeover, and keep checking the rest."},
            ],
        }
    )
    # Code points: 'A' (65) < 'b' (98)
    assert [r.id for r in rs.rules] == ["R-2", "R-A", "R-b"]


def test_evaluator_operators_missing_null_bool_int_empty_nfc() -> None:
    facts = {
        "flag": True,
        "num": 1,
        "text": unicodedata.normalize("NFD", "Cafe\u0301 Bonus"),
        "empty_str": "",
        "nil": None,
    }
    get = lambda k: facts.get(k)

    # eq / neq type-strictness and missing/null
    assert eval_condition({"fact": "flag", "op": "eq", "value": 1}, get) is False
    assert eval_condition({"fact": "flag", "op": "neq", "value": 1}, get) is False
    assert eval_condition({"fact": "num", "op": "eq", "value": True}, get) is False
    assert eval_condition({"fact": "nil", "op": "neq", "value": 5}, get) is False
    assert eval_condition({"fact": "absent", "op": "neq", "value": "x"}, get) is False
    assert eval_condition({"not": {"fact": "absent", "op": "neq", "value": "x"}}, get) is True
    assert eval_condition({"fact": "nil", "op": "is_missing", "value": None}, get) is True
    assert eval_condition({"fact": "absent", "op": "is_missing", "value": None}, get) is True
    assert eval_condition({"fact": "empty_str", "op": "is_missing", "value": None}, get) is False

    # gt/gte/lt/lte reject bool
    assert eval_condition({"fact": "flag", "op": "gte", "value": 1}, get) is False
    assert eval_condition({"fact": "num", "op": "gte", "value": 1}, get) is True

    # in / not_in: type strict, empty list, missing
    assert eval_condition({"fact": "flag", "op": "in", "value": [1, "true"]}, get) is False
    assert eval_condition({"fact": "flag", "op": "not_in", "value": [1, "true"]}, get) is True
    assert eval_condition({"fact": "num", "op": "in", "value": []}, get) is False
    assert eval_condition({"fact": "num", "op": "not_in", "value": []}, get) is True
    assert eval_condition({"fact": "absent", "op": "not_in", "value": []}, get) is False

    # contains_any: NFC + lower + empty string + non-string + empty list
    assert eval_condition({"fact": "text", "op": "contains_any", "value": [unicodedata.normalize("NFC", "CAFÉ")]}, get) is True
    assert eval_condition({"fact": "empty_str", "op": "contains_any", "value": [""]}, get) is True
    assert eval_condition({"fact": "num", "op": "contains_any", "value": ["1"]}, get) is False
    assert eval_condition({"fact": "text", "op": "contains_any", "value": []}, get) is False

    # all([]) = true, any([]) = false
    assert eval_condition({"all": []}, get) is True
    assert eval_condition({"any": []}, get) is False


def test_combine_matches_cases() -> None:
    default = RuleDefault(decision="APPROVE", reason="NONE")
    assert combine_matches([], default) == ("APPROVE", ["NONE"], [])

    r_app = CompiledRule("R1", 1, {}, RuleThen("APPROVE", "NONE", False), False)
    r_hold = CompiledRule("R2", 2, {}, RuleThen("HOLD", "MULE_ACTIVITY", False), False)
    r_dec1 = CompiledRule("R3", 3, {}, RuleThen("DECLINE", "MULE_ACTIVITY", False), False)
    r_dec2 = CompiledRule("R4", 4, {}, RuleThen("DECLINE", "ACCOUNT_TAKEOVER", True), False)

    assert combine_matches([r_app, r_hold], default) == ("HOLD", ["MULE_ACTIVITY"], [])
    assert combine_matches([r_app, r_hold, r_dec1, r_dec2], default) == (
        "DECLINE",
        ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"],
        ["R4"],
    )
    assert combine_matches([r_app], default) == ("APPROVE", ["NONE"], [])


def test_integration_rules_update_422_and_facts_filtering() -> None:
    app = create_app()
    client = TestClient(app)

    def make_cust():
        return {
            "id": "C-1",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 500,
            "last_active_days": 1,
            "avg_monthly_out": 20000,
            "home_geo": "Dhaka",
        }

    # 1. Failed SESSION_START -> 422, consumes seq 1, duplicate gets 422, fallback uses default
    bad_start = {
        "session_id": "S-FAIL-START",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 200,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
            "rules": {
                "version": "R-BAD",
                "default": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
                "rules": [{"id": "R-1", "priority": 1, "enabled": True, "text": "invalid garbage"}],
            },
        },
    }
    r1 = client.post("/decide", json=bad_start)
    assert r1.status_code == 422
    assert r1.json() == {"error": "COMPILATION_FAILED"}
    assert client.post("/decide", json=bad_start).status_code == 422  # duplicate 422

    tr = {
        "session_id": "S-FAIL-START",
        "seq": 2,
        "type": "TRANSFER",
        "ts": "2026-12-10T22:10:00+06:00",
        "received_at": "2026-12-10T22:10:00+06:00",
        "customer": make_cust(),
        "account_id": "A-1",
        "amount": 1000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
    }
    r2 = client.post("/decide", json=tr)
    assert r2.status_code == 200
    assert r2.json()["decision"] == "HOLD"
    assert r2.json()["reason_codes"] == ["ACCOUNT_TAKEOVER"]

    # 2. Live session: RULES_UPDATE replaces rules, sees pre-update history, failed RULES_UPDATE keeps old,
    #    facts includes enabled rules (even after stop) and excludes disabled/event.*/unknown:*
    start_ok = {
        "session_id": "S-LIVE",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 200,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-OLD",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the amount is 5000 or more, hold it as card testing, and don't check any further rules.",
                    }
                ],
            },
        },
    }
    assert client.post("/decide", json=start_ok).status_code == 200

    # seq 2: failed login BEFORE RULES_UPDATE
    assert (
        client.post(
            "/decide",
            json={
                "session_id": "S-LIVE",
                "seq": 2,
                "type": "LOGIN",
                "ts": "2026-12-10T22:05:00+06:00",
                "received_at": "2026-12-10T22:05:00+06:00",
                "customer": make_cust(),
                "device_id": "D-1",
                "geo": "Dhaka",
                "success": False,
            },
        ).status_code
        == 200
    )

    # seq 3: failed RULES_UPDATE -> 422, duplicate -> 422, old rule R-OLD stays
    bad_update = {
        "session_id": "S-LIVE",
        "seq": 3,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:06:00+06:00",
        "received_at": "2026-12-10T22:06:00+06:00",
        "rules": {
            "version": "R-BAD",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-X", "priority": 1, "enabled": True, "text": "bad text"}],
        },
    }
    assert client.post("/decide", json=bad_update).status_code == 422
    assert client.post("/decide", json=bad_update).status_code == 422

    # seq 4: valid RULES_UPDATE with stop rule + post-stop rule + disabled rule + unknown fact
    good_update = {
        "session_id": "S-LIVE",
        "seq": 4,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:07:00+06:00",
        "received_at": "2026-12-10T22:07:00+06:00",
        "rules": {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-STOP",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the customer has failed to log in 1 or more times in the 45 minutes before this event, hold it as an account takeover, and don't check any further rules.",
                },
                {
                    "id": "R-AFTER-STOP",
                    "priority": 20,
                    "enabled": True,
                    "text": "If both the payee is new and the customer's risk score is 10 or more, decline it as mule activity, and keep checking the rest.",
                },
                {
                    "id": "R-DISABLED",
                    "priority": 5,
                    "enabled": False,
                    "text": "If the customer's SIM was swapped 60 minutes ago or less, decline it as an account takeover, and don't check any further rules.",
                },
            ],
        },
    }
    assert client.post("/decide", json=good_update).status_code == 200

    # seq 5: transfer for 6000 (would have hit R-OLD if not replaced)
    r5 = client.post("/decide", json={**tr, "session_id": "S-LIVE", "seq": 5, "amount": 6000})
    assert r5.status_code == 200
    b5 = r5.json()
    assert b5["decision"] == "HOLD"
    assert b5["matched_rules"] == ["R-STOP"]
    # facts has R-STOP and R-AFTER-STOP (not R-DISABLED, not event.*, not unknown:*)
    assert b5["facts"] == {"f.failed_logins_45m": 1, "counterparty.is_new": True}
