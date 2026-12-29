"""FastAPI dependencies: settings, sessionmaker, Deps, the case cookie, rate limits."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.contracts import CASE_COOKIE
from latch.db import repo
from latch.jobs.wiring import Deps

from .errors import ApiError
from .ratelimit import IpBucket, client_ip, too_many

CASE_MAX_AGE_S = 30 * 24 * 3600


def get_settings_dep(request: Request) -> Settings:
    s: Settings = request.app.state.settings
    return s


def get_sm(request: Request) -> async_sessionmaker[AsyncSession]:
    sm: async_sessionmaker[AsyncSession] = request.app.state.sm
    return sm


def get_deps(request: Request) -> Deps:
    d: Deps = request.app.state.deps
    return d


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
SmDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_sm)]
DepsDep = Annotated[Deps, Depends(get_deps)]


async def current_case(request: Request, sm: SmDep) -> UUID:
    token = request.cookies.get(CASE_COOKIE)
    if token and (case_id := await repo.case_for_token(sm, token)):
        return case_id
    raise ApiError(401, "no_case", "Start by uploading a document.")


async def current_or_new_case(
    request: Request, response: Response, sm: SmDep, s: SettingsDep
) -> UUID:
    """Only POST /v1/documents uses this: creates a case (and cookie) if there is none."""
    token = request.cookies.get(CASE_COOKIE)
    if token and (case_id := await repo.case_for_token(sm, token)):
        return case_id
    case_id, token = await repo.create_case(sm)
    response.set_cookie(
        CASE_COOKIE,
        token,
        httponly=True,
        secure=s.api.cookie_secure,
        samesite="lax",
        max_age=CASE_MAX_AGE_S,
        path="/",
    )
    return case_id


CaseDep = Annotated[UUID, Depends(current_case)]
NewCaseDep = Annotated[UUID, Depends(current_or_new_case)]


async def limit_documents_per_ip(request: Request, s: SettingsDep) -> None:
    """Per-IP cap on new documents. A route dependency, so it runs before a case exists."""
    bucket: IpBucket = request.app.state.document_bucket
    wait = bucket.take(client_ip(request, s.api))
    if wait is not None:
        raise too_many(wait)
