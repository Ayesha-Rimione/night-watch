from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import router
from app.core.errors import ApiError
from app.core.session_manager import SessionManager


def create_app() -> FastAPI:
    app = FastAPI(
        title="Night Watch",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://night-watch-1-n340.onrender.com",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.session_manager = SessionManager()
    app.include_router(router)

    @app.get("/")
    async def root():
        return {
            "name": "NIGHT WATCH",
            "status": "running",
            "health": "/health",
            "docs": "/docs"
        }

    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, exc: ApiError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code}
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, _exc: RequestValidationError
    ):
        return JSONResponse(
            status_code=400,
            content={"error": "INVALID_FIELD"}
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        _request: Request, exc: StarletteHTTPException
    ):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": str(exc.detail)}
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        _request: Request, _exc: Exception
    ):
        return JSONResponse(
            status_code=500,
            content={"error": "INTERNAL_ERROR"}
        )

    return app


app = create_app()
