from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from backend.core.security import (
    hash_token,
    new_csrf_token,
    new_session_token,
    verify_dummy_password,
    verify_password,
)
from backend.dependencies import (
    current_owner,
    current_owner_for_write,
    enforce_rate_limit,
    get_storage,
)
from backend.schemas import CsrfResponse, OwnerIdentity, OwnerLogin, OwnerLoginResponse
from persistence.postgres_storage import PostgresStorage

router = APIRouter(tags=["owner authentication"])


@router.post("/login", response_model=OwnerLoginResponse)
def login(
    payload: OwnerLogin,
    request: Request,
    response: Response,
    storage: PostgresStorage = Depends(get_storage),
) -> OwnerLoginResponse:
    enforce_rate_limit(
        request,
        bucket="owner-login",
        limit=5,
        window_seconds=900,
    )
    account = storage.get_owner_credentials(payload.email)
    if account is None:
        verify_dummy_password(payload.password)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    password_valid = verify_password(account.password_hash, payload.password)
    if not password_valid or not account.is_authorized:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    settings = request.app.state.settings
    session_token = new_session_token()
    csrf_token = new_csrf_token()
    expires_at = datetime.now(timezone.utc) + timedelta(
        hours=settings.owner_session_ttl_hours
    )
    storage.create_owner_session(
        account.owner_id,
        hash_token(session_token),
        hash_token(csrf_token),
        expires_at,
    )
    storage.update_owner_login(account.owner_id)

    cookie_options = {
        "secure": settings.owner_cookie_secure,
        "samesite": "lax",
        "path": "/",
        "max_age": settings.owner_session_ttl_hours * 3600,
    }
    response.set_cookie(
        settings.owner_session_cookie_name,
        session_token,
        httponly=True,
        **cookie_options,
    )
    response.set_cookie(
        settings.owner_csrf_cookie_name,
        csrf_token,
        httponly=False,
        **cookie_options,
    )
    return OwnerLoginResponse(
        owner=OwnerIdentity(id=account.owner_id, email=account.email),
        csrf_token=csrf_token,
    )


@router.get("/me", response_model=OwnerIdentity)
def get_owner(owner: OwnerIdentity = Depends(current_owner)) -> OwnerIdentity:
    return owner


@router.get("/csrf", response_model=CsrfResponse)
def get_csrf_token(
    request: Request,
    _owner: OwnerIdentity = Depends(current_owner),
) -> CsrfResponse:
    csrf_token = request.cookies.get(
        request.app.state.settings.owner_csrf_cookie_name, ""
    )
    return CsrfResponse(csrf_token=csrf_token)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    _owner: OwnerIdentity = Depends(current_owner_for_write),
    storage: PostgresStorage = Depends(get_storage),
) -> Response:
    settings = request.app.state.settings
    token_hash = request.state.session_token_hash
    storage.revoke_owner_session(token_hash)
    response.delete_cookie(
        settings.owner_session_cookie_name,
        path="/",
        secure=settings.owner_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(
        settings.owner_csrf_cookie_name,
        path="/",
        secure=settings.owner_cookie_secure,
        httponly=False,
        samesite="lax",
    )
    response.status_code = 204
    return response
