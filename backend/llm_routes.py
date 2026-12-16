"""``/api/llm``: okno „Podłącz model AI” na stronie (stan, test połączenia, lista modeli).

Test i lista modeli używają tych samych nagłówków ``X-LLM-*`` co ``/api/check``; klucz
idzie tylko do wskazanego dostawcy. Odpowiedź podaje kod wyniku, nigdy treści od dostawcy.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

import user_llm
from fastapi import APIRouter, Request, Response
from llm_compat import create_chat_completion, reasoning_effort
from llm_override import UserLlm, error_kind, use
from observability.context import current_request_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/llm", tags=["llm"])

TEST_TIMEOUT_S = 20.0
MODELS_TIMEOUT_S = 10.0
MAX_MODELS = 500
# Test i lista modeli to pojedyncze zapytania do dostawcy; limit chroni serwer przed
# użyciem jako masowego „sprawdzacza” kluczy.
_probe_slots = asyncio.Semaphore(4)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

_TEST_MESSAGES = [
    {
        "role": "system",
        "content": 'Odpowiadasz wyłącznie obiektem JSON. Zwróć dokładnie: {"ok": true}',
    },
    {"role": "user", "content": "Test połączenia. Zwróć obiekt JSON."},
]


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


def _server_configured() -> bool:
    """Czy serwer ma własny model (``FREELLM_API_KEY`` albo klucz z panelu admina)."""
    from textAnalysis.settings import Settings

    with use(None):
        return bool(Settings.from_environment().freellm_api_key)


async def _required(request: Request) -> UserLlm:
    if not user_llm.enabled():
        raise user_llm.UserLlmError(
            403, "user_llm_disabled", "Własny model jest wyłączony na tym serwerze."
        )
    config = await user_llm.from_headers(request.headers)
    if config is None:
        raise user_llm.UserLlmError(422, "invalid_llm_config", "Podaj adres API i nazwę modelu.")
    return config


def _client(config: UserLlm, timeout: float):
    from openai import AsyncOpenAI

    return AsyncOpenAI(
        api_key=config.client_api_key, base_url=config.base_url, timeout=timeout, max_retries=0
    )


def _failure_code(exc: BaseException) -> str:
    kind = error_kind(exc)
    if isinstance(exc, TimeoutError):
        return "llm_timeout"
    classified = user_llm.classify_llm_error(kind)
    if classified is None:
        return "llm_provider_error"
    code = classified[1]
    return "llm_timeout" if code == "analysis_timeout" else code


def _is_json_object(content: str) -> bool:
    text = _THINK.sub("", content or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return False
    try:
        return isinstance(json.loads(text[start : end + 1]), dict)
    except json.JSONDecodeError:
        return False


@router.get("/status")
async def status(response: Response) -> dict[str, Any]:
    """Czy strona pozwala podać własny model i czy serwer ma swój (bez niego trzeba podać)."""
    _no_store(response)
    enabled = user_llm.enabled()
    return {
        "user_config": enabled,
        "server_configured": _server_configured(),
        "allow_private": user_llm.allow_private() if enabled else False,
        "recommended_rpm": user_llm.RECOMMENDED_RPM,
        "presets": user_llm.PRESETS if enabled else [],
    }


@router.post("/test")
async def test(request: Request, response: Response) -> dict[str, Any]:
    """Jedno małe zapytanie do modelu: czy klucz, model i format JSON działają."""
    _no_store(response)
    config = await _required(request)
    started = time.perf_counter()
    async with _probe_slots:
        client = _client(config, TEST_TIMEOUT_S)
        try:
            with use(config):
                async with asyncio.timeout(TEST_TIMEOUT_S + 5):
                    reply = await create_chat_completion(
                        client,
                        model=config.model,
                        messages=_TEST_MESSAGES,
                        temperature=0,
                        reasoning_effort=reasoning_effort(),
                    )
        except Exception as exc:  # noqa: BLE001 - wynik testu, nie błąd serwera
            code = _failure_code(exc)
            logger.info(
                "llm_test request_id=%s ok=false code=%s error_type=%s",
                current_request_id(),
                code,
                error_kind(exc),
            )
            return {"ok": False, "code": code, "latency_ms": _ms(started)}
        finally:
            await client.close()
    content = reply.choices[0].message.content if reply.choices else ""
    ok = _is_json_object(content or "")
    logger.info("llm_test request_id=%s ok=%s", current_request_id(), ok)
    return {
        "ok": ok,
        "code": None if ok else "llm_no_json",
        "latency_ms": _ms(started),
        "model": getattr(reply, "model", None) or config.model,
    }


@router.post("/models")
async def models(request: Request, response: Response) -> dict[str, Any]:
    """Modele zgłaszane przez dostawcę (``GET /models``); pusta lista z kodem przy błędzie."""
    _no_store(response)
    config = await _required(request)
    async with _probe_slots:
        client = _client(config, MODELS_TIMEOUT_S)
        try:
            async with asyncio.timeout(MODELS_TIMEOUT_S + 5):
                page = await client.models.list()
            ids = sorted({str(model.id) for model in page.data if getattr(model, "id", None)})
        except Exception as exc:  # noqa: BLE001 - dostawca bez /models albo zły klucz
            return {"models": [], "code": _failure_code(exc)}
        finally:
            await client.close()
    # Gemini zwraca "models/gemini-…"; API czatu przyjmuje nazwę bez przedrostka.
    ids = sorted({i.removeprefix("models/") for i in ids})
    return {"models": ids[:MAX_MODELS], "code": None}


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
