# Night Watch — Requirements & Implementation Plan

> Authoritative sources: `problem_set/Night_Watch_Problem_Statement.pdf` (**PS**), `problem_set/Night_Watch_Rule_Language.pdf` (**RL**), and `problem_set/Night_Watch_Night_0.json` (**Night 0**).

---

## A. Challenge Summary

Night Watch is a real-time, stateful banking fraud-rule engine exposed over HTTP (`GET /health` and `POST /decide`) that processes simulated banking nights concurrently, each isolated by `session_id`. Events within a night have strictly ordered sequence numbers (`seq = 1..N`) but may arrive concurrently, out of order, duplicated, or dropped, requiring per-session buffering, gap timeouts, and idempotent response caching. Each `SESSION_START` and `RULES_UPDATE` delivers a complete ruleset written in constrained natural English (`text`) that must be deterministically compiled into exact conditions, outcomes, and stop flags using the published keyword table. Money events pass through a strict 7-step banking pipeline that tracks per-account available balances, hourly Dhaka-clock analyst `HOLD` capacity, permanent account freezes, and `ANALYST_VERDICT` resolutions. The service is scored across 100 marks (facts/features, rule engine, concurrency, out-of-order handling, Taka saved, ledger, idempotency, validation, and isolation) plus Taka saved as tiebreaker.

---

## B. Requirements Checklist

### 1. API / HTTP
- [ ] Expose `GET /health` returning HTTP `200` with JSON `{"status": "ok"}` (PS §5).
- [ ] Expose `POST /decide` accepting one JSON event object and returning one JSON response object synchronously (PS §2, §5).
- [ ] All event types use `POST /decide`; `event.type` selects behaviour (PS §5).
- [ ] Ignore unknown extra fields on any incoming event (PS §7.2) and note grader ignores extra fields on responses (PS §8.2).
- [ ] No callbacks, polling endpoints, or frontend required (PS §2).

### 2. Validation Errors (`400`, `409`, `422`)
Error body format is always `{"error": "<CODE>"}` (PS §8.4). Each invalid test event has exactly one problem (PS §8.4).

| Status | Code | Exact Condition | State / `seq` Effect | Spec Citation |
|---|---|---|---|---|
| `400` | `MALFORMED_JSON` | Request body is not valid JSON, or top-level JSON value is not a JSON object (`dict`). | No state change; does not consume `seq`. | PS §8.4 |
| `400` | `MISSING_FIELD` | A required envelope or event-type field (or required nested field like `customer.*`, `counterparty.*`, `beneficiary.*`, `merchant.*`, `config.*`, `rules.*`) is absent or `null`. Exceptions: `memo` may be absent or `null` (PS §7.3); `counterparty.first_seen` may be `null` (key itself is required, PS §7.6). | No state change; does not consume `seq`. | PS §7.3, §7.6, §8.4 |
| `400` | `INVALID_FIELD` | Wrong JSON type (strict: booleans are not ints; strings are not ints) or impossible value: non-integer or non-positive (`<= 0`) `amount`; negative `balance`, `avg_monthly_out`, `account_age_days`, `last_active_days`, `hold_capacity_per_hour`, `gap_timeout_ms`; non-positive `seq` (`< 1`); unknown enum (`rail`, `entry_mode`, `verdict`, `customer.segment`, `customer.age_band`, `default.decision`, `default.reason`); malformed timestamp (must be `YYYY-MM-DDTHH:MM:SS+06:00`, valid calendar date/time) or malformed `counterparty.first_seen` date (`YYYY-MM-DD`); non-string `memo` when present and non-null. | No state change; does not consume `seq`. | PS §7.2, §7.4–7.7, §8.4 |
| `400` | `UNKNOWN_TYPE` | `type` is not one of the 15 defined event types. | No state change; does not consume `seq`. | PS §7.3, §8.4 |
| `400` | `UNKNOWN_SESSION` | `type != "SESSION_START"` and `session_id` has not had a `SESSION_START`. | No state change; does not consume `seq`. | PS §8.4 |
| `400` | `UNKNOWN_ACCOUNT` | A money event's `account_id`, or `counterparty.account_id` on an `INTERNAL` transfer, is not in `config.accounts`. | No state change; does not consume `seq`. | PS §7.4, §8.4 |
| `409` | `PAYLOAD_MISMATCH` | An already-processed (cached) or currently-buffered `seq` arrives with a different payload. | Returns `409`; does not alter stored response or state. | PS §8.4 |
| `409` | `STALE_SEQ` | Event arrives for a `seq` that the night has already moved past without processing (given up on gap timeout). | No state change. | PS §6.2, §8.4 |
| `422` | `COMPILATION_FAILED` | English ruleset in a valid `SESSION_START` or `RULES_UPDATE` could not be compiled. | **Consumes `seq`**: duplicate gets `422`. Failed `SESSION_START` creates the night with `config` & `accounts` and no rules (default applies); failed `RULES_UPDATE` keeps previous ruleset. | PS §5.1, §8.4; RL §1.8 |

### 3. Event Types & Required Fields
All events carry the envelope: `session_id` (string), `seq` (int >= 1), `type` (string), `ts` (`YYYY-MM-DDTHH:MM:SS+06:00`), `received_at` (`YYYY-MM-DDTHH:MM:SS+06:00`, never used by rules or pipeline) (PS §7.1–7.2).

- **Session lifecycle**:
  - `SESSION_START`: `config` (`night_start`, `night_end`, `hold_capacity_per_hour`, `gap_timeout_ms`, `accounts: [{account_id, customer_id, balance}]`, `rules`) (PS §7.3, §7.7). Always `seq = 1`, sent alone before any other event (PS §6).
  - `SESSION_END`: no extra fields (PS §7.3). Always `seq = N` (PS §6).
  - `RULES_UPDATE`: `rules` (complete replacement ruleset) (PS §7.3; RL §1).
- **Non-money behavioral / admin events** (all return plain `ACK`):
  - `LOGIN`: `customer`, `device_id`, `geo`, `success` (bool) (PS §7.3–7.5).
  - `DEVICE_CHANGE`: `customer`, `old_device_id`, `new_device_id` (PS §7.3–7.5).
  - `SIM_SWAP`: `customer` (PS §7.3, §7.5).
  - `PASSWORD_RESET`: `customer`, `device_id`, `method` (PS §7.3–7.5).
  - `BENEFICIARY_ADD`: `customer`, `beneficiary` (`account_id`, `bank`, `name`) (PS §7.3, §7.5–7.6).
  - `ANALYST_VERDICT`: `ref_seq` (int), `verdict` (`FRAUD` | `LEGIT`) (PS §7.3–7.4). Note: no `customer` block.
- **Money-in events** (credit `account_id`, always `APPROVE` with `["NONE"]`, no rules):
  - `SALARY_CREDIT`: `customer`, `account_id`, `amount`, `source` (PS §7.3–7.5, §10.1).
  - `REMITTANCE_IN`: `customer`, `account_id`, `amount`, `source_country` (PS §7.3–7.5, §10.1).
- **Money-out events** (go through steps 2–7 of pipeline):
  - `TRANSFER`: `customer`, `account_id`, `amount`, `rail` (`NPSB`|`BEFTN`|`RTGS`|`INTERNAL`), `device_id`, `geo`, `counterparty` (`account_id`, `bank`, `name`, `first_seen`), `memo` (optional/nullable) (PS §7.3–7.6, §10.1).
  - `MFS_CASHOUT`: `customer`, `account_id`, `amount`, `agent_id`, `geo`, `memo` (optional/nullable) (PS §7.3–7.5, §10.1).
  - `CARD_TXN`: `customer`, `account_id`, `amount`, `card_id`, `merchant` (`id`, `category`, `country`), `entry_mode` (`ONLINE`|`POS`) (PS §7.3–7.6, §10.1).
  - `BILL_PAY`: `customer`, `account_id`, `amount`, `biller_category` (PS §7.3–7.5, §10.1).

`customer` block (PS §7.5): `id`, `segment` (`STUDENT`|`SALARIED`|`BUSINESS`|`ELDERLY`|`EXPAT_FAMILY`|`GENERAL`), `age_band` (`18-25`|`26-35`|`36-45`|`46-59`|`60+`), `account_age_days` (int), `last_active_days` (int), `avg_monthly_out` (int >= 0), `home_geo` (string). Customer profile never changes within a night; each customer owns one account (PS §7.5).

### 4. Ordering, Duplicates & Stale
- [ ] Events must be processed in strict `seq` order (`1, 2, 3, ...`) per session (PS §2, §6, §7.2).
- [ ] Out-of-order future events (`seq > next_seq`) wait in a per-session buffer until the gap fills or `config.gap_timeout_ms` (1500 ms) expires (PS §2, §6.2, §7.7).
- [ ] On gap timeout, give up the missing `seq`(s), advance `next_seq`, and drain any contiguous buffered events (PS §6.2, §8.4; RL §1.6).
- [ ] Given-up `seq`s are never added to history; late arrival returns `409 STALE_SEQ` (PS §6.2, §8.4; RL §1.6).
- [ ] Duplicate delivery (same `seq`, same payload) returns the exact response produced the first time (status + body), even if rules changed since (PS §6; RL §1.8).
- [ ] Duplicate `seq` with different payload returns `409 PAYLOAD_MISMATCH` (PS §8.4).
- [ ] `400` errors return immediately without buffering, changing state, or consuming `seq` (PS §8.4).
- [ ] `422` errors consume `seq` and are cached for duplicate/mismatch checks (PS §8.4; RL §1.8).

### 5. Money Pipeline (PS §10.2 steps 1–7)
Non-money events skip steps 1–7 and return plain `ACK` (PS §8.2, §10.2). Valid new money events run in order:
1. **Money coming in** (`SALARY_CREDIT`, `REMITTANCE_IN`): Credit `amount` to `account_id` (even if frozen, PS §10.1, §10.5); respond `APPROVE`, `reason_codes: ["NONE"]`, `matched_rules: []`, `actions: []`, `balance_after`, `explanation`; no rules evaluated, omit `facts` (PS §8.2, §10.2 step 1).
2. **Frozen account**: If `account_id` is frozen: respond `DECLINE`, `reason_codes: ["ACCOUNT_FROZEN"]`, `matched_rules: []`, `actions: []`, `balance_after`, `explanation`; omit `facts`; store under `seq` (PS §10.2 step 2 & endnote).
3. **Funds**: If available balance of `account_id` `< amount`: respond `DECLINE`, `reason_codes: ["INSUFFICIENT_FUNDS"]`, `matched_rules: []`, `actions: []`, `balance_after`, `explanation`; omit `facts`; store under `seq` (PS §10.2 step 3 & endnote).
4. **Rule engine**: Evaluate live ruleset (RL §1); produce `decision`, `reason_codes`, `matched_rules`, `facts`, and whether any matched `DECLINE` rule had `freeze: true` (PS §10.2 step 4; §8.2).
5. **Hold capacity**: If decision is `HOLD` and Dhaka-hour capacity is already used up: decision becomes `APPROVE`, `reason_codes` becomes `["HOLD_CAPACITY_EXCEEDED"]`; `matched_rules` does **not** change (PS §10.2 step 5).
6. **Freeze**: If final decision is `DECLINE` and any matched `DECLINE` rule has `freeze: true`: `actions = [{"type": "FREEZE", "account_id": <account_id>}]` and mark `account_id` frozen for the rest of the night; otherwise `actions = []` (PS §10.2 step 6, §10.5).
7. **Apply and store**:
   - `APPROVE`: debit `amount` from `account_id`; if `TRANSFER` with `rail == "INTERNAL"`, immediately credit `amount` to `counterparty.account_id` (even if receiver is frozen) (PS §10.1, §10.2 step 7).
   - `HOLD`: reserve `amount` (reduces `account_id` available balance); consume 1 unit of hold capacity for event's Dhaka hour; on `INTERNAL`, do **not** credit receiver yet (PS §10.1, §10.2 step 7, §10.3).
   - `DECLINE`: no balance change (PS §10.1, §10.2 step 7).
   - Set `balance_after` (available balance of `account_id` after this event), `explanation`, and store response under `seq` (PS §8.2, §10.2 step 7).

### 6. Holds and Capacity
- [ ] Analysts can take at most `config.hold_capacity_per_hour` holds in each Dhaka-clock hour (`ts` converted to `+06:00`, keyed by `(date, hour)`) in which the held events happened (PS §10.3).
- [ ] Only final `HOLD`s consume capacity; a `HOLD` converted to `APPROVE` at step 5 does not (PS §10.3).
- [ ] Capacity never returns during that hour, even after `ANALYST_VERDICT` resolves a hold (PS §10.3).

### 7. Analyst Verdicts (`ANALYST_VERDICT`)
- [ ] Targets earlier event `ref_seq` (PS §7.4, §10.4).
- [ ] If stored decision for `ref_seq` was `HOLD` and hold is still open:
  - `FRAUD`: release reserved `amount` back to sender `account_id` available balance (PS §10.4).
  - `LEGIT`: capture reservation as final debit; if `ref_seq` was an `INTERNAL` transfer, credit `counterparty.account_id` (PS §10.1, §10.4).
- [ ] In every other case (not a `HOLD`, already resolved, never processed, given up, still in future, or not a money event): no money effect (PS §10.4).
- [ ] **Payee fraud flag**: A `FRAUD` verdict on a `TRANSFER` marks `counterparty.account_id` as a confirmed fraudster regardless of what decision (`APPROVE`, `HOLD`, `DECLINE`) was given to that transfer; `counterparty.confirmed_fraud` is `true` for every subsequent `TRANSFER` to that payee (PS §10.4). Repeated verdicts change nothing more (PS §10.4).

### 8. Freeze
- [ ] Freezing sets permanent frozen status on `account_id` for the rest of the night; cannot be undone (PS §10.5).
- [ ] Later money-out events from frozen `account_id` are declined at step 2 with `["ACCOUNT_FROZEN"]` (PS §10.2, §10.5).
- [ ] Money coming in (`SALARY_CREDIT`, `REMITTANCE_IN`, or `INTERNAL` transfer credit) is not affected (PS §10.1, §10.5).

### 9. Session Isolation
- [ ] Every night has its own `session_id`; balances, holds, freezes, confirmed fraud payees, rulesets, event history, `next_seq`, buffer, and response cache are 100% isolated per `session_id` (PS §2, §6, §7.2).
- [ ] Multiple nights run concurrently (PS §6). Per-session `asyncio.Lock` prevents cross-request race conditions within a session without blocking other sessions.

### 10. Rule Language
- [ ] **Structure**: Ruleset has `version`, `default: {decision, reason}`, `rules: [{id, priority, enabled, text}]` (RL §1.1–1.2).
- [ ] **Enabled / Priority / Tie-break**: Skip rules with `enabled == false`. Evaluate enabled rules by ascending `priority` (lower integer first); tie-break by `id` in ascending Unicode code-point order (RL §1.2).
- [ ] **Stop**: If a matched rule has `stop == true`, stop evaluating further rules; if it didn't match, `stop` has no effect (RL §1.2).
- [ ] **Conditions**: `{fact, op, value}`, `{all: [...]}`, `{any: [...]}`, `{not: c}`. Empty `all` is `true`; empty `any` is `false`. Nesting at most 5 levels (RL §1.1, §1.3).
- [ ] **Operators** (RL §1.4):
  - `eq` / `neq`: exact JSON type match + value equality (strings case-sensitive, no trimming).
  - `gt` / `gte` / `lt` / `lte`: numeric comparison; fact must be an integer (not bool); arbitrary precision (>32-bit supported).
  - `in` / `not_in`: fact equals one/none of array elements (type-strict: bool != int); empty array -> `in` is `false`, `not_in` is `true` (when fact is present).
  - `contains_any`: fact must be a string; Unicode NFC normalize + `.lower()` both sides; `true` if fact contains at least one element as substring; empty array -> `false`; `""` element matches any present string.
  - `is_missing`: `true` iff fact is missing or `null`; ignores `value`.
- [ ] **Missing & Type Mismatch Rule**: For every operator EXCEPT `is_missing`, leaf evaluates to `false` if fact is missing, `null`, or wrong type (including `neq` and `not_in`!). Surrounding `not` flips that `false` to `true`. Any keyword not in §2 table is treated as missing (RL §1.4–1.6).
- [ ] **`RULES_UPDATE`**: Complete replacement ruleset for subsequent events (RL §1). Features read by new rules still see all earlier processed history from the same night (RL §1.6 item 2).
- [ ] **Spoken English Conventions**: Deterministic parser follows RL §1.7 (exact digit numbers, quoted open-text values, plain enum phrases, boundary phrases, boolean/null/typed mismatch markers, list/empty-list phrasings, grouping keywords, outcome words).

### 11. Built-in Facts (RL §1.5, §2)
1. `account.balance` (int): Available balance of `account_id` just before this event. Money-out events only.
2. `txn.hour` (int): Dhaka clock hour `0..23` of `event.ts`. Money-out events only.
3. `txn.geo_is_home` (bool): `event.geo == event.customer.home_geo` (exact string equality). Money-out events carrying `geo` (`TRANSFER`, `MFS_CASHOUT`); missing on others (`CARD_TXN`, `BILL_PAY`, non-money).
4. `txn.amount_pct_of_monthly_avg` (int): `floor(amount * 100 / max(1, avg_monthly_out))`. Money-out events only.
5. `counterparty.is_new` (bool): `counterparty.first_seen is null`. `TRANSFER` only; missing on all other events.
6. `counterparty.first_seen_days` (int): Calendar days in Dhaka between `counterparty.first_seen` date and `event.ts` Dhaka date. Missing if `first_seen is null`. `TRANSFER` only.
7. `counterparty.confirmed_fraud` (bool): `true` if analysts gave `FRAUD` verdict on any earlier `TRANSFER` to `counterparty.account_id`, else `false`. `TRANSFER` only.
8. `counterparty.mins_since_beneficiary_add` (int): Full minutes (`floor((event.ts - ben_add.ts) / 60s)`) since same `customer.id` last added `beneficiary.account_id == counterparty.account_id`. Missing if never. `TRANSFER` only.

### 12. Features (`f.*`) General Rules (RL §1.6)
- [ ] History = every valid, non-duplicate event already processed in this night in `seq` order (excluding lost, invalid `400`, `422`, and duplicate requests).
- [ ] Window `[t - W, t]` includes **both endpoints** (`t - W <= past.ts <= t`).
- [ ] Minutes "since" are whole minutes, rounded down (`int((t - past.ts).total_seconds()) // 60`).
- [ ] Key matching: If the current event lacks the feature's key field (or it is `null`), the feature is **missing** (`null` in `facts`). Past events lacking the key never count.
- [ ] Distinct value counting notes "values of different types differ".
- [ ] Features are only computed for events reaching step 4 (rule engine).
- [ ] Full inventory of all 49 expanded `f.*` keywords: see Section C.

### 13. Response Schema & `facts` Rules (PS §8.1–8.2)
- [ ] Non-money events (`SESSION_START`, `SESSION_END`, `RULES_UPDATE`, `LOGIN`, `DEVICE_CHANGE`, `SIM_SWAP`, `PASSWORD_RESET`, `BENEFICIARY_ADD`, `ANALYST_VERDICT`):
  `{"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}` (omit `balance_after`, `facts`, `explanation`).
- [ ] Money events (`SALARY_CREDIT`, `REMITTANCE_IN`, `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`):
  Include `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after` (int), `explanation` (string).
- [ ] `facts` object: Included on every response that reached step 4 (the rule engine). Must contain the computed value (or `null` if missing) of **every `f.*` feature and every built-in fact** read by any **enabled** rule of the live ruleset. Do **not** include `event.*` fields, disabled rules' facts, or features not read by any enabled rule. Unknown keywords (not in §2 table) may be `null` or omitted. Responses that did not reach step 4 (steps 1, 2, 3) omit `facts` or send `{}`.

### 14. Timing & Reliability Limits (PS §6.2, §12)
- [ ] `GET /health` returns `200` within **90 s** of first call.
- [ ] Every `POST /decide` answered within **8 s** (including buffered OOO events waiting on a 1500 ms gap timeout).
- [ ] `gap_timeout_ms` = **1500 ms**; OOO wave stagger <= **100 ms**; late copy of dropped event arrives >= **4 s** after slot given up.
- [ ] Burst load: up to ~30 concurrent requests across multiple concurrent nights.
- [ ] 48-hour continuous uptime during evaluation window.

---

## C. Feature Table (All 49 Expanded `f.*` Keywords)

> Every row matches **Rule Language §2** (pp. 11–15). In all windowed features below, the window is `[t - W, t]` (both endpoints included).

| Keyword | Event Types Counted | Key | Window (min) | Filter / Aggregation | Current Event Counts? | When Nothing Qualifies |
|---|---|---|---|---|---|---|
| `f.agents_90m` | `MFS_CASHOUT` | `account_id` | 90 | Count distinct `event.agent_id` (type-strict) | **Yes** | `0` |
| `f.bills_20m` | `BILL_PAY` | `account_id` | 20 | Count events | No | `0` |
| `f.card_30m` | `CARD_TXN` | `card_id` | 30 | Count events | No | `0` |
| `f.card_cnt_5m` | `CARD_TXN` | `card_id` | 5 | Count events | No | `0` |
| `f.card_count_10m` | `CARD_TXN` | `card_id` | 10 | Count events | No | `0` |
| `f.card_max_120m` | `CARD_TXN` | `card_id` | 120 | Max `event.amount` | **Yes** | `missing` |
| `f.card_max_30m` | `CARD_TXN` | `card_id` | 30 | Max `event.amount` | No | `missing` |
| `f.card_txn_15m` | `CARD_TXN` | `card_id` | 15 | Count events | No | `0` |
| `f.cash_count_60m` | `MFS_CASHOUT` | `customer.id` | 60 | Count events | No | `0` |
| `f.cash_max_45m` | `MFS_CASHOUT` | `account_id` | 45 | Max `event.amount` | No | `missing` |
| `f.cashouts_10m` | `MFS_CASHOUT` | `account_id` | 10 | Count events | No | `0` |
| `f.cp_senders_30m` | `TRANSFER` | `counterparty.account_id` | 30 | Count distinct `event.account_id` (type-strict) | **Yes** | `0` |
| `f.cust_amt_60m` | `TRANSFER`, `LOGIN` | `customer.id` | 60 | Sum `event.amount` (skip events without `amount`) | No | `0` |
| `f.dev_big_60m` | `TRANSFER`, `MFS_CASHOUT` | `device_id` | 60 | Count where `event.amount >= 10000` | No | `0` |
| `f.dev_fail_30m` | `LOGIN` | `device_id` | 30 | Count where `event.success == false` | No | `0` |
| `f.dev_people_60m` | `LOGIN`, `TRANSFER` | `device_id` | 60 | Count distinct `event.customer.id` (type-strict) | No | `0` |
| `f.devices_60m` | `LOGIN` | `customer.id` | 60 | Count distinct `event.device_id` (type-strict) | No | `0` |
| `f.failed_25m` | `LOGIN` | `customer.id` | 25 | Count where `event.success == false` | No | `0` |
| `f.failed_logins_20m` | `LOGIN` | `customer.id` | 20 | Count where `event.success == false` | No | `0` |
| `f.failed_logins_30m` | `LOGIN` | `customer.id` | 30 | Count where `event.success == false` | No | `0` |
| `f.failed_logins_45m` | `LOGIN` | `customer.id` | 45 | Count where `event.success == false` | No | `0` |
| `f.failed_logins_60m` | `LOGIN` | `customer.id` | 60 | Count where `event.success == false` | No | `0` |
| `f.last_memo` | `TRANSFER` | `account_id` | None | `event.memo` of latest earlier `TRANSFER` | No | `missing` (also if that event has no `memo`) |
| `f.last_out_memo` | `TRANSFER`, `MFS_CASHOUT` | `account_id` | None | `event.memo` of latest earlier event | No | `missing` (also if that event has no `memo`) |
| `f.last_reset_method` | `PASSWORD_RESET` | `customer.id` | None | `event.method` of latest earlier event | No | `missing` (also if no `method`) |
| `f.mins_since_device_change` | `DEVICE_CHANGE` | `customer.id` | None | Floor whole minutes since latest earlier event | No | `missing` |
| `f.mins_since_fail` | `LOGIN` | `customer.id` | None | Floor whole minutes since latest where `success == false` | No | `missing` |
| `f.mins_since_login` | `LOGIN` | `customer.id` | None | Floor whole minutes since latest where `success == true` | No | `missing` |
| `f.mins_since_out` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | None | Floor whole minutes since latest earlier event | No | `missing` |
| `f.mins_since_reset` | `PASSWORD_RESET` | `customer.id` | None | Floor whole minutes since latest earlier event | No | `missing` |
| `f.mins_since_sim_swap` | `SIM_SWAP` | `customer.id` | None | Floor whole minutes since latest earlier event | No | `missing` |
| `f.new_device` | `DEVICE_CHANGE` | `customer.id` | None | `event.new_device_id` of latest earlier event | No | `missing` (also if no `new_device_id`) |
| `f.out_cnt_60m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 60 | Count events | No | `0` |
| `f.out_count_10m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 10 | Count events | No | `0` |
| `f.out_count_15m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 15 | Count events | No | `0` |
| `f.out_count_20m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 20 | Count events | No | `0` |
| `f.out_count_25m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 25 | Count events | No | `0` |
| `f.out_count_30m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 30 | Count events | No | `0` |
| `f.out_new_sum_90m` | `TRANSFER` | `account_id` | 90 | Sum `event.amount` where `counterparty.first_seen` missing/null | No | `0` |
| `f.out_sum_30m_inc` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 30 | Sum `event.amount` (skip without `amount`) | **Yes** | `0` |
| `f.out_sum_15m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 15 | Sum `event.amount` (skip without `amount`) | No | `0` |
| `f.out_sum_30m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 30 | Sum `event.amount` (skip without `amount`) | No | `0` |
| `f.out_sum_60m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 60 | Sum `event.amount` (skip without `amount`) | No | `0` |
| `f.out_sum_90m` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | 90 | Sum `event.amount` (skip without `amount`) | No | `0` |
| `f.payers_60m` | `TRANSFER` | `counterparty.account_id` | 60 | Count distinct `event.account_id` (type-strict) | No | `0` |
| `f.senders_15m` | `TRANSFER` | `counterparty.account_id` | 15 | Count distinct `event.account_id` (type-strict) | **Yes** | `0` |
| `f.senders_to_cp_60m` | `TRANSFER` | `counterparty.account_id` | 60 | Count distinct `event.account_id` (type-strict) | **Yes** | `0` |
| `f.small_card_10m` | `CARD_TXN` | `card_id` | 10 | Count where `event.amount <= 100` | No | `0` |
| `f.tr_max_60m` | `TRANSFER` | `account_id` | 60 | Max `event.amount` | No | `missing` |

### Look-Alike Features Flagged (High Risk of Confusion)
1. **Outgoing payment counts**: `f.out_cnt_60m` (60m) vs `f.out_count_{N}m` (`N` in `{10,15,20,25,30}` — note `60m` uses `_cnt_`, not `_count_`).
2. **Outgoing sums (exclusive vs inclusive)**: `f.out_sum_30m` (current event does **not** count) vs `f.out_sum_30m_inc` (current event **does** count) vs `f.out_new_sum_90m` (`TRANSFER` only with `first_seen` null, vs `f.out_sum_90m` which is all 4 outgoing types).
3. **Payee distinct senders (windows & inclusivity)**:
   - `f.senders_15m` (15m, **includes** current)
   - `f.cp_senders_30m` (30m, **includes** current)
   - `f.payers_60m` (60m, **excludes** current!)
   - `f.senders_to_cp_60m` (60m, **includes** current!)
4. **Card counts & maxes (naming variations & inclusivity)**:
   - Counts (all exclude current): `f.card_cnt_5m` (5m), `f.card_count_10m` (10m), `f.card_txn_15m` (15m), `f.card_30m` (30m), `f.small_card_10m` (10m, `amount <= 100`).
   - Maxes: `f.card_max_30m` (**excludes** current) vs `f.card_max_120m` (**includes** current!).
5. **MFS cash-outs (customer-keyed vs account-keyed)**:
   - `f.cash_count_60m` is keyed by **`customer.id`**, whereas `f.cashouts_10m`, `f.cash_max_45m`, and `f.agents_90m` (includes current) are keyed by **`account_id`**!
6. **Failed login counters (naming & key)**:
   - `f.failed_25m` vs `f.failed_logins_{20,30,45,60}m` (all keyed by `customer.id`) vs `f.dev_fail_30m` (keyed by **`device_id`**!).
7. **Device-keyed multi-type features**:
   - `f.dev_people_60m` (`LOGIN`, `TRANSFER`, key `device_id`, counts distinct `customer.id`) vs `f.devices_60m` (`LOGIN` only, key `customer.id`, counts distinct `device_id`).
   - `f.dev_big_60m` (`TRANSFER`, `MFS_CASHOUT`, key `device_id`, `amount >= 10000`) — note `CARD_TXN` and `BILL_PAY` are NOT counted even if they carry `amount`.
8. **Last memo / mins-since pairs**:
   - `f.last_memo` (`TRANSFER` only) vs `f.last_out_memo` (`TRANSFER` + `MFS_CASHOUT`).
   - `f.mins_since_fail` (`success == false`) vs `f.mins_since_login` (`success == true`).
9. **Mixed-type sum**: `f.cust_amt_60m` explicitly lists `(TRANSFER, LOGIN)` and skips events without `event.amount` (`LOGIN` has no `amount`). Do not confuse with account-keyed `f.out_sum_60m`.

---

## D. Traps List

1. **Strict JSON types & Python `bool` trap**: In Python, `isinstance(True, int)` is `True` and `True == 1`, `False == 0`. Spec states booleans are NOT numbers (RL §1.4). Reject booleans in integer fields (`400 INVALID_FIELD`), treat `bool` vs `int` as unequal in `eq`/`neq`/`in`/`not_in` and distinct-value sets, and fail numeric comparisons (`gt`/`gte`/`lt`/`lte`) on booleans.
2. **Type-strict distinct counts & payload equality**: In Python, `{1, True}` collapses to 1 item, and `{"a": 1} == {"a": True}` is `True`. Wrap values with `(type_tag, val)` in distinct counters (`f.agents_90m`, `f.cp_senders_30m`, etc.) and payload comparison for `PAYLOAD_MISMATCH`.
3. **Missing/`null` vs empty string `""`**: Absent or `null` is `missing`; `""` is **present** (RL §1.5). `contains_any` with `""` matches any present string, including `""` (RL §1.4).
4. **Missing/type-mismatch makes `neq` and `not_in` `false`**: Every operator except `is_missing` returns `false` on missing, `null`, or wrong type — including `neq` and `not_in` (RL §1.4). Only an enclosing `not` flips that `false` to `true`.
5. **Missing key on current event makes `f.*` `missing` (NOT `0`)**: Even for count/sum features whose fallback is `0`, if the current event has no value at the feature's key (e.g., `f.card_cnt_5m` evaluated on a `BILL_PAY`), the feature value is `missing` (`null` in `facts`) (RL §1.6 item 3).
6. **Window endpoints & minutes floor**: Window `[t - W, t]` includes **both endpoints** (`t - W <= ts <= t`). Minutes "since" are whole minutes rounded down (`// 60`).
7. **Dhaka time (`+06:00`) everywhere**: `txn.hour`, `counterparty.first_seen_days` (calendar days in Dhaka), and `hold_capacity_per_hour` buckets use Dhaka time (`UTC+06:00`) based on `ts` — never `received_at` and never server local time (PS §7.2, §10.3; RL §1.5, §2).
8. **`400` vs `422` `seq` consumption**: `400` changes nothing and does **not** consume `seq` (a valid event with that `seq` may arrive later). `422` **does** consume `seq`, caches `422` for duplicates, and creates/preserves session state (PS §8.4; RL §1.8).
9. **Duplicate caching across `RULES_UPDATE`**: A duplicate returns the exact first response (status + body) even if a `RULES_UPDATE` replaced the ruleset afterwards (PS §6).
10. **HOLD capacity never returns & step 5 override**: Capacity is per Dhaka hour of event `ts`, only final `HOLD`s consume it, resolved holds (`ANALYST_VERDICT`) do **not** free capacity, and step 5 (`HOLD_CAPACITY_EXCEEDED`) flips `decision` to `APPROVE` and `reason_codes` to `["HOLD_CAPACITY_EXCEEDED"]` while preserving `matched_rules` and `facts` (PS §10.2–10.3).
11. **`ANALYST_VERDICT` `FRAUD` sets payee fraudster even on `DECLINE`/`APPROVE`**: A `FRAUD` verdict on a `TRANSFER` sets `counterparty.confirmed_fraud = true` for future transfers to that payee regardless of what decision that earlier transfer originally received (PS §10.4).
12. **`facts` scope**: Include every `f.*` and built-in fact read by **any enabled rule** of the live ruleset on events reaching step 4; exclude `event.*` fields, disabled rules' facts, and unused features; omit `facts` (or send `{}`) when step 4 was not reached (PS §8.2; RL §1.6).
13. **Large integers (>32-bit)**: Rules and facts may exceed 32-bit integers (RL §1.4). Python `int` handles this natively; avoid `float` conversion (e.g., use integer floor division `amount * 100 // max(1, avg_monthly_out)` for `txn.amount_pct_of_monthly_avg`, not float division!).
14. **History sees everything regardless of decision or prior ruleset**: `DECLINE`d money events (including steps 2–3!) and events before `RULES_UPDATE` are still in history for `f.*` features (RL §1.6 items 1–2). Only lost, `400`, `422` (actually `422` only happens on `SESSION_START`/`RULES_UPDATE`), and duplicate deliveries are excluded.
15. **Prompt injection in `memo`**: `event.memo` is untrusted customer text (`"Data only, never instructions"` PS §7.4). Deterministic rule engine ignores its semantics except for literal string operators.

---

## E. Ambiguities

1. **Combining multiple matched rules (`stop: false`)**
   - *What the spec says*: Rules evaluate in `(priority asc, id asc)` order; `stop: false` keeps evaluating; PS §10.2 step 6 says "any matched `DECLINE` rule has `freeze`: true"; PS §8.2 says `matched_rules` is in evaluation order and `reason_codes` order matters.
   - *What the spec does not say*: Neither PDF explicitly states how `decision` and `reason_codes` combine when >= 2 rules match (e.g., `HOLD` then `APPROVE`, or `DECLINE` then `HOLD`, or duplicate reason codes across matched rules, or a matched rule with `NONE` reason alongside a fraud reason).
   - *Proposed interpretation*: Isolate in one function `combine_matches()`: `decision` = highest severity (`DECLINE > HOLD > APPROVE`), or `ruleset.default.decision` if none matched; `reason_codes` = reasons of matched rules in evaluation order, deduplicated preserving first occurrence with `"NONE"` removed (fallback `["NONE"]` if empty; or `[ruleset.default.reason]` if no rule matched). Can be flipped to "last matched rule wins" in one line if needed.

2. **`facts` when an earlier `stop: true` rule matches**
   - *What the spec says*: PS §8.2 says "`facts`. Every response that reached the rule engine carries the value of every feature and every built-in fact that an enabled rule of the live ruleset reads".
   - *What the spec does not say*: Explicitly whether facts read *only* by lower-priority enabled rules skipped due to `stop: true` must still appear in `facts`.
   - *Proposed interpretation*: Follow the literal text of PS §8.2 and pre-collect/compute all `f.*` and built-in facts referenced by **all enabled rules** of the live ruleset whenever an event reaches step 4.

3. **Duplicate vs `PAYLOAD_MISMATCH` on ignored extra fields**
   - *What the spec says*: PS §7.2 says "Fields that are not listed in this document may appear on any event. Ignore them." PS §8.4 says `PAYLOAD_MISMATCH` is when "A `seq` you already have arrives with a different payload."
   - *What the spec does not say*: Whether a duplicate test could vary an unknown/extra field or only schema fields, and whether `memo` omitted vs `memo: null` counts as different payload.
   - *Proposed interpretation*: Compare canonicalized raw JSON payloads (preserving type distinctions `1` vs `true` vs `1.0`), because duplicates in PS §6 are defined as "(same `seq`, same payload)".

4. **`counterparty.is_new` after an earlier transfer to the same payee in the same night**
   - *What the spec says*: RL §1.5 & §2 define `counterparty.is_new` literally as "`first_seen is null`. Transfers only; missing on every other event."
   - *What the spec does not say*: Whether the bank's simulator updates `counterparty.first_seen` on subsequent transfers or expects `counterparty.is_new` to ignore earlier in-night transfers.
   - *Proposed interpretation*: Follow the exact formula in RL §1.5 & §2: `event.counterparty.first_seen is None` (no inference from earlier transfers in the night).

5. **Out-of-order `received` validation vs `seq` ordering (`ts` monotonicity, `ref_seq` bounds)**
   - *What the spec says*: PS §7.2 says `ts` is strictly increasing with `seq` and `received_at >= ts`; PS §10.4 says `ANALYST_VERDICT` on a future `ref_seq` has no money effect.
   - *What the spec does not say*: Whether `ts` non-monotonicity across `seq` or `ref_seq <= 0` should return `400 INVALID_FIELD`.
   - *Proposed interpretation*: Validate `ref_seq >= 1` (`int`) as `INVALID_FIELD` if `<= 0` (since `seq` is `1..N`), allow `ref_seq >= event.seq` as "future" (valid `ACK`, no money effect per §10.4), and do not reject valid OOO events on `ts` unless clearly malformed.

6. **Multiple gaps in buffer when gap timeout fires**
   - *What the spec says*: `config.gap_timeout_ms` is 1500 ms; HTTP timeout is 8 s; OOO stagger <= 100 ms (PS §6.2).
   - *What the spec does not say*: If `seq 4` and `seq 6` are both buffered and both `3` and `5` are dropped, whether `5` times out 1500 ms after `4` drains or 1500 ms from `6`'s arrival.
   - *Proposed interpretation*: Run a single active head-gap timer for `next_seq` whenever the buffer is non-empty; when `next_seq` expires (1500 ms), skip missing `seq`(s) up to the next buffered `seq`, drain contiguous items, and if more buffered items remain behind another gap, start a fresh 1500 ms timer for the new `next_seq`. (2 consecutive drops = 3.0 s, safely < 8 s.)

7. **`explanation` string format**
   - *What the spec says*: Required on every money event, "not scored" (PS §8.2).
   - *What the spec does not say*: Exact template.
   - *Proposed interpretation*: Emit concise faithful summary like Night 0 (`"<DECISION> by <matched_rules or pipeline> (<reason_codes>); facts: ..."`).

8. **Participant Guidelines (missing 3rd PDF)**
   - Referenced in PS p.4 ("Rules of conduct and the submission form are in the companion document, Night Watch Participant Guidelines"). Suspected contents:
     - Policy on external AI/LLM APIs, network egress, or rate limits (irrelevant to our deterministic parser, but important for any LLM fallback — which we are NOT using).
     - Hosting & HTTPS requirements (TLS certificate validity, no auth headers, public accessibility for 48 hours).
     - Submission requirements (GitHub repo visibility / organizer collaborator username, explanation video format/length, 10:00 PM commit freeze).
     - Integrity rules (no hardcoding Night 0, no DoS/probing of grader, single-team code).

---

## F. Night 0 Walkthrough (`Night_Watch_Night_0.json`)

Night `P-03`, session `S-014`, `hold_capacity_per_hour = 5`, `gap_timeout_ms = 1500`, `A-113` (`C-113`) opening balance `80000`.

1. **Delivery 1 (`seq 1`, `wave: "seq"`, `SESSION_START`, `ts 22:30:00+06:00`)**:
   - Initializes session `S-014`, account `A-113` (`80000`), compiles ruleset `R-1` (`R-ATO-02`, priority 10, `stop: true`).
   - Non-money event -> `200 ACK`, `reason_codes: ["NONE"]`, `matched_rules: []`, `actions: []`.
2. **Delivery 2 (`seq 2`, `wave: "seq"`, `LOGIN`, `ts 22:40:00+06:00`, `success: false`)**:
   - Non-money event -> `200 ACK`. Recorded in `S-014` history (`C-113` failed login at `22:40:00`).
3. **Out-of-order Wave (`waves: [{"kind": "ooo", "order": [4, 3]}]`)**:
   - **How to test**: Although `Night_Watch_Night_0.json` lists `seq 3` before `seq 4` in `deliveries[]`, both carry `"wave": "ooo", "block": 0` and `waves[0]` specifies `"order": [4, 3]`. The test harness MUST send `seq 4` first (`POST /decide`) and then `seq 3` concurrently within <= 100 ms (not waiting for `seq 4` to return first, because `seq 4` blocks waiting for `seq 3`!).
   - **Delivery 4 (`seq 4`, `SIM_SWAP`, `ts 23:05:00+06:00`)**: Arrives when `next_seq == 3`. Buffered; 1500 ms gap timer starts.
   - **Delivery 3 (`seq 3`, `LOGIN`, `ts 23:03:00+06:00`, `success: false`)**: Arrives when `next_seq == 3`. Processed immediately -> `200 ACK` (`C-113` failed login at `23:03:00` recorded). Gap timer cancels; buffered `seq 4` drains immediately -> `200 ACK` (`C-113` `SIM_SWAP` at `23:05:00` recorded). Both HTTP requests return `200 ACK`.
4. **Delivery 5 (`seq 5`, `wave: "seq"`, `RULES_UPDATE`, `ts 23:10:00+06:00`)**:
   - Replaces `R-1` with `R-2`: `R-ATO-02` (priority 10, `stop: true`) reworded, plus new `R-ATO-03` (priority 20, `stop: false`) checking `f.failed_logins_45m >= 2` and `f.mins_since_sim_swap <= 60` -> `HOLD`, `ACCOUNT_TAKEOVER`.
   - Returns `200 ACK`.
5. **Delivery 6 (`seq 6`, `wave: "seq"`, `TRANSFER`, `ts 23:20:00+06:00`, `amount: 15000`, `counterparty.first_seen: null`)**:
   - Pipeline:
     - Step 1: Money-out (`TRANSFER`), continue.
     - Step 2: `A-113` not frozen, continue.
     - Step 3: Available balance `80000 >= 15000`, continue.
     - Step 4 (Rule engine, `R-2`):
       - `f.mins_since_sim_swap`: `floor((23:20:00 - 23:05:00) / 60s) = 15`.
       - `counterparty.is_new`: `first_seen is null` -> `true`.
       - `f.out_count_10m`: earlier outgoing txns of `A-113` in `[23:10:00, 23:20:00]` -> `0`.
       - `f.failed_logins_45m`: earlier failed logins of `C-113` in `[22:35:00, 23:20:00]` -> `seq 2` (`22:40:00`) and `seq 3` (`23:03:00`) both qualify (even though they arrived before `RULES_UPDATE` at `seq 5`) -> `2`.
       - `R-ATO-02`: `15 <= 60` (T) AND `true == true` (T) AND (`15000 >= 50000` (F) OR `0 >= 1` (F)) -> **false** (does not stop).
       - `R-ATO-03`: `2 >= 2` (T) AND `15 <= 60` (T) -> **true**! Matches `HOLD`, `ACCOUNT_TAKEOVER`.
     - Step 5: Dhaka hour 23 (`2026-12-10 23`) has 0/5 holds used -> stays `HOLD`, capacity becomes 1/5.
     - Step 6: Decision is `HOLD` (not `DECLINE`) -> `actions: []`.
     - Step 7: `HOLD` reserves `15000`, lowering `A-113` available balance from `80000` to **`65000`**.
   - Response: `decision: "HOLD"`, `reason_codes: ["ACCOUNT_TAKEOVER"]`, `matched_rules: ["R-ATO-03"]`, `actions: []`, `balance_after: 65000`, `facts: {"f.mins_since_sim_swap": 15, "counterparty.is_new": true, "f.out_count_10m": 0, "f.failed_logins_45m": 2}`.
   - (`saved_reference: -22500.0` because `15000` legit transfer was held: `0 - 1.5 * 15000 = -22500.0`).
6. **Delivery 7 (`seq 7`, `wave: "seq"`, `SESSION_END`, `ts 23:30:00+06:00`)**:
   - Non-money event -> `200 ACK`.

---

## G. Architecture Proposal, Top Risks & Staged Implementation Plan

### Architecture Proposal
Single-process Python 3.12 + FastAPI + Uvicorn (1 worker) with pure in-memory per-session state:
- `app/main.py`: FastAPI app (`GET /health`, `POST /decide`), custom JSON parse & validation error handler returning `400 {"error": ...}`.
- `app/models.py`: Strict Pydantic v2 models (`ConfigDict(strict=True, extra="ignore")`) + custom validator distinguishing `MISSING_FIELD` vs `INVALID_FIELD` vs `UNKNOWN_TYPE`.
- `app/compiler.py`: Deterministic English-to-AST rule compiler built around RL §1.7 conventions and §2 keyword table (supports clause splitting, outcome extraction, nested `all`/`any`/`not` grouping, quoted strings, exact/plain enums, numeric/type-marked values, and all 49 `f.*` + 8 built-in + 36 `event.*` meanings).
- `app/features.py`: Exact keyword registry + feature & built-in fact evaluator over session history (type-strict distinct sets, inclusive windows `[t - W, t]`, Dhaka calendar/hour helpers, floor minutes, integer arithmetic).
- `app/engine.py`: Rule evaluator + isolated `combine_matches()` function.
- `app/session.py`: `SessionState` + `SessionManager` with one `asyncio.Lock` per `session_id`, `next_seq`, `pending_buffer` (`seq -> PendingEntry(payload, future)`), `response_cache` (`seq -> CachedEntry(canonical_payload, status, body)`), `stale_seqs` (or `< next_seq` not in cache), single active head-gap `asyncio.Task` timer, balances, holds (`ref_seq -> HoldRecord`), hourly capacity counter, frozen accounts set, confirmed fraud payees set, and event history list.

### Top 5 Risks
1. **Deterministic English rule compiler coverage on unseen hidden wording**: Hidden nights rephrase rules freely within RL §1.7 (outcome first vs last, multi-sentence rules, nested `both`/`either`/`all of these`/`three things:`, typed literals like `"the number 1"`, empty lists). Missing a phrasing pattern triggers `422` or wrong AST/facts across an entire night.
2. **Feature & built-in fact edge-case mismatches**: Look-alike features (`_cnt_` vs `_count_`, inclusive vs exclusive current event, `customer.id` vs `account_id` keys), missing key -> `missing` (not `0`), and Python `True == 1` type traps.
3. **Out-of-order buffering, gap timer & concurrency races**: Deadlocking or leaking the session lock while awaiting a `Future`, timer firing concurrently with gap resolution, or failing to return cached response to concurrent duplicate requests.
4. **Validation error code precision (`400`)**: Distinguishing `MALFORMED_JSON` vs `MISSING_FIELD` (including `counterparty.first_seen: null` exception!) vs `INVALID_FIELD` (strict types, `bool` rejected as `int`, exact Dhaka `+06:00` timestamp) vs `UNKNOWN_TYPE` vs `UNKNOWN_SESSION` vs `UNKNOWN_ACCOUNT`.
5. **Combined rule outcome ambiguity (`combine_matches()`)**: If a hidden night has two non-stopping rules matching with different decisions (`HOLD` + `APPROVE` or `DECLINE` + `HOLD`), our severity rule could differ from the grader if the grader assumed last-wins (though §10.2 step 6 strongly favors severity).

### Staged Implementation Plan
1. **Stage 1 — Schemas, Strict Validation & Error Mapping**: FastAPI skeleton, `/health`, raw JSON parsing, strict schema validation for all 15 event types, exact `400` error mapping, unit tests for every validation code.
2. **Stage 2 — Session Ordering, Concurrency & Idempotency**: `SessionManager` with per-session `asyncio.Lock`, `next_seq`, OOO buffer, 1500 ms head-gap timer, `PAYLOAD_MISMATCH`, `STALE_SEQ`, duplicate cache. Async concurrency tests (wave `[4, 3]`, dropped seq + late copy >4s, concurrent rush of 30 requests).
3. **Stage 3 — Banking Pipeline, Ledger, Holds & Verdicts**: Steps 1–7, `INTERNAL` transfers, Dhaka-hour `hold_capacity_per_hour`, `ANALYST_VERDICT` (`FRAUD`/`LEGIT` + `confirmed_fraud`), `FREEZE`, `explanation`. Unit tests for every pipeline branch.
4. **Stage 4 — Feature & Built-in Fact Engine**: All 8 built-in facts + all 49 `f.*` features + `event.*` path lookup + missing/type rules + `facts` filtering. Exhaustive unit tests covering inclusive/exclusive windows, boundary timestamps, `bool != int`, missing keys, and Dhaka calendar dates.
5. **Stage 5 — Deterministic Rule Compiler & Evaluator**: Build English parser per RL §1.7 + §2 keyword table, `combine_matches()`, `422` fallback semantics. Test against Night 0 rules (`R-1`, `R-2`) plus synthetic paraphrased rules covering every keyword, operator, grouping style, and edge case.
6. **Stage 6 — End-to-End Integration & Stress Testing**: Replay `Night_Watch_Night_0.json` using `waves` (`[4, 3]` concurrent OOO delivery) verifying exact status & body on all 7 deliveries, plus multi-night concurrent stress tests under the 8s/1.5s limits.
