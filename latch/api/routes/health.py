"""GET /healthz."""

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

import latch
from latch.db.session import transaction

from ..deps import SmDep

router = APIRouter(tags=["health"])


class Health(BaseModel):
    ok: bool
    version: str


@router.get("/healthz", name="healthz")
async def healthz(sm: SmDep) -> Health:
    async with transaction(sm) as s:
        await s.execute(text("SELECT 1"))
    return Health(ok=True, version=latch.__version__)
