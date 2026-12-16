"""Model LLM podany przez użytkownika strony dla jednego zapytania (``X-LLM-*``).

Endpoint ustawia konfigurację w ``ContextVar``; zadania ``asyncio`` dziedziczą kontekst,
więc każdy etap sprawdzania (ekstrakcja, dopasowania, analiza wejścia, werdykt) widzi ją
przez ``current()`` i używa zamiast ``FREELLM_*``. Konfiguracja nigdy nie trafia do
``os.environ`` (wspólne dla wszystkich zapytań procesu) ani do logów.

Moduł nie ma zależności: importują go też pakiety z ``analysis/``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

# Ollama i inne lokalne serwery nie wymagają klucza, a klient OpenAI pustego nie przyjmie.
PLACEHOLDER_API_KEY = "no-key"


@dataclass(frozen=True)
class UserLlm:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    # None: wartość serwera (LLM_REASONING_EFFORT); "off": nie wysyłaj parametru.
    reasoning_effort: str | None = None

    @property
    def client_api_key(self) -> str:
        return self.api_key or PLACEHOLDER_API_KEY

    def __repr__(self) -> str:  # klucz nigdy w repr (logi, tracebacki)
        return f"UserLlm(base_url={self.base_url!r}, model={self.model!r}, api_key=***)"


_current: ContextVar[UserLlm | None] = ContextVar("user_llm", default=None)


def current() -> UserLlm | None:
    """Model użytkownika dla bieżącego zapytania albo ``None`` (konfiguracja serwera)."""
    return _current.get()


@contextmanager
def use(config: UserLlm | None) -> Iterator[None]:
    """Ustaw model użytkownika na czas bloku (``None``: konfiguracja serwera)."""
    token = _current.set(config)
    try:
        yield
    finally:
        _current.reset(token)


def secret() -> str | None:
    """Klucz bieżącego użytkownika (do maskowania w logach)."""
    config = _current.get()
    return config.api_key if config and len(config.api_key) >= 6 else None


def mask_secret(text: str) -> str:
    """``text`` bez klucza bieżącego użytkownika (także jego fragmentów z komunikatów błędów)."""
    key = secret()
    if not key or not text:
        return text
    text = text.replace(key, "***")
    # Dostawcy cytują klucz skrócony, np. "sk-abc...wxyz" / "sk-abc***wxyz".
    if len(key) >= 12:
        text = text.replace(key[:8], "***").replace(key[-6:], "***")
    return text


def error_kind(exc: BaseException) -> str:
    """Nazwa wyjątku; dla opakowanego błędu klienta OpenAI nazwa tego błędu.

    Etapy opakowują wyjątki ``openai`` we własne (``AnalysisError``, ``LLMError``), a po
    nazwie z łańcucha przyczyn widać, czy winny jest klucz, model czy limit zapytań.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < 8:
        seen.add(id(current))
        if type(current).__module__.split(".", 1)[0] == "openai":
            return type(current).__name__
        current = current.__cause__ or current.__context__
    return type(exc).__name__
