"""Environment-backed settings shared by standalone analysis and reader calls."""

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)
# Wsteczna kompatybilność dla istniejącego lokalnego backend/.env.
load_dotenv(PROJECT_ROOT / "backend" / ".env", override=False)


def _apply_admin_overrides() -> None:
    """Nałóż na os.environ zmiany wprowadzone w panelu admina (modele, kluczowe API)."""
    try:
        from admin.runtime import apply_runtime_overrides
    except ImportError:  # backend uruchomiony bez pakietu admin
        return
    apply_runtime_overrides()


@dataclass(frozen=True)
class Settings:
    """Runtime configuration; API clients never read or log secrets themselves."""

    freellm_api_key: str | None
    freellm_base_url: str | None
    freellm_model: str
    google_fact_check_api_key: str | None
    llm_timeout: float
    llm_max_retries: int
    diffbot_api_token: str | None = field(default=None, repr=False)
    article_scraping_enabled: bool = True
    article_max_concurrency: int = 1
    article_batch_timeout: float = 60.0
    article_extractor: str = "local"
    article_max_links: int = 5
    article_max_user_links: int = 2

    @classmethod
    def from_environment(cls) -> "Settings":
        _apply_admin_overrides()
        settings = cls(
            freellm_api_key=os.getenv("FREELLM_API_KEY"),
            freellm_base_url=os.getenv("FREELLM_BASE_URL"),
            freellm_model=os.getenv("TEXT_ANALYSIS_MODEL")
            or os.getenv("FREELLM_MODEL", "gpt-4o-mini"),
            google_fact_check_api_key=os.getenv("GOOGLE_FACT_CHECK_API_KEY"),
            llm_timeout=float(os.getenv("FREELLM_TIMEOUT", "30")),
            llm_max_retries=int(os.getenv("FREELLM_MAX_RETRIES", "2")),
            diffbot_api_token=os.getenv("DIFFBOT_API_TOKEN"),
            article_scraping_enabled=os.getenv("ARTICLE_SCRAPING_ENABLED", "true").lower()
            not in {"0", "false", "no"},
            article_max_concurrency=max(1, int(os.getenv("ARTICLE_MAX_CONCURRENCY", "1"))),
            article_batch_timeout=float(os.getenv("ARTICLE_BATCH_TIMEOUT", "60")),
            article_extractor=os.getenv("ARTICLE_EXTRACTOR", "local").strip().lower(),
            article_max_links=max(1, int(os.getenv("ARTICLE_MAX_LINKS", "5"))),
            article_max_user_links=max(0, int(os.getenv("ARTICLE_MAX_USER_LINKS", "2"))),
        )
        return _with_user_llm(settings)


def _with_user_llm(settings: Settings) -> Settings:
    """Model podany przez użytkownika strony dla tego zapytania (``X-LLM-*``) zamiast FREELLM_*."""
    try:
        from llm_override import current
    except ImportError:  # pakiet użyty bez backend/ na sys.path
        return settings
    user = current()
    if user is None:
        return settings
    return replace(
        settings,
        freellm_api_key=user.client_api_key,
        freellm_base_url=user.base_url,
        freellm_model=user.model,
    )
