"""Versioned prompts. PROMPT_VERSION selects one; the version and a short hash are returned with every answer and in
/health, so a prompt change is visible in traces and can be rolled back by changing one environment variable.

policy-qa-v1 = the Day 12 policy-assistant system prompt, unchanged (vendor/rag/src/generation.py, verified copy).
"""

from __future__ import annotations

import hashlib

from src.generation import REFUSAL_MESSAGE, SYSTEM_PROMPT

PROMPTS: dict[str, str] = {"policy-qa-v1": SYSTEM_PROMPT}


def prompt_hash(version: str) -> str:
    return hashlib.sha256(PROMPTS[version].encode()).hexdigest()[:12]


__all__ = ["PROMPTS", "REFUSAL_MESSAGE", "prompt_hash"]
