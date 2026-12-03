"""FastAPI dependencies: settings, database session and dev authentication."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agridrone.core.config import Settings
from agridrone.core.constants import DEV_USER_EMAIL
from agridrone.core.errors import UnauthorizedError
from agridrone.db.models import AppUser


def get_app_settings(request: Request) -> Settings:
    """Return the settings bound to the current application instance."""
    return cast(Settings, request.app.state.settings)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    sessionmaker = cast(
        async_sessionmaker[AsyncSession],
        request.app.state.sessionmaker,
    )
    async with sessionmaker() as session:
        yield session


DbDep = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(
    settings: SettingsDep,
    db: DbDep,
    authorization: Annotated[str | None, Header()] = None,
) -> AppUser:
    """Accept the static dev token only in the dev environment."""
    if not authorization:
        raise UnauthorizedError("Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("Invalid authorization header", headers={"WWW-Authenticate": "Bearer"})
    if not settings.is_dev:
        raise UnauthorizedError(
            "The dev token is disabled outside AGRIDRONE_ENV=dev",
            headers={"WWW-Authenticate": "Bearer"},
        )
    expected = settings.dev_token.get_secret_value()
    if not secrets.compare_digest(token, expected):
        raise UnauthorizedError("Invalid dev token", headers={"WWW-Authenticate": "Bearer"})
    user = await db.scalar(
        select(AppUser).where(AppUser.email == DEV_USER_EMAIL, AppUser.is_active.is_(True))
    )
    if user is None:
        raise UnauthorizedError(
            "Dev user is not seeded; run `agridrone db seed`",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUserDep = Annotated[AppUser, Depends(get_current_user)]
