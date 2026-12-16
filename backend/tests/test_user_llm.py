"""Własny model użytkownika strony (``X-LLM-*``): walidacja, izolacja zapytań, kody błędów."""

from __future__ import annotations

import asyncio
import importlib
import logging
from types import SimpleNamespace

import httpx
import llm_compat
import llm_override
import llm_routes
import openai
import pytest
import user_llm
from fastapi.testclient import TestClient
from llm_override import UserLlm, error_kind, mask_secret, use
from observability.logconfig import mask_text
from pydantic import BaseModel
from server import create_app
from test_browser_api import FakeStore, report

KEY = "sk-test-USERKEY-0123456789abcdef"
HEADERS = {
    "X-LLM-Base-URL": "https://api.example.com/v1/",
    "X-LLM-Model": "model-a",
    "X-LLM-API-Key": KEY,
}
CONFIG = UserLlm(base_url="https://api.example.com/v1", model="model-a", api_key=KEY)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("USER_LLM", "on")
    monkeypatch.delenv("USER_LLM_ALLOW_PRIVATE", raising=False)
    monkeypatch.setenv("ADMIN_MONITOR", "off")

    async def public(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(user_llm, "resolve_host", public)
    llm_compat.reset()
    yield
    llm_compat.reset()


def _resolver(monkeypatch, *addresses: str) -> None:
    async def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    monkeypatch.setattr(user_llm, "resolve_host", resolve)


# --- nagłówki i walidacja ---------------------------------------------------------------------


async def test_headers_are_ignored_when_the_feature_is_off(monkeypatch):
    monkeypatch.setenv("USER_LLM", "off")
    assert await user_llm.from_headers(HEADERS) is None


async def test_no_headers_means_server_configuration():
    assert await user_llm.from_headers({}) is None


async def test_headers_give_a_normalized_config():
    config = await user_llm.from_headers({**HEADERS, "X-LLM-Reasoning-Effort": "LOW"})
    assert config == UserLlm(
        base_url="https://api.example.com/v1", model="model-a", api_key=KEY, reasoning_effort="low"
    )
    assert KEY not in repr(config)


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({"X-LLM-Model": "model-a"}, "invalid_llm_config"),
        ({**HEADERS, "X-LLM-Model": "model a; rm"}, "invalid_llm_config"),
        ({**HEADERS, "X-LLM-Base-URL": "ftp://api.example.com"}, "invalid_llm_config"),
        ({**HEADERS, "X-LLM-Base-URL": "http://api.example.com/v1"}, "invalid_llm_config"),
        ({**HEADERS, "X-LLM-Base-URL": "https://u:p@api.example.com/v1"}, "invalid_llm_config"),
        ({**HEADERS, "X-LLM-API-Key": "a b"}, "invalid_llm_config"),
        ({**HEADERS, "X-LLM-Reasoning-Effort": "ultra"}, "invalid_llm_config"),
    ],
)
async def test_invalid_headers_are_rejected(headers, code):
    with pytest.raises(user_llm.UserLlmError) as caught:
        await user_llm.from_headers(headers)
    assert caught.value.code == code
    assert caught.value.status_code == 422


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "10.0.0.5", "::1"])
async def test_private_api_addresses_are_refused(monkeypatch, address):
    _resolver(monkeypatch, address)
    with pytest.raises(user_llm.UserLlmError) as caught:
        await user_llm.from_headers(HEADERS)
    assert caught.value.code == "llm_unsafe_url"


async def test_private_addresses_allowed_for_a_local_backend(monkeypatch):
    monkeypatch.setenv("USER_LLM_ALLOW_PRIVATE", "true")
    _resolver(monkeypatch, "127.0.0.1")
    config = await user_llm.from_headers(
        {"X-LLM-Base-URL": "http://localhost:11434/v1", "X-LLM-Model": "qwen3:14b"}
    )
    assert config is not None
    assert config.base_url == "http://localhost:11434/v1"
    assert config.client_api_key == llm_override.PLACEHOLDER_API_KEY


# --- konfiguracja etapów ----------------------------------------------------------------------


def test_user_config_overrides_every_settings_reader(monkeypatch):
    from textAnalysis.settings import Settings as TextSettings
    from verification import _analysis

    _analysis.add_paths()
    verdict_config = importlib.import_module("prawdowid_analysis.config")
    input_config = importlib.import_module("inputDataAnalysis.config")
    monkeypatch.setenv("FREELLM_API_KEY", "server-key")
    monkeypatch.setenv("FREELLM_MODEL", "server-model")
    monkeypatch.setenv("FREELLM_BASE_URL", "https://server.example/v1")

    assert TextSettings.from_environment().freellm_model == "server-model"
    assert input_config.user_settings() is None
    with use(CONFIG):
        text = TextSettings.from_environment()
        verdict = verdict_config.Settings.from_environment()
        data = input_config.user_settings()
        assert (text.freellm_api_key, text.freellm_base_url, text.freellm_model) == (
            KEY,
            CONFIG.base_url,
            "model-a",
        )
        assert (verdict.api_key, verdict.base_url, verdict.model) == (KEY, CONFIG.base_url, "model-a")
        assert data is not None and (data.api_key, data.model) == (KEY, "model-a")
        assert verdict_config.backend_model() == "model-a"
    assert TextSettings.from_environment().freellm_api_key == "server-key"


def test_reasoning_effort_from_the_user_config(monkeypatch):
    monkeypatch.setenv("LLM_REASONING_EFFORT", "none")
    with use(UserLlm(base_url="https://x.example", model="m", reasoning_effort="high")):
        assert llm_compat.reasoning_effort() == "high"
    with use(UserLlm(base_url="https://x.example", model="m", reasoning_effort="off")):
        assert llm_compat.reasoning_effort() is None
    with use(CONFIG):
        assert llm_compat.reasoning_effort() == "none"


async def test_context_is_isolated_between_concurrent_requests():
    seen: dict[str, str | None] = {}

    async def stage(name: str) -> None:
        await asyncio.sleep(0)
        config = llm_override.current()
        seen[name] = config.api_key if config else None

    async def request(name: str, config: UserLlm | None) -> None:
        with use(config):
            await asyncio.create_task(stage(name))

    await asyncio.gather(
        request("a", UserLlm(base_url="https://a.example", model="m", api_key="key-a")),
        request("b", UserLlm(base_url="https://b.example", model="m", api_key="key-b")),
        request("server", None),
    )
    assert seen == {"a": "key-a", "b": "key-b", "server": None}


class _Answer(BaseModel):
    ok: bool


def _bad_request() -> openai.BadRequestError:
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    return openai.BadRequestError(
        "json_schema not supported", response=httpx.Response(400, request=request), body=None
    )


async def test_input_analysis_uses_a_per_call_client_for_the_user(monkeypatch):
    from verification import _analysis

    _analysis.add_paths()
    llm = importlib.import_module("inputDataAnalysis.llm")
    closed: list[bool] = []
    formats: list[str] = []

    async def create(**kwargs):
        formats.append(kwargs["response_format"]["type"])
        if kwargs["response_format"]["type"] == "json_schema":
            raise _bad_request()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])

    async def close():
        closed.append(True)

    def fake_client(settings):
        return SimpleNamespace(
            base_url=settings.base_url,
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            close=close,
        )

    monkeypatch.setattr(llm, "_new_client", fake_client)
    monkeypatch.setattr(llm, "_json_schema_unsupported", set())
    before = dict(llm._clients)
    with use(CONFIG):
        answer = await llm.structured_call("system", "user", _Answer)
    assert answer.ok is True
    assert closed == [True]
    assert llm._clients == before  # klucz użytkownika nie zostaje w procesie
    # json_schema wyłączony tylko dla tego endpointu, nie dla serwera ani innych użytkowników.
    assert llm._json_schema_unsupported == {(CONFIG.base_url, "model-a")}
    assert formats == ["json_schema", "json_object"]


# --- logi i błędy -----------------------------------------------------------------------------


def test_user_key_is_masked_in_logs_and_messages():
    with use(CONFIG):
        assert KEY not in mask_text(f"Error code: 401 - Incorrect API key provided: {KEY}")
        assert KEY[-6:] not in mask_secret(f"key {KEY[:8]}...{KEY[-6:]}")
    assert "gsk_***" in mask_text("gsk_abcdefghijklmnop1234")


def test_error_kind_follows_the_openai_cause():
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    auth = openai.AuthenticationError(
        "bad key", response=httpx.Response(401, request=request), body=None
    )
    try:
        try:
            raise auth
        except openai.AuthenticationError as exc:
            raise RuntimeError("The language model request or response was invalid.") from exc
    except RuntimeError as wrapped:
        assert error_kind(wrapped) == "AuthenticationError"
    assert user_llm.classify_llm_error("AuthenticationError") == (502, "llm_auth_failed")
    assert user_llm.classify_llm_error("RateLimitError") == (429, "llm_rate_limited")
    assert user_llm.classify_llm_error("ValueError") is None


# --- API --------------------------------------------------------------------------------------


def _app(runner):
    return create_app(store=FakeStore(), verification_runner=runner)


def test_check_runs_with_the_user_model():
    seen: list[UserLlm | None] = []

    async def runner(text: str) -> dict:
        seen.append(llm_override.current())
        return report()

    with TestClient(_app(runner)) as client:
        assert client.get("/api/check", params={"text": "Tekst"}, headers=HEADERS).status_code == 200
        assert client.get("/api/check", params={"text": "Tekst"}).status_code == 200
    assert seen == [CONFIG, None]
    assert llm_override.current() is None


@pytest.mark.parametrize(
    ("kind", "status", "code"),
    [
        ("AuthenticationError", 502, "llm_auth_failed"),
        ("NotFoundError", 502, "llm_model_not_found"),
        ("RateLimitError", 429, "llm_rate_limited"),
        ("APIConnectionError", 502, "llm_unreachable"),
        ("ValueError", 502, "analysis_failed"),
    ],
)
def test_model_errors_get_their_own_codes(kind, status, code, caplog):
    async def runner(text: str) -> dict:
        data = report()
        data["evidence"] = {"status": "error", "error": {"kind": kind, "message": KEY}}
        return data

    with TestClient(_app(runner)) as client, caplog.at_level(logging.INFO):
        response = client.get("/api/check", params={"text": "Tekst"}, headers=HEADERS)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert KEY not in response.text
    assert KEY not in " ".join(record.getMessage() for record in caplog.records)


def test_invalid_user_config_is_a_422():
    async def runner(text: str) -> dict:
        raise AssertionError("must not run")

    with TestClient(_app(runner)) as client:
        response = client.get(
            "/api/check", params={"text": "Tekst"}, headers={**HEADERS, "X-LLM-Model": "a b"}
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_llm_config"


def test_status_lists_presets_only_when_enabled(monkeypatch):
    with TestClient(_app(lambda text: report())) as client:
        on = client.get("/api/llm/status").json()
        monkeypatch.setenv("USER_LLM", "off")
        off = client.get("/api/llm/status").json()
    assert on["user_config"] is True and {p["id"] for p in on["presets"]} >= {"gemini", "custom"}
    assert on["recommended_rpm"] == {"min": 15, "best": 24}
    assert off["user_config"] is False and off["presets"] == []


def _fake_provider(monkeypatch, *, reply: str = '{"ok": true}', error: Exception | None = None):
    async def create(**kwargs):
        if error is not None:
            raise error
        return SimpleNamespace(
            model=kwargs["model"],
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
        )

    async def list_models():
        if error is not None:
            raise error
        return SimpleNamespace(data=[SimpleNamespace(id="models/b"), SimpleNamespace(id="a")])

    async def close():
        return None

    def client(config, timeout):
        return SimpleNamespace(
            base_url=config.base_url,
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            models=SimpleNamespace(list=list_models),
            close=close,
        )

    monkeypatch.setattr(llm_routes, "_client", client)


def test_connection_test_reports_ok_and_json(monkeypatch):
    _fake_provider(monkeypatch)
    with TestClient(_app(lambda text: report())) as client:
        ok = client.post("/api/llm/test", headers=HEADERS).json()
        _fake_provider(monkeypatch, reply="Sure! Here you go.")
        no_json = client.post("/api/llm/test", headers=HEADERS).json()
    assert ok["ok"] is True and ok["code"] is None and ok["model"] == "model-a"
    assert no_json == {**no_json, "ok": False, "code": "llm_no_json"}


def test_connection_test_classifies_provider_errors(monkeypatch):
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    error = openai.AuthenticationError(
        f"Incorrect API key provided: {KEY}", response=httpx.Response(401, request=request), body=None
    )
    _fake_provider(monkeypatch, error=error)
    with TestClient(_app(lambda text: report())) as client:
        tested = client.post("/api/llm/test", headers=HEADERS)
        models = client.post("/api/llm/models", headers=HEADERS).json()
    assert tested.json()["ok"] is False and tested.json()["code"] == "llm_auth_failed"
    assert KEY not in tested.text
    assert models == {"models": [], "code": "llm_auth_failed"}


def test_model_list_strips_the_gemini_prefix(monkeypatch):
    _fake_provider(monkeypatch)
    with TestClient(_app(lambda text: report())) as client:
        assert client.post("/api/llm/models", headers=HEADERS).json() == {
            "models": ["a", "b"],
            "code": None,
        }


def test_probe_endpoints_need_the_feature(monkeypatch):
    monkeypatch.setenv("USER_LLM", "off")
    with TestClient(_app(lambda text: report())) as client:
        response = client.post("/api/llm/test", headers=HEADERS)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "user_llm_disabled"
