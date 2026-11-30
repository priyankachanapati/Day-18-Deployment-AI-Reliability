"""Environment-based configuration, validated once at startup.

Every value comes from environment variables (a local `.env` file is read only when present and never overrides the
real environment). Secrets (provider API keys, client API keys) are kept as SecretStr so they never appear in reprs,
logs or error messages. `Settings.from_env()` raises ConfigError with a clear list of problems; the app refuses to
start with an invalid configuration instead of failing on the first request.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, ValidationError

APP_VERSION = "1.0.2"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    pass


class ProviderSettings(BaseModel):
    name: str  # groq | gemini | mock
    base_url: str = ""
    model: str
    api_key: SecretStr | None = None
    extra_body: dict = Field(default_factory=dict)  # provider-specific request fields
    price_in: float | None = None  # USD per 1M input tokens (documented list price) or None
    price_out: float | None = None


# Documented list prices (USD / 1M tokens): Groq models page (retrieved 2026-11-29, as on Day 17);
# Gemini: set GEMINI_PRICE_IN / GEMINI_PRICE_OUT from https://ai.google.dev/pricing if cost estimates are wanted.
KNOWN = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "extra_body": {"reasoning_effort": "low", "max_completion_tokens": 1024},
        "price_in": 0.15,
        "price_out": 0.60,
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "extra_body": {"max_tokens": 1024, "reasoning_effort": "low"},
        "price_in": None,
        "price_out": None,
    },
    "mock": {"base_url": "", "model": "mock-extractive-v1", "extra_body": {}, "price_in": None, "price_out": None},
}


class Settings(BaseModel):
    app_env: str = "development"
    log_level: str = "INFO"
    # --- client authentication: "client_id:key" pairs, comma-separated (keys >= 24 characters)
    service_api_keys: dict[str, SecretStr]
    metrics_public: bool = False
    # --- LLM providers, in fallback order
    providers: list[ProviderSettings]
    prompt_version: str = "policy-qa-v1"
    # --- timeouts (seconds)
    llm_connect_timeout_s: float = Field(5.0, gt=0)
    llm_timeout_s: float = Field(20.0, gt=0)  # per provider HTTP call (read/write/pool)
    retrieval_timeout_s: float = Field(5.0, gt=0)  # tool execution (knowledge-base search)
    request_timeout_s: float = Field(45.0, gt=0)  # whole /ask request
    stream_idle_timeout_s: float = Field(20.0, gt=0)  # max gap between streamed chunks
    # --- retries (transient provider failures only)
    retry_max_attempts: int = Field(3, ge=1, le=10)
    retry_base_delay_s: float = Field(0.5, ge=0)
    retry_max_delay_s: float = Field(8.0, ge=0)
    retry_after_cap_s: float = Field(20.0, ge=0)  # honour Retry-After up to this many seconds
    # --- circuit breaker (per provider)
    cb_failure_threshold: int = Field(5, ge=1)
    cb_recovery_timeout_s: float = Field(30.0, gt=0)
    cb_half_open_max_calls: int = Field(1, ge=1)
    # --- rate limiting (per authenticated client, token bucket)
    rate_limit_per_minute: int = Field(20, ge=1)
    rate_limit_burst: int = Field(5, ge=1)
    # --- input limits
    max_question_chars: int = Field(1000, ge=10)
    # --- observability
    otlp_endpoint: str | None = None
    index_dir: str | None = None

    @property
    def provider_names(self) -> list[str]:
        return [p.name for p in self.providers]

    @classmethod
    def from_env(cls, env: dict | None = None) -> Settings:
        if env is None:
            from dotenv import load_dotenv

            load_dotenv(PROJECT_ROOT / ".env", override=False)
            env = dict(os.environ)
        problems: list[str] = []

        keys: dict[str, SecretStr] = {}
        for item in filter(None, (x.strip() for x in env.get("SERVICE_API_KEYS", "").split(","))):
            cid, _, key = item.partition(":")
            if not cid or not key:
                problems.append("SERVICE_API_KEYS entries must look like client_id:key")
            elif len(key) < 24:
                problems.append(f"SERVICE_API_KEYS key for '{cid}' is shorter than 24 characters")
            else:
                keys[cid] = SecretStr(key)
        if not keys:
            problems.append("SERVICE_API_KEYS is empty: at least one client_id:key is required")

        providers: list[ProviderSettings] = []
        names = [n.strip().lower() for n in env.get("LLM_PROVIDERS", "groq,gemini").split(",") if n.strip()]
        if not names:
            problems.append("LLM_PROVIDERS is empty")
        if len(set(names)) != len(names):
            problems.append("LLM_PROVIDERS lists a provider twice")
        for n in names:
            if n not in KNOWN:
                problems.append(f"LLM_PROVIDERS: unknown provider '{n}' (known: {', '.join(KNOWN)})")
                continue
            if n == "mock" and env.get("APP_ENV", "development") == "production":
                problems.append("the mock provider is not allowed when APP_ENV=production")
            k, up = KNOWN[n], n.upper()
            key = env.get(f"{up}_API_KEY")
            if n != "mock" and not key:
                problems.append(f"{up}_API_KEY is required because '{n}' is in LLM_PROVIDERS")
            price_in = env.get(f"{up}_PRICE_IN")
            price_out = env.get(f"{up}_PRICE_OUT")
            providers.append(
                ProviderSettings(
                    name=n,
                    base_url=env.get(f"{up}_BASE_URL", k["base_url"]),
                    model=env.get(f"{up}_MODEL", k["model"]),
                    api_key=SecretStr(key) if key else None,
                    extra_body=dict(k["extra_body"]),
                    price_in=float(price_in) if price_in else k["price_in"],
                    price_out=float(price_out) if price_out else k["price_out"],
                )
            )

        from .prompts import PROMPTS

        pv = env.get("PROMPT_VERSION", "policy-qa-v1")
        if pv not in PROMPTS:
            problems.append(f"PROMPT_VERSION '{pv}' is not a known prompt version ({', '.join(PROMPTS)})")

        def num(name, default, cast=float):
            raw = env.get(name)
            if raw in (None, ""):
                return default
            try:
                return cast(raw)
            except ValueError:
                problems.append(f"{name} must be a number, got {raw!r}")
                return default

        values = dict(
            app_env=env.get("APP_ENV", "development"),
            log_level=env.get("LOG_LEVEL", "INFO").upper(),
            service_api_keys=keys,
            metrics_public=env.get("METRICS_PUBLIC", "false").lower() == "true",
            providers=providers,
            prompt_version=pv,
            llm_connect_timeout_s=num("LLM_CONNECT_TIMEOUT_S", 5.0),
            llm_timeout_s=num("LLM_TIMEOUT_S", 20.0),
            retrieval_timeout_s=num("RETRIEVAL_TIMEOUT_S", 5.0),
            request_timeout_s=num("REQUEST_TIMEOUT_S", 45.0),
            stream_idle_timeout_s=num("STREAM_IDLE_TIMEOUT_S", 20.0),
            retry_max_attempts=num("RETRY_MAX_ATTEMPTS", 3, int),
            retry_base_delay_s=num("RETRY_BASE_DELAY_S", 0.5),
            retry_max_delay_s=num("RETRY_MAX_DELAY_S", 8.0),
            retry_after_cap_s=num("RETRY_AFTER_CAP_S", 20.0),
            cb_failure_threshold=num("CB_FAILURE_THRESHOLD", 5, int),
            cb_recovery_timeout_s=num("CB_RECOVERY_TIMEOUT_S", 30.0),
            cb_half_open_max_calls=num("CB_HALF_OPEN_MAX_CALLS", 1, int),
            rate_limit_per_minute=num("RATE_LIMIT_PER_MINUTE", 20, int),
            rate_limit_burst=num("RATE_LIMIT_BURST", 5, int),
            max_question_chars=num("MAX_QUESTION_CHARS", 1000, int),
            otlp_endpoint=env.get("OTLP_ENDPOINT") or None,
            index_dir=env.get("INDEX_DIR") or None,
        )
        if problems:
            raise ConfigError("invalid configuration:\n  - " + "\n  - ".join(problems))
        try:
            s = cls(**values)
        except ValidationError as exc:  # numeric ranges
            raise ConfigError(
                "invalid configuration:\n  - "
                + "\n  - ".join(f"{'.'.join(map(str, e['loc'])).upper()}: {e['msg']}" for e in exc.errors())
            ) from None
        if s.request_timeout_s <= s.retrieval_timeout_s:
            raise ConfigError("invalid configuration:\n  - REQUEST_TIMEOUT_S must be larger than RETRIEVAL_TIMEOUT_S")
        return s

    def public_summary(self) -> dict:
        """Configuration that is safe to show (no secrets): used by /health and startup logs."""
        return {
            "app_env": self.app_env,
            "providers": [{"name": p.name, "model": p.model} for p in self.providers],
            "prompt_version": self.prompt_version,
            "clients": len(self.service_api_keys),
            "rate_limit": {"per_minute": self.rate_limit_per_minute, "burst": self.rate_limit_burst},
            "timeouts_s": {"llm": self.llm_timeout_s, "retrieval": self.retrieval_timeout_s, "request": self.request_timeout_s},
            "retry": {"max_attempts": self.retry_max_attempts, "max_delay_s": self.retry_max_delay_s},
            "circuit_breaker": {"failure_threshold": self.cb_failure_threshold, "recovery_timeout_s": self.cb_recovery_timeout_s},
        }
