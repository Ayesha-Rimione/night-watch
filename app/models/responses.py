from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class FreezeAction(BaseModel):
    type: Literal["FREEZE"] = "FREEZE"
    account_id: str


class DecideResponse(BaseModel):
    model_config = ConfigDict(exclude_none=True)

    decision: Literal["APPROVE", "HOLD", "DECLINE", "ACK"]
    reason_codes: list[str]
    matched_rules: list[str]
    actions: list[FreezeAction]
    balance_after: Optional[int] = None
    facts: Optional[dict[str, Any]] = None
    explanation: Optional[str] = None


class ErrorResponse(BaseModel):
    error: str
