from __future__ import annotations

import secrets
from typing import cast

from fastapi import HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from backend.customer_graph import create_application_graph
from backend.core.security import hash_token
from backend.schemas import OwnerIdentity
from persistence.postgres_storage import OwnerSessionRecord, PostgresStorage
from persistence.session import build_engine, build_session_factory
from specialists.postgres_tools import PostgresAgentTools


def get_storage(request: Request) -> PostgresStorage:
    storage = request.app.state.storage
    if storage is not None:
        return cast(PostgresStorage, storage)

    try:
        engine = request.app.state.engine
        if engine is None:
            database_url = request.app.state.database_url
            if not database_url:
                raise RuntimeError("DATABASE_URL is not configured.")
            engine = build_engine(database_url)
            request.app.state.engine = engine
        storage = PostgresStorage(build_session_factory(engine))
        request.app.state.storage = storage
        return storage
    except (RuntimeError, ValueError, SQLAlchemyError) as exc:
        request.app.state.logger.error(
            "Could not initialize backend storage (%s)", type(exc).__name__
        )
        raise HTTPException(
            status_code=503,
            detail="Backend storage is unavailable.",
        ) from exc


def get_agent_tools(request: Request) -> PostgresAgentTools:
    tools = getattr(request.app.state, "agent_tools", None)
    if tools is not None:
        return tools

    tools = PostgresAgentTools(get_storage(request))
    request.app.state.agent_tools = tools
    return tools


def get_customer_graph(request: Request):
    graph = getattr(request.app.state, "customer_graph", None)
    if graph is not None:
        return graph

    try:
        storage = get_storage(request)
        checkpointer = request.app.state.checkpointer
        if checkpointer is None:
            raise RuntimeError("Conversation checkpointing is unavailable.")
        graph = create_application_graph(
            storage,
            checkpointer=checkpointer,
            tools=get_agent_tools(request),
        )
        request.app.state.customer_graph = graph
        return graph
    except (RuntimeError, ValueError, SQLAlchemyError) as exc:
        request.app.state.logger.error(
            "Could not initialize customer graph (%s)", type(exc).__name__
        )
        raise HTTPException(
            status_code=503,
            detail="Customer conversation services are unavailable.",
        ) from exc


def client_rate_key(request: Request, bucket: str) -> str:
    client = request.client.host if request.client is not None else "unknown"
    return f"{bucket}:{client}"


def enforce_rate_limit(
    request: Request,
    *,
    bucket: str,
    limit: int,
    window_seconds: int,
) -> None:
    retry_after = request.app.state.rate_limiter.consume(
        client_rate_key(request, bucket),
        limit,
        window_seconds,
    )
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def current_owner(request: Request) -> OwnerIdentity:
    settings = request.app.state.settings
    raw_token = request.cookies.get(settings.owner_session_cookie_name)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    owner_session = get_storage(request).get_owner_session(hash_token(raw_token))
    if owner_session is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    request.state.owner_session = owner_session
    request.state.session_token_hash = hash_token(raw_token)
    return OwnerIdentity(id=owner_session.owner_id, email=owner_session.email)


def current_owner_for_write(request: Request) -> OwnerIdentity:
    owner = current_owner(request)
    settings = request.app.state.settings
    owner_session = cast(OwnerSessionRecord, request.state.owner_session)
    csrf_cookie = request.cookies.get(settings.owner_csrf_cookie_name, "")
    csrf_header = request.headers.get("x-csrf-token", "")
    if (
        not csrf_cookie
        or not csrf_header
        or not secrets.compare_digest(csrf_cookie, csrf_header)
        or not secrets.compare_digest(hash_token(csrf_header), owner_session.csrf_token_hash)
    ):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")
    return owner
