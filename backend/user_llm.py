"""Własny model użytkownika strony: nagłówki ``X-LLM-*``, walidacja, presety i kody błędów.

Strona demo nie musi mieć klucza LLM na serwerze: użytkownik podaje w przeglądarce adres
API zgodnego z OpenAI, model i klucz, a frontend dokłada je do każdego zapytania jako
nagłówki (nie w adresie: logi dostępu zapisują query string). Serwer niczego nie zapisuje.

Włączane przez ``USER_LLM=on`` (domyślnie wyłączone: nagłówki są ignorowane).
``USER_LLM_ALLOW_PRIVATE=true`` dopuszcza ``http://`` i adresy prywatne (lokalna Ollama przy
backendzie uruchomionym na tym samym komputerze); bez tego adres API musi być publiczny,
żeby nikt nie użył serwera do zapytań w jego sieć wewnętrzną (SSRF).
"""

from __future__ import annotations

import asyncio
import os
import re
import socket
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from articleScraping.safe_http import is_public_address, resolve_host
from llm_override import UserLlm

HEADER_BASE_URL = "X-LLM-Base-URL"
HEADER_MODEL = "X-LLM-Model"
HEADER_API_KEY = "X-LLM-API-Key"
HEADER_REASONING = "X-LLM-Reasoning-Effort"
HEADERS = (HEADER_BASE_URL, HEADER_MODEL, HEADER_API_KEY, HEADER_REASONING)

# Ten sam wzorzec nazwy modelu co w panelu admina (admin/runtime.py).
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,128}$")
MAX_API_KEY = 512
MAX_BASE_URL = 300
REASONING_VALUES = ("off", "none", "minimal", "low", "medium", "high")

# Jedno sprawdzenie to kilkanaście zapytań do modelu w ciągu kilkudziesięciu sekund
# (etapy równolegle, werdykt per twierdzenie z VERDICT_CONCURRENCY=3, ponowienia).
RECOMMENDED_RPM = {"min": 15, "best": 24}


class UserLlmError(Exception):
    """Błędna konfiguracja modelu w nagłówkach (odpowiedź w formacie błędów API)."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def _flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "tak"}


def enabled() -> bool:
    return _flag("USER_LLM")


def allow_private() -> bool:
    return _flag("USER_LLM_ALLOW_PRIVATE")


def _invalid(message: str) -> UserLlmError:
    return UserLlmError(422, "invalid_llm_config", message)


def _normalize_base_url(raw: str) -> tuple[str, str, int]:
    """(adres bez końcowego ``/``, host, port) albo ``UserLlmError``."""
    value = raw.strip()
    if not value or len(value) > MAX_BASE_URL or any(c.isspace() for c in value):
        raise _invalid("Podaj poprawny adres API modelu.")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise _invalid("Podaj poprawny adres API modelu.") from None
    schemes = ("https", "http") if allow_private() else ("https",)
    if parts.scheme not in schemes:
        raise _invalid("Adres API modelu musi zaczynać się od https://.")
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise _invalid("Podaj adres API bez loginu, parametrów i fragmentu.")
    path = parts.path.rstrip("/")
    url = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    return url, parts.hostname, port or (443 if parts.scheme == "https" else 80)


async def validate_base_url(raw: str) -> str:
    """Adres API do użycia; publiczny, chyba że ``USER_LLM_ALLOW_PRIVATE``."""
    url, host, port = _normalize_base_url(raw)
    if allow_private():
        return url
    try:
        async with asyncio.timeout(5):
            addresses = await resolve_host(host, port)
    except (TimeoutError, OSError, socket.gaierror):
        raise UserLlmError(422, "llm_unreachable", "Nie można odnaleźć adresu API modelu.") from None
    if not addresses or not all(is_public_address(address) for address in addresses):
        raise UserLlmError(
            422,
            "llm_unsafe_url",
            "Adres API modelu musi być publiczny (lokalny serwer, np. Ollama, działa tylko "
            "z backendem uruchomionym na tym samym komputerze).",
        )
    return url


def _header(headers: Mapping[str, str], name: str) -> str:
    return (headers.get(name) or "").strip()


async def from_headers(headers: Mapping[str, str]) -> UserLlm | None:
    """Model z nagłówków ``X-LLM-*``; ``None``, gdy funkcja wyłączona albo brak nagłówków."""
    if not enabled():
        return None
    base_url = _header(headers, HEADER_BASE_URL)
    model = _header(headers, HEADER_MODEL)
    api_key = _header(headers, HEADER_API_KEY)
    effort = _header(headers, HEADER_REASONING).lower()
    if not (base_url or model or api_key):
        return None
    if not base_url or not model:
        raise _invalid("Podaj adres API i nazwę modelu.")
    if not MODEL_RE.fullmatch(model):
        raise _invalid("Nazwa modelu zawiera niedozwolone znaki.")
    if len(api_key) > MAX_API_KEY or any(c.isspace() or not c.isprintable() for c in api_key):
        raise _invalid("Klucz API ma niepoprawny format.")
    if effort and effort not in REASONING_VALUES:
        raise _invalid("Nieznany poziom rozumowania.")
    return UserLlm(
        base_url=await validate_base_url(base_url),
        model=model,
        api_key=api_key,
        reasoning_effort=effort or None,
    )


# --- kody błędów ------------------------------------------------------------------------------

# Nazwa wyjątku (``PartError.kind``, także z łańcucha przyczyn) -> (status HTTP, kod API).
_ERROR_CODES: dict[str, tuple[int, str]] = {
    "AuthenticationError": (502, "llm_auth_failed"),
    "PermissionDeniedError": (502, "llm_auth_failed"),
    "NotFoundError": (502, "llm_model_not_found"),
    "RateLimitError": (429, "llm_rate_limited"),
    "APIConnectionError": (502, "llm_unreachable"),
    "APITimeoutError": (504, "analysis_timeout"),
    "BadRequestError": (502, "llm_bad_request"),
    "UnprocessableEntityError": (502, "llm_bad_request"),
    "InternalServerError": (502, "llm_provider_error"),
    "AnalysisConfigurationError": (503, "llm_not_configured"),
    "LLMConfigurationError": (503, "llm_not_configured"),
}

MESSAGES = {
    "llm_auth_failed": "The language model provider rejected the API key.",
    "llm_model_not_found": "The language model provider does not know this model.",
    "llm_rate_limited": "The language model rate limit was exceeded.",
    "llm_unreachable": "The language model API could not be reached.",
    "llm_bad_request": "The language model rejected the request.",
    "llm_provider_error": "The language model provider returned an error.",
    "llm_not_configured": "No language model is configured.",
    "analysis_timeout": "The analysis exceeded its time limit.",
}


def classify_llm_error(kind: str) -> tuple[int, str] | None:
    """(status, kod) dla błędu modelu o nazwie ``kind`` albo ``None`` (inny błąd)."""
    return _ERROR_CODES.get(kind)


# --- presety dostawców ------------------------------------------------------------------------

# Modele to podpowiedzi; aktualną listę daje przycisk „Pobierz listę modeli” (GET /models).
PRESETS: list[dict[str, Any]] = [
    {
        "id": "gemini",
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "models": ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"],
        "key_url": "https://aistudio.google.com/apikey",
        "key_required": True,
        "note": "Darmowy klucz z Google AI Studio. Darmowy plan ma niskie limity zapytań na "
        "minutę (zwykle 10–15), co może nie wystarczyć na pełne sprawdzenie.",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-6.2-sol",
        "models": ["gpt-6.2-sol", "gpt-4.1-mini", "gpt-4o-mini"],
        "key_url": "https://platform.openai.com/api-keys",
        "key_required": True,
        "note": "gpt-6.2-sol nie działa bez rozumowania; backend sam przejdzie na poziom "
        "„Niski” po pierwszym błędzie.",
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-haiku-5-5",
        "models": ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"],
        "key_url": "https://platform.claude.com/settings/keys",
        "key_required": True,
        "note": "Przez warstwę zgodności z OpenAI.",
    },
    {
        "id": "groq",
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "models": ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "qwen/qwen3-32b"],
        "key_url": "https://console.groq.com/keys",
        "key_required": True,
        "note": "Darmowy plan z limitem ok. 30 zapytań na minutę.",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
        "models": ["google/gemini-2.5-flash", "openai/gpt-4.1-mini", "anthropic/claude-haiku-5-5"],
        "key_url": "https://openrouter.ai/keys",
        "key_required": True,
        "note": "Jeden klucz do modeli wielu dostawców.",
    },
    {
        "id": "mistral",
        "label": "Mistral",
        "base_url": "https://api.mistral.ai/v1",
        "default_model": "mistral-small-latest",
        "models": ["mistral-small-latest", "mistral-medium-latest", "mistral-large-latest"],
        "key_url": "https://console.mistral.ai/api-keys",
        "key_required": True,
        "note": "",
    },
    {
        "id": "ollama",
        "label": "Ollama (lokalnie)",
        "base_url": "http://localhost:11434/v1",
        "default_model": "qwen3:14b",
        "models": ["qwen3:14b", "llama3.1:8b", "gemma3:12b"],
        "key_url": "https://ollama.com/download",
        "key_required": False,
        "note": "Działa tylko z backendem uruchomionym na tym samym komputerze albo z Ollamą "
        "wystawioną publicznie przez HTTPS. Małe modele często psują format odpowiedzi.",
    },
    {
        "id": "custom",
        "label": "Inny (zgodny z OpenAI)",
        "base_url": "",
        "default_model": "",
        "models": [],
        "key_url": "",
        "key_required": False,
        "note": "Dowolne API zgodne z OpenAI Chat Completions.",
    },
]
