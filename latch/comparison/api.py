"""Stateless comparison route, mounted by both the normal API and a standalone dev app."""

from collections.abc import Callable, Coroutine
from math import ceil
from typing import Any

import anyio
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.routing import APIRoute

from latch.api.errors import ApiError, install_error_handlers
from latch.api.ratelimit import IpBucket
from latch.config import get_settings
from latch.extraction.errors import ConverterUnavailable, UnreadableDocument

from .schema import MAX_BODY_BYTES, ComparisonRequest, ComparisonResult
from .semantic import ModelUnavailable
from .service import ComparisonError, ComparisonService

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class BoundedRoute(APIRoute):
    """Limit streamed body bytes before JSON/Pydantic parsing, including chunked requests."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def limited(request: Request) -> Response:
            # Browsers send JSON only after a same-origin call or a successful CORS preflight.
            # No CORS opt-in here. Do not compare Host with Origin: Next rewrites Host.
            if request.headers.get("sec-fetch-site") == "cross-site":
                raise ApiError(
                    403, "comparison_origin", "Open comparison from this website.", headers=NO_STORE
                )
            if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
                raise ApiError(
                    415, "invalid_request", "Use a JSON comparison request.", headers=NO_STORE
                )
            bucket = getattr(request.app.state, "comparison_bucket", None)
            if bucket is None:
                bucket = request.app.state.comparison_bucket = IpBucket(30)
            wait = bucket.take(request.client.host if request.client else "unknown")
            if wait is not None:
                raise ApiError(
                    429,
                    "rate_limited",
                    "Try again later.",
                    headers={**NO_STORE, "Retry-After": str(ceil(wait))},
                )
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise ApiError(
                        413, "comparison_too_large", "Use files up to 10 MB each.", headers=NO_STORE
                    )
                body.extend(chunk)
            request._body = bytes(body)
            response = await original(request)
            response.headers.update(NO_STORE)
            return response

        return limited


router = APIRouter(prefix="/v1/comparisons", tags=["comparisons"], route_class=BoundedRoute)


@router.post("", response_model=ComparisonResult, name="compare_leases")
async def compare_leases(body: ComparisonRequest, request: Request) -> ComparisonResult:
    """Compare old/new files in memory; never creates a case, cookie, job or database row."""
    service = getattr(request.app.state, "comparison_service", None)
    if service is None:
        settings = getattr(request.app.state, "settings", None) or get_settings()
        service = request.app.state.comparison_service = ComparisonService(settings.extraction)
    if not service.lock.acquire(blocking=False):
        raise ApiError(
            429,
            "comparison_busy",
            "Another comparison is running. Try again shortly.",
            headers={**NO_STORE, "Retry-After": "3"},
        )
    try:
        return await anyio.to_thread.run_sync(service.compare, body)
    except ModelUnavailable as exc:
        raise ApiError(
            503,
            "comparison_model_unavailable",
            "Comparison is not ready on this server.",
            headers=NO_STORE,
        ) from exc
    except ConverterUnavailable as exc:
        raise ApiError(
            503,
            "comparison_converter_unavailable",
            "Word conversion is unavailable. Export both files as PDF.",
            headers=NO_STORE,
        ) from exc
    except UnreadableDocument as exc:
        raise ApiError(
            422,
            "comparison_unreadable",
            "A file could not be read. Use a readable file with no more than 20 pages.",
            headers=NO_STORE,
        ) from exc
    except ComparisonError as exc:
        raise ApiError(
            422,
            str(exc),
            "A file could not be compared. Check the format and page limits.",
            headers=NO_STORE,
        ) from exc
    finally:
        service.lock.release()


def create_app() -> FastAPI:
    """Standalone comparison-only app for development; no database or paid API startup."""
    app = FastAPI(title="Latch comparison", redoc_url=None)
    install_error_handlers(app)
    app.include_router(router)
    return app


app = create_app()
