"""FastAPI dependencies: settings, database session and dev authentication."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agridrone.core.config import Settings
from agridrone.core.constants import DEV_USER_EMAIL
from agridrone.core.errors import UnauthorizedError
from agridrone.db.models import AppUser
from agridrone.storage.filestore import LocalFileStore

bearer_scheme = HTTPBearer(
    scheme_name="DevToken",
    auto_error=False,
    description="Static dev token; set via AGRIDRONE_DEV_TOKEN. Accepted only in AGRIDRONE_ENV=dev.",
)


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
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Security(bearer_scheme),
    ] = None,
) -> AppUser:
    """Accept the static dev token only in the dev environment."""
    if credentials is None:
        raise UnauthorizedError("Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    token = credentials.credentials
    if credentials.scheme.lower() != "bearer" or not token:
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


def get_file_store(settings: SettingsDep) -> LocalFileStore:
    return LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())


FileStoreDep = Annotated[LocalFileStore, Depends(get_file_store)]
