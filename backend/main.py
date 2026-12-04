from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.api import auth, owner, public
from backend.checkpointing import create_checkpoint_resources
from backend.core.config import Settings
from backend.core.rate_limit import InMemoryRateLimiter
from backend.customer_graph import create_application_graph
from backend.outbox_worker import BookingDecisionOutboxWorker
from persistence.postgres_storage import (
    InvalidInputError,
    InvalidTransitionError,
    PostgresStorage,
    RecordNotFoundError,
    SlotUnavailableError,
)
from persistence.session import build_engine, build_session_factory
from specialists.postgres_tools import PostgresAgentTools

logger = logging.getLogger("voltcare.backend")
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RequestBodyLimitMiddleware:
    def __init__(self, app: Any, maximum_bytes: int):
        self.app = app
        self.maximum_bytes = maximum_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def reject_oversized_request() -> None:
            response_body = json.dumps(
                {"detail": "Request body exceeds the allowed size."}
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(response_body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": response_body})

        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length is not None and int(content_length) > self.maximum_bytes:
            await reject_oversized_request()
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.maximum_bytes:
                await reject_oversized_request()
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        consumed = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal consumed
            if not consumed:
                consumed = True
                return {
                    "type": "http.request",
                    "body": bytes(body),
                    "more_body": False,
                }
            return {"type": "http.disconnect"}

        await self.app(scope, replay_receive, send)


def create_app(
    *,
    storage: PostgresStorage | None = None,
    settings: Settings | None = None,
    checkpointer: PostgresSaver | None = None,
    outbox_worker_enabled: bool = True,
) -> FastAPI:
    load_dotenv(os.path.join(PROJECT_ROOT, ".env"), override=False)
    app_settings = settings or Settings.from_environment()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            if app.state.checkpointer is None and app.state.storage is None:
                if not app.state.database_url:
                    raise RuntimeError(
                        "DATABASE_URL is required for PostgreSQL checkpointing."
                    )
                pool, saver = await asyncio.to_thread(
                    create_checkpoint_resources,
                    app.state.database_url,
                )
                app.state.checkpointer_pool = pool
                app.state.checkpointer = saver
            if app.state.storage is None:
                if not app.state.database_url:
                    raise RuntimeError("DATABASE_URL is required for PostgreSQL storage.")
                engine = build_engine(app.state.database_url)
                app.state.engine = engine
                app.state.storage = PostgresStorage(build_session_factory(engine))

            if (
                app.state.outbox_worker_enabled
                and app.state.checkpointer is not None
                and app.state.storage is not None
            ):
                stop_event = asyncio.Event()

                def get_worker_graph():
                    graph = app.state.customer_graph
                    if graph is None:
                        graph = create_application_graph(
                            app.state.storage,
                            checkpointer=app.state.checkpointer,
                            tools=PostgresAgentTools(app.state.storage),
                        )
                        app.state.customer_graph = graph
                    return graph

                worker = BookingDecisionOutboxWorker(
                    app.state.storage,
                    get_worker_graph,
                )
                app.state.outbox_worker = worker
                app.state.outbox_stop_event = stop_event
                app.state.outbox_worker_task = asyncio.create_task(
                    worker.run(stop_event),
                    name="voltcare-booking-outbox",
                )
            yield
        finally:
            try:
                stop_event = app.state.outbox_stop_event
                worker_task = app.state.outbox_worker_task
                if stop_event is not None:
                    stop_event.set()
                if worker_task is not None:
                    await worker_task
                app.state.outbox_worker_task = None
                app.state.outbox_stop_event = None
                app.state.outbox_worker = None
                pool = app.state.checkpointer_pool
                if pool is not None:
                    await asyncio.to_thread(pool.close)
            finally:
                app.state.checkpointer_pool = None
                if app.state.owns_checkpointer:
                    app.state.checkpointer = None
                    app.state.customer_graph = None
                engine = app.state.engine
                if engine is not None:
                    await asyncio.to_thread(engine.dispose)

    app = FastAPI(
        title="VoltCare AI API",
        description="Public customer APIs and protected owner operations.",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.settings = app_settings
    app.state.database_url = os.getenv("DATABASE_URL")
    app.state.engine = None
    app.state.storage = storage
    app.state.agent_tools = None
    app.state.customer_graph = None
    app.state.checkpointer = checkpointer
    app.state.checkpointer_pool = None
    app.state.owns_checkpointer = checkpointer is None
    app.state.outbox_worker_enabled = outbox_worker_enabled
    app.state.outbox_worker = None
    app.state.outbox_worker_task = None
    app.state.outbox_stop_event = None
    app.state.rate_limiter = InMemoryRateLimiter()
    app.state.logger = logger

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(app_settings.cors_allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Conversation-Token"],
    )
    app.add_middleware(
        RequestBodyLimitMiddleware,
        maximum_bytes=app_settings.max_request_bytes,
    )

    app.include_router(public.router, prefix="/api/public")
    app.include_router(auth.router, prefix="/api/auth")
    app.include_router(owner.router, prefix="/api")

    @app.get("/api/health", tags=["health"])
    def health(request: Request) -> dict[str, str]:
        from backend.dependencies import get_storage

        get_storage(request).health_check()
        return {"status": "ok"}

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        safe_errors = [
            {
                "loc": list(error["loc"]),
                "msg": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": safe_errors})

    @app.exception_handler(RecordNotFoundError)
    async def not_found_handler(
        _request: Request,
        exc: RecordNotFoundError,
    ) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(InvalidTransitionError)
    async def invalid_transition_handler(
        _request: Request,
        exc: InvalidTransitionError,
    ) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(InvalidInputError)
    async def invalid_input_handler(
        _request: Request,
        exc: InvalidInputError,
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(SlotUnavailableError)
    async def unavailable_slot_handler(
        _request: Request,
        _exc: SlotUnavailableError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": "The configured appointment slot is no longer available."},
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(
        _request: Request,
        _exc: IntegrityError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": "The requested change conflicts with existing data."},
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(
        _request: Request,
        exc: SQLAlchemyError,
    ) -> JSONResponse:
        logger.error("Database request failed (%s)", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"detail": "Backend storage is temporarily unavailable."},
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.error("Request failed (%s)", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred."},
        )

    return app


app = create_app()
