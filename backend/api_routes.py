"""Browser-facing synchronous verification and result-feedback endpoints."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from api_adapter import InvalidVerificationResult, VerificationFailed, to_check_response
from api_models import (
    CheckRequest,
    CheckResponse,
    CustomLLMConfig,
    ErrorDetail,
    ErrorResponse,
    ReportRequest,
)
from articleScraping.safe_http import is_public_address, resolve_host
from articleScraping.url_validation import InvalidUrlError, validate_url
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from llm_runtime import LLMConfig, create_llm_client, use_llm_config
from observability.context import current_request_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["checks"])

VerificationRunner = Callable[[str], Awaitable[object]]
# Trasy panelu admina zamontowane w tej samej aplikacji (admin.api.mount_admin).
PANEL_PREFIXES = ("/api/admin",)
UrlValidator = Callable[[str], Awaitable[str]]


class ApiFailure(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


async def _validate_public_url(url: str) -> str:
    try:
        canonical = validate_url(url)
        parts = urlsplit(canonical)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "https" else 80)
        async with asyncio.timeout(5):
            addresses = await resolve_host(host, port)
    except TimeoutError:
        raise ApiFailure(422, "url_unavailable", "The website address could not be resolved.") from None
    except InvalidUrlError:
        raise ApiFailure(422, "invalid_url", "Provide a valid public HTTP(S) URL.") from None
    except (OSError, socket.gaierror):
        raise ApiFailure(422, "url_unavailable", "The website address could not be resolved.") from None

    if not addresses or not all(is_public_address(address) for address in addresses):
        raise ApiFailure(422, "unsafe_url", "The website address is not publicly accessible.")
    return canonical


async def _validate_llm_base_url(url: str) -> tuple[str, str]:
    try:
        canonical = validate_url(url)
        parts = urlsplit(canonical)
        if parts.scheme != "https" or parts.query:
            raise InvalidUrlError("LLM endpoint must use HTTPS and have no query string")
        host = parts.hostname or ""
        async with asyncio.timeout(5):
            addresses = await resolve_host(host, 443)
    except TimeoutError:
        raise ApiFailure(422, "invalid_llm_config", "Adres usługi AI jest niedostępny.") from None
    except InvalidUrlError:
        raise ApiFailure(
            422, "invalid_llm_config", "Podaj publiczny adres HTTPS usługi AI."
        ) from None
    except (OSError, socket.gaierror):
        raise ApiFailure(422, "invalid_llm_config", "Nie udało się sprawdzić adresu usługi AI.") from None

    if not addresses or not all(is_public_address(address) for address in addresses):
        raise ApiFailure(422, "invalid_llm_config", "Adres usługi AI nie jest publicznie dostępny.")
    return canonical, addresses[0]


def _is_bare_url(text: str) -> bool:
    candidate = text.strip()
    return candidate.startswith(("http://", "https://")) and not any(c.isspace() for c in candidate)


async def _run_verification(text: str) -> object:
    """Run the cancellable verification job under the public request deadline."""
    from verification import start

    timeout_seconds = float(os.getenv("CHECK_TIMEOUT_SECONDS", "360"))
    job = start(text)
    try:
        async with asyncio.timeout(timeout_seconds):
            return await job.report()
    except TimeoutError:
        job.cancel()
        raise ApiFailure(504, "analysis_timeout", "The analysis exceeded its time limit.") from None
    except asyncio.CancelledError:
        job.cancel()
        raise


@router.get("/health", include_in_schema=False)
async def health(request: Request) -> dict[str, str]:
    await request.app.state.store.health_check()
    return {"status": "ok"}


@router.get("/check", response_model=CheckResponse, response_model_exclude_none=True)
async def check(
    request: Request,
    http_response: Response,
    text: Annotated[str, Query(min_length=1, max_length=15_000)],
) -> CheckResponse:
    return await _check(request, http_response, text)


@router.post("/check", response_model=CheckResponse, response_model_exclude_none=True)
async def check_with_llm(
    request: Request, http_response: Response, body: CheckRequest
) -> CheckResponse:
    base_url, resolved_address = await _validate_llm_base_url(body.llm.base_url)
    llm_config = LLMConfig(
        api_key=body.llm.api_key,
        base_url=base_url,
        model=body.llm.model,
        resolved_address=resolved_address,
    )
    return await _check(request, http_response, body.text, llm_config)


async def _check(
    request: Request,
    http_response: Response,
    text: str,
    llm_config: LLMConfig | None = None,
) -> CheckResponse:
    verifier: VerificationRunner = request.app.state.verification_runner
    semaphore: asyncio.Semaphore = request.app.state.check_semaphore
    journal = getattr(request.app.state, "journal", None)
    result_id = uuid4()
    journal_id: str | None = None
    try:
        if semaphore.locked():
            raise ApiFailure(503, "analysis_busy", "The service is temporarily busy.") from None
        await semaphore.acquire()
        try:
            if not text.strip():
                raise ApiFailure(422, "invalid_request", "Provide non-empty text or a URL.")
            input_text = text
            input_type = "text"
            if _is_bare_url(input_text):
                validator: UrlValidator = request.app.state.url_validator
                input_text = await validator(input_text.strip())
                input_type = "url"
            elif input_text.strip().startswith(("http://", "https://")):
                raise ApiFailure(422, "invalid_url", "Submit a URL by itself or provide plain text.")

            if journal is not None:
                # Dziennik panelu admina: blokady, treści niebezpieczne, luki, dezinformacja.
                decision = await journal.screen(
                    request, input_text, query_id=result_id.hex, request_id=current_request_id()
                )
                if decision is not None:
                    journal_id = decision.query_id
                    if not decision.allowed:
                        journal_id = None  # odmowa jest już zapisana w dzienniku
                        raise _refusal(decision.reason)

            if llm_config is None:
                report = await verifier(input_text)
            else:
                async with use_llm_config(llm_config):
                    report = await verifier(input_text)
            check_response = to_check_response(
                report,
                result_id=str(result_id),
                input_type=input_type,
            )
        finally:
            semaphore.release()
    except VerificationFailed as exc:
        # Which stage failed and the exception type only: never the submitted text or message.
        logger.warning(
            "analysis_part_failed request_id=%s part=%s kind=%s",
            current_request_id(),
            exc.part,
            exc.kind,
        )
        await _journal_failure(journal, journal_id, f"{exc.part}:{exc.kind}")
        if exc.kind.lower() == "timeout":
            raise ApiFailure(504, "analysis_timeout", "The analysis exceeded its time limit.") from None
        raise ApiFailure(502, "analysis_failed", "The analysis could not be completed.") from None
    except InvalidVerificationResult:
        await _journal_failure(journal, journal_id, "invalid_analysis_result")
        raise ApiFailure(502, "invalid_analysis_result", "The analysis returned an invalid result.") from None
    except ApiFailure as exc:
        await _journal_failure(journal, journal_id, exc.code)
        raise
    except Exception as exc:  # noqa: BLE001 - keep provider details out of public responses
        logger.error(
            "analysis_failed request_id=%s error_type=%s",
            current_request_id(),
            type(exc).__name__,
        )
        await _journal_failure(journal, journal_id, "analysis_failed")
        raise ApiFailure(502, "analysis_failed", "The analysis could not be completed.") from None

    if journal is not None and journal_id is not None:
        await journal.complete(journal_id, check_response, report)
    try:
        await request.app.state.store.record_result(result_id, input_type)
    except Exception as exc:  # noqa: BLE001 - a result is not reportable until persisted
        logger.error(
            "result_persistence_failed request_id=%s error_type=%s",
            current_request_id(),
            type(exc).__name__,
        )
        raise ApiFailure(503, "storage_unavailable", "The result could not be stored.") from None
    http_response.headers["Cache-Control"] = "no-store"
    http_response.headers["Referrer-Policy"] = "no-referrer"
    return check_response


@router.post("/llm/test")
async def test_llm_connection(
    body: CustomLLMConfig, http_response: Response
) -> dict[str, str]:
    base_url, resolved_address = await _validate_llm_base_url(body.base_url)
    client = create_llm_client(
        LLMConfig(
            api_key=body.api_key,
            base_url=base_url,
            model=body.model,
            resolved_address=resolved_address,
        ),
        timeout=15,
        max_retries=0,
    )
    try:
        await client.chat.completions.create(
            model=body.model,
            messages=[{"role": "user", "content": "Odpowiedz jednym słowem: OK"}],
            max_tokens=8,
        )
    except Exception as exc:
        logger.info("llm_connection_test_failed error_type=%s", type(exc).__name__)
        raise ApiFailure(
            422,
            "llm_connection_failed",
            "Nie udało się połączyć. Sprawdź adres, nazwę modelu i klucz API.",
        ) from None
    finally:
        await client.close()
    http_response.headers["Cache-Control"] = "no-store"
    http_response.headers["Referrer-Policy"] = "no-referrer"
    return {"status": "ok"}


def _refusal(reason: str | None) -> ApiFailure:
    if reason == "uzytkownik_zablokowany":
        return ApiFailure(
            403, "user_blocked", "Checks from this client are temporarily suspended."
        )
    return ApiFailure(
        422, "request_refused", "This request asks for harmful instructions and was not checked."
    )


async def _journal_failure(journal, journal_id: str | None, code: str) -> None:
    if journal is not None and journal_id is not None:
        await journal.fail(journal_id, code)


@router.post("/check/{result_id}/report", status_code=204)
async def report_check(result_id: UUID, body: ReportRequest, request: Request) -> Response:
    try:
        saved = await request.app.state.store.save_report(
            result_id,
            body.reason,
            body.comment,
        )
    except Exception as exc:  # noqa: BLE001 - do not expose database details
        logger.error(
            "report_persistence_failed request_id=%s error_type=%s",
            current_request_id(),
            type(exc).__name__,
        )
        raise ApiFailure(503, "storage_unavailable", "The report could not be stored.") from None
    if not saved:
        raise ApiFailure(404, "result_not_found", "The result was not found or has expired.")
    journal = getattr(request.app.state, "journal", None)
    if journal is not None:
        from admin.web import query_id_for

        await journal.report(query_id_for(result_id), body.reason, body.comment)
    return Response(status_code=204)


def install_error_handlers(app) -> None:
    @app.exception_handler(ApiFailure)
    async def handle_api_failure(_request: Request, exc: ApiFailure) -> JSONResponse:
        body = ErrorResponse(
            error=ErrorDetail(code=exc.code, message=exc.message),
            request_id=current_request_id(),
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(exclude_none=True),
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        if request.url.path.startswith(PANEL_PREFIXES):
            # Panel admina pokazuje komunikaty walidacji FastAPI ({"detail": [...]}).
            from fastapi.exception_handlers import request_validation_exception_handler

            return await request_validation_exception_handler(request, exc)
        body = ErrorResponse(
            error=ErrorDetail(code="invalid_request", message="The request is invalid."),
            request_id=current_request_id(),
        )
        return JSONResponse(
            status_code=422,
            content=body.model_dump(exclude_none=True),
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_api_error request_id=%s error_type=%s",
            current_request_id(),
            type(exc).__name__,
        )
        body = ErrorResponse(
            error=ErrorDetail(code="internal_error", message="The request could not be completed."),
            request_id=current_request_id(),
        )
        return JSONResponse(
            status_code=500,
            content=body.model_dump(exclude_none=True),
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
