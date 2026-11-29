"""Pydantic request/response models (they also drive the OpenAPI schema shown in /docs)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class AskRequest(BaseModel):
    question: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Employee question about Brightlake policies.",
        examples=["How many days of annual leave do full-time employees get?"],
    )

    model_config = {"extra": "forbid"}

    @field_validator("question")
    @classmethod
    def clean(cls, v: str) -> str:
        v = CONTROL.sub("", v).strip()
        if len(v) < 3:
            raise ValueError("question must contain at least 3 visible characters")
        return v


class Citation(BaseModel):
    policy_id: str
    chunk_id: str


class Source(BaseModel):
    chunk_id: str
    policy_id: str
    title: str
    section: str
    similarity: float


class UsageInfo(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class Reliability(BaseModel):
    attempts: int = Field(0, description="Provider calls made (including retries).")
    retries: int = 0
    fallback_used: bool = False
    fallback_path: list[str] = Field(default_factory=list, description="Providers tried, in order.")


class AskResponse(BaseModel):
    request_id: str
    answer: str
    status: Literal["answered", "refused", "rejected_invalid_citations", "no_context"]
    citations: list[Citation]
    sources: list[Source]
    provider: str | None = Field(None, description="Provider that produced the answer (null if no model was called).")
    model: str | None = None
    prompt_version: str
    usage: UsageInfo
    estimated_cost_usd: float | None = Field(None, description="List-price estimate; null when the price is unknown.")
    reliability: Reliability
    latency_ms: float


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    request_id: str
    error: ErrorBody
    degraded: dict | None = Field(None, description="Present on 503: retrieved sources only, never a generated answer.")


class ProviderHealth(BaseModel):
    name: str
    model: str
    configured: bool
    circuit_state: Literal["CLOSED", "OPEN", "HALF_OPEN"]


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "starting"]
    version: str
    prompt_version: str
    prompt_hash: str
    uptime_s: float
    knowledge_base: dict
    providers: list[ProviderHealth]
