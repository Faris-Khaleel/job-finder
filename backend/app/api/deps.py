from __future__ import annotations

import hmac
from collections.abc import Iterator

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _supplied_key(x_api_key: str | None, authorization: str | None) -> str | None:
    supplied = x_api_key
    if not supplied and authorization and authorization.lower().startswith("bearer "):
        supplied = authorization.split(" ", 1)[1].strip()
    return supplied


def _resolve_scopes(
    request: Request,
    db: Session,
    x_api_key: str | None,
    authorization: str | None,
) -> set[str]:
    expected = get_settings().admin_api_key
    supplied = _supplied_key(x_api_key, authorization)
    if expected:
        if supplied and hmac.compare_digest(supplied.encode(), expected.encode()):
            request.state.api_scopes = {"*"}
            request.state.api_key_name = "env-admin"
            return {"*"}
        if not supplied:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid or missing API key",
            )
        from app.services.api_keys import authenticate_api_key

        row = authenticate_api_key(db, supplied)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid or missing API key",
            )
        scopes = set(row.scopes or [])
        request.state.api_scopes = scopes
        request.state.api_key_name = row.name
        return scopes
    # Local-only development mode: no env key configured means unrestricted.
    if supplied:
        from app.services.api_keys import authenticate_api_key

        row = authenticate_api_key(db, supplied)
        if row is not None:
            scopes = set(row.scopes or [])
            request.state.api_scopes = scopes
            request.state.api_key_name = row.name
            return scopes
    request.state.api_scopes = {"*"}
    request.state.api_key_name = "local-dev"
    return {"*"}


def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> None:
    """Optional API key. Empty ``ADMIN_API_KEY`` means local-only dev mode."""
    _resolve_scopes(request, db, x_api_key, authorization)


def require_scope(*required: str):
    """Require at least one of the given scopes (bootstrap key has ``*``)."""

    def dependency(
        request: Request,
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None),
        db: Session = Depends(get_db),
    ) -> None:
        scopes = _resolve_scopes(request, db, x_api_key, authorization)
        if "*" in scopes:
            return
        if not any(scope in scopes for scope in required):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"missing required scope: {' or '.join(required)}",
            )

    return dependency
