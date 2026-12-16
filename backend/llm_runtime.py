"""Per-request LLM credentials; never written to process environment or storage."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
from openai import AsyncOpenAI


@dataclass(frozen=True, repr=False)
class LLMConfig:
    api_key: str
    base_url: str
    model: str
    resolved_address: str


@dataclass
class _RequestLLM:
    config: LLMConfig
    clients: list[Any] = field(default_factory=list)


_request_llm: ContextVar[_RequestLLM | None] = ContextVar("request_llm", default=None)


class _PinnedTransport(httpx.AsyncBaseTransport):
    def __init__(self, base_url: str, resolved_address: str):
        parts = urlsplit(base_url)
        self.host = parts.hostname or ""
        self.port = parts.port or 443
        self.resolved_address = resolved_address
        self.transport = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request_port = request.url.port or (443 if request.url.scheme == "https" else 80)
        if request.url.host != self.host or request_port != self.port:
            raise httpx.RequestError(
                "LLM request attempted to use an unexpected host.", request=request
            )
        request.url = request.url.copy_with(host=self.resolved_address)
        request.headers["Host"] = self.host
        request.extensions["sni_hostname"] = self.host
        return await self.transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self.transport.aclose()


def create_llm_client(
    config: LLMConfig, *, timeout: float = 30, max_retries: int = 2
) -> AsyncOpenAI:
    http_client = httpx.AsyncClient(
        transport=_PinnedTransport(config.base_url, config.resolved_address),
        follow_redirects=False,
    )
    return AsyncOpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
        timeout=timeout,
        max_retries=max_retries,
        http_client=http_client,
    )


def current_llm_config() -> LLMConfig | None:
    request_llm = _request_llm.get()
    return request_llm.config if request_llm else None


def register_request_llm_client(client: Any) -> None:
    request_llm = _request_llm.get()
    if request_llm:
        request_llm.clients.append(client)


@asynccontextmanager
async def use_llm_config(config: LLMConfig) -> AsyncIterator[None]:
    request_llm = _RequestLLM(config)
    token = _request_llm.set(request_llm)
    try:
        yield
    finally:
        try:
            for client in request_llm.clients:
                await client.close()
        finally:
            _request_llm.reset(token)
