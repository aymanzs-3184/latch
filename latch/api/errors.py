"""ApiError + handlers. Every non-2xx response is a ProblemDetail
(application/problem+json). Never echo submitted values or document text."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.status import HTTP_404_NOT_FOUND

from latch.contracts import ProblemDetail

PROBLEM_JSON = "application/problem+json"
log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str | None = None,
        *,
        headers: dict[str, str] | None = None,  # e.g. Retry-After on a 429
    ) -> None:
        super().__init__(code)
        self.status, self.code, self.title, self.detail = status, code, title, detail
        self.headers = headers


def problem(
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = ProblemDetail(title=title, status=status, code=code, detail=detail)
    return JSONResponse(
        body.model_dump(mode="json"), status_code=status, media_type=PROBLEM_JSON, headers=headers
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError) -> JSONResponse:
        return problem(e.status, e.code, e.title, e.detail, e.headers)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, e: RequestValidationError) -> JSONResponse:
        # Field paths only — never the submitted values.
        paths = sorted({".".join(str(p) for p in err.get("loc", ())) for err in e.errors()})
        return problem(422, "invalid_request", "Invalid request", ", ".join(paths) or None)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if e.status_code == HTTP_404_NOT_FOUND else "http_error"
        return problem(
            e.status_code, code, str(e.detail) if e.status_code == HTTP_404_NOT_FOUND else "Error"
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, e: Exception) -> JSONResponse:
        log.error("unhandled", extra={"error": type(e).__name__}, exc_info=e)
        return problem(500, "internal", "Something went wrong")
