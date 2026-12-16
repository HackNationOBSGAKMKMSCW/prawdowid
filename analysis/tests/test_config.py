import os

import pytest

from prawdowid_analysis.config import Settings, backend_model

KEYS = (
    "FREELLM_API_KEY",
    "FREELLM_BASE_URL",
    "FREELLM_MODEL",
    "OPENAI_API_KEY",
    "LLM_MODEL",
    "GOOGLE_FACT_CHECK_API_KEY",
)


@pytest.fixture
def clean_env(monkeypatch):
    # Kopia środowiska: load_dotenv zapisuje do os.environ, a te wpisy nie mogą
    # przeciec do innych testów.
    isolated = {k: v for k, v in os.environ.items() if k not in KEYS}
    monkeypatch.setattr(os, "environ", isolated)
    return monkeypatch


def write(path, **values):
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    return path


def test_analysis_env_wins_over_backend_env(tmp_path, clean_env):
    analysis_env = write(tmp_path / "analysis.env", FREELLM_MODEL="model-analysis")
    backend_env = write(
        tmp_path / "backend.env",
        FREELLM_MODEL="model-backend",
        FREELLM_API_KEY="klucz-z-backendu",
        GOOGLE_FACT_CHECK_API_KEY="g",
    )
    settings = Settings.from_environment(analysis_env, backend_env)
    assert settings.model == "model-analysis"
    assert settings.api_key == "klucz-z-backendu", "brakujące wartości z backend/.env"
    assert backend_model() == "model-analysis", "backend dostanie ten sam model"


def test_process_environment_wins_over_files(tmp_path, clean_env):
    clean_env.setenv("FREELLM_MODEL", "model-z-procesu")
    analysis_env = write(tmp_path / "analysis.env", FREELLM_MODEL="model-analysis")
    settings = Settings.from_environment(analysis_env, tmp_path / "brak.env")
    assert settings.model == "model-z-procesu"


def test_defaults_and_legacy_names(tmp_path, clean_env):
    clean_env.setenv("OPENAI_API_KEY", "stary-klucz")
    settings = Settings.from_environment(tmp_path / "brak.env", tmp_path / "brak2.env")
    assert settings.api_key == "stary-klucz"
    assert settings.model == "gpt-4o-mini"


def test_legacy_names_are_mirrored_for_backend(tmp_path, clean_env):
    analysis_env = write(tmp_path / "analysis.env", OPENAI_API_KEY="stary", LLM_MODEL="model-stary")
    settings = Settings.from_environment(analysis_env, tmp_path / "brak.env")
    assert os.environ["FREELLM_API_KEY"] == "stary"
    assert os.environ["FREELLM_MODEL"] == "model-stary"
    assert settings.model == backend_model() == "model-stary"


def test_mirroring_never_overrides_new_names(tmp_path, clean_env):
    clean_env.setenv("FREELLM_MODEL", "nowy")
    analysis_env = write(tmp_path / "analysis.env", LLM_MODEL="stary")
    Settings.from_environment(analysis_env, tmp_path / "brak.env")
    assert os.environ["FREELLM_MODEL"] == "nowy"


def test_max_source_age_from_env(tmp_path, clean_env):
    clean_env.setenv("VERDICT_MAX_SOURCE_AGE_DAYS", "90")
    assert Settings.from_environment(tmp_path / "a", tmp_path / "b").max_source_age_days == 90
    clean_env.delenv("VERDICT_MAX_SOURCE_AGE_DAYS")
    assert Settings.from_environment(tmp_path / "a", tmp_path / "b").max_source_age_days == 730


@pytest.mark.asyncio
async def test_per_request_llm_settings_override_all_assessment_config(clean_env, tmp_path):
    from llm_runtime import LLMConfig, use_llm_config

    from inputDataAnalysis.config import get_settings as input_settings

    clean_env.setenv("FREELLM_API_KEY", "environment-key")
    clean_env.setenv("FREELLM_BASE_URL", "https://environment.example/v1")
    clean_env.setenv("FREELLM_MODEL", "environment-model")
    request_llm = LLMConfig(
        "one-request-key", "https://request.example/v1", "request-model", "8.8.8.8"
    )

    async with use_llm_config(request_llm):
        verdict = Settings.from_environment(tmp_path / "missing.env", tmp_path / "missing-backend.env")
        input_analysis = input_settings()
        assert (verdict.api_key, verdict.base_url, verdict.model) == (
            "one-request-key",
            "https://request.example/v1",
            "request-model",
        )
        assert (input_analysis.api_key, input_analysis.base_url, input_analysis.model) == (
            "one-request-key",
            "https://request.example/v1",
            "request-model",
        )
        assert backend_model() == "request-model"

    assert os.environ["FREELLM_API_KEY"] == "environment-key"
    assert os.environ["FREELLM_MODEL"] == "environment-model"
