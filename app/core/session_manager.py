from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

from app.banking.ledger import EventRecord
from app.core import event_processor
from app.core.errors import ApiError
from app.engine.rule_compiler import CompiledRuleset
from app.models.requests import RulesetInput, SessionConfig, ValidatedEvent

ACK_BODY: dict[str, Any] = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


def canonical_payload(raw_payload: dict[str, Any]) -> str:
    """Serialize payload deterministically, ignoring key order and preserving JSON types."""
    return json.dumps(raw_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def process_event(session: Session, event: ValidatedEvent) -> tuple[int, dict[str, Any]]:
    """Process a single validated event in strict seq order (holding session.lock)."""
    return event_processor.process_event(session, event)


@dataclass
class AccountState:
    account_id: str
    customer_id: str
    balance: int
    frozen: bool = False


@dataclass
class BufferedEvent:
    event: ValidatedEvent
    canonical: str
    future: asyncio.Future[tuple[int, dict[str, Any]]]


@dataclass
class Session:
    session_id: str
    config: SessionConfig
    accounts: dict[str, AccountState]
    ruleset: RulesetInput
    compiled_ruleset: CompiledRuleset | None = None
    balances: dict[str, int] = field(default_factory=dict)
    frozen: set[str] = field(default_factory=set)
    fraud_payees: set[str] = field(default_factory=set)
    hold_counts: dict[str, int] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    history_by_type: dict[str, list[tuple[int, int, dict[str, Any]]]] = field(default_factory=dict)
    records: dict[int, EventRecord] = field(default_factory=dict)
    event_history: list[dict[str, Any]] = field(default_factory=list)
    responses: dict[int, tuple[str, int, dict[str, Any]]] = field(default_factory=dict)
    buffer: dict[int, BufferedEvent] = field(default_factory=dict)
    given_up: set[int] = field(default_factory=set)
    next_seq: int = 1
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class SessionManager:
    """In-memory store of isolated per-session state."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def get_session(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def get_or_create_session(self, session_id: str, config: SessionConfig) -> Session:
        existing = self._sessions.get(session_id)
        if existing is not None:
            return existing
        accounts = {
            acc.account_id: AccountState(
                account_id=acc.account_id,
                customer_id=acc.customer_id,
                balance=acc.balance,
            )
            for acc in config.accounts
        }
        balances = {acc.account_id: acc.balance for acc in config.accounts}
        session = Session(
            session_id=session_id,
            config=config,
            accounts=accounts,
            ruleset=config.rules,
            balances=balances,
        )
        self._sessions[session_id] = session
        return session

    def _run_and_store_locked(
        self, session: Session, event: ValidatedEvent, canonical: str
    ) -> tuple[int, dict[str, Any]]:
        try:
            status, body = process_event(session, event)
        except Exception:
            status, body = 200, dict(ACK_BODY)
        session.responses[event.seq] = (canonical, status, body)
        if status == 200:
            session.event_history.append(event.raw_payload)
        session.next_seq += 1
        return status, body

    def _drain_locked(self, session: Session) -> None:
        while session.next_seq in session.buffer:
            entry = session.buffer.pop(session.next_seq)
            result = self._run_and_store_locked(session, entry.event, entry.canonical)
            if not entry.future.done():
                entry.future.set_result(result)

    async def submit_event(self, event: ValidatedEvent) -> tuple[int, dict[str, Any]]:
        if event.type == "SESSION_START":
            config = SessionConfig.model_validate(event.raw_payload["config"])
            session = self.get_or_create_session(event.session_id, config)
        else:
            session = self.get_session(event.session_id)
            if session is None:
                raise ApiError(400, "UNKNOWN_SESSION")

        canonical = canonical_payload(event.raw_payload)
        seq = event.seq
        wait_future: asyncio.Future[tuple[int, dict[str, Any]]] | None = None

        async with session.lock:
            if seq in session.responses:
                stored_canonical, status, body = session.responses[seq]
                if canonical != stored_canonical:
                    raise ApiError(409, "PAYLOAD_MISMATCH")
                return status, body

            if seq in session.buffer:
                buffered = session.buffer[seq]
                if canonical != buffered.canonical:
                    raise ApiError(409, "PAYLOAD_MISMATCH")
                wait_future = buffered.future
            elif seq < session.next_seq or seq in session.given_up:
                raise ApiError(409, "STALE_SEQ")
            elif seq == session.next_seq:
                result = self._run_and_store_locked(session, event, canonical)
                self._drain_locked(session)
                return result
            else:
                loop = asyncio.get_running_loop()
                wait_future = loop.create_future()
                session.buffer[seq] = BufferedEvent(
                    event=event,
                    canonical=canonical,
                    future=wait_future,
                )

        # Wait outside the lock until resolved by drainage or gap timeout.
        timeout_s = session.config.gap_timeout_ms / 1000.0
        while not wait_future.done():
            await asyncio.wait({wait_future}, timeout=timeout_s)
            if wait_future.done():
                break

            async with session.lock:
                if wait_future.done():
                    break
                if session.buffer:
                    lowest = min(session.buffer.keys())
                    if session.next_seq < lowest:
                        for missing_seq in range(session.next_seq, lowest):
                            session.given_up.add(missing_seq)
                        session.next_seq = lowest
                    self._drain_locked(session)

        return wait_future.result()
