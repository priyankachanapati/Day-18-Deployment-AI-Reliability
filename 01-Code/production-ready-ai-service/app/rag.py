"""The existing policy RAG assistant (Days 12/13), reused unchanged from vendor/rag and wrapped for the service.

retrieve()  Day 13 hybrid retrieval (MiniLM dense + BM25, Reciprocal Rank Fusion, v1 paragraph chunks, 0.25 dense
            relevance gate) - run in a worker thread with RETRIEVAL_TIMEOUT_S (tool-execution timeout).
messages()  versioned system prompt (policy-qa-v1 = Day 12 prompt) + Day 12 user prompt with the cited excerpts.
finalise()  Day 12 normalisation, refusal detection and citation validation; statuses as in Day 12:
            answered | refused | rejected_invalid_citations | no_context.
If the relevance gate fails, no model is called and the Day 12 refusal sentence is returned (status no_context).
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass
from pathlib import Path

from rag_v2.config_v2 import RAGv2Config
from rag_v2.pipeline_v2 import RAGPipelineV2, V2Retrieval
from src.citations import validate_citations
from src.config import load_settings
from src.generation import REFUSAL_MESSAGE, build_user_prompt, is_refusal, normalise_llm_text

from .prompts import PROMPTS

RAG_CONFIG = RAGv2Config(chunking="v1_paragraph_800_150", retrieval="hybrid", rerank=False)


class RetrievalTimeout(Exception):
    pass


@dataclass
class Finalised:
    answer: str
    status: str
    citations: list[dict]
    invalid_citations: list[str]


class RagAssistant:
    def __init__(self, index_dir: str | None = None):
        self.index_dir = Path(index_dir or tempfile.mkdtemp(prefix="policy-index-"))
        self.pipeline: RAGPipelineV2 | None = None

    def load(self) -> None:
        """Build the vector + BM25 index (a few seconds; done once at startup, before the app reports ready)."""
        self.pipeline = RAGPipelineV2(load_settings(), RAG_CONFIG, chroma_dir=self.index_dir)

    @property
    def ready(self) -> bool:
        return self.pipeline is not None

    @property
    def chunk_count(self) -> int:
        return len(self.pipeline.chunks) if self.pipeline else 0

    async def retrieve(self, question: str, timeout_s: float) -> V2Retrieval:
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.pipeline.retrieve, question), timeout_s)
        except TimeoutError:
            # The worker thread cannot be killed; it finishes in the background, but the request is released now.
            raise RetrievalTimeout(f"knowledge-base search exceeded {timeout_s}s") from None

    @staticmethod
    def messages(question: str, retrieval: V2Retrieval, prompt_version: str) -> list[dict]:
        return [
            {"role": "system", "content": PROMPTS[prompt_version]},
            {"role": "user", "content": build_user_prompt(question, retrieval.context)},
        ]

    @staticmethod
    def sources(retrieval: V2Retrieval) -> list[dict]:
        return [
            {
                "chunk_id": c.chunk_id,
                "policy_id": c.policy_id,
                "title": c.title,
                "section": c.section,
                "similarity": round(c.similarity, 4),
            }
            for c in retrieval.context
        ]

    @staticmethod
    def finalise(raw: str, retrieval: V2Retrieval) -> Finalised:
        text = normalise_llm_text(raw).translate(FULLWIDTH_BRACKETS)
        if is_refusal(text):
            return Finalised(REFUSAL_MESSAGE, "refused", [], [])
        report = validate_citations(text, retrieval.context)
        cites = [{"policy_id": c.policy_id, "chunk_id": c.chunk_id} for c in report.valid]
        bad = [str(c) for c, _ in report.invalid] + list(report.malformed)
        if not report.all_valid:  # Day 12 rule: an answer without valid citations is withheld, not shown
            return Finalised(WITHHELD, "rejected_invalid_citations", cites, bad)
        return Finalised(text, "answered", cites, bad)


# gpt-oss sometimes writes citations as 【Source: ..., Chunk: ...】. Only the bracket shape is normalised: policy and chunk
# ids are still checked against the retrieved context, so a wrong citation is withheld as before (fixed in 1.0.2).
FULLWIDTH_BRACKETS = str.maketrans({"【": "[", "】": "]"})

WITHHELD = (
    "Answer withheld: the generated answer failed citation validation (missing, invalid or malformed "
    "citations), so it cannot be shown as a grounded answer."
)


NO_CONTEXT = Finalised(REFUSAL_MESSAGE, "no_context", [], [])
