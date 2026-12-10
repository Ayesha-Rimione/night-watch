from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.session_manager import SessionManager
from app.core.validation import parse_and_validate_event
from app.models.responses import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.post("/decide")
async def decide(request: Request) -> JSONResponse:
    raw_body = await request.body()
    session_manager: SessionManager = request.app.state.session_manager
    event = parse_and_validate_event(raw_body, session_manager)
    status_code, body = await session_manager.submit_event(event)
    return JSONResponse(status_code=status_code, content=body)
