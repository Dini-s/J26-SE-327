"""Stage 1 (Find): shortlist the most likely code candidates for each requirement. Recall matters most here."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from agents.traceability_agent.config import DEPENDENCY_TOP_K
from agents.traceability_agent.preprocess import retrieval_text
from agents.traceability_agent.retrieval import Candidate, add_structure_signal, embedding_matrix, hybrid_matrix, select_candidates, tfidf_matrix
from shared.schemas.traceability import Artifact


class Retriever:
    """Scores every (source, target) pair and keeps the best ``top_k`` targets per source."""

    def __init__(self, embedder: Any, retrieval: str, chunk_size: Optional[int], extra_embedders: Sequence[Any] = (), reranker: Any = None) -> None:
        self.embedder = embedder
        self.retrieval = retrieval
        self.chunk_size = chunk_size
        self.extra_embedders = list(extra_embedders)
        self.reranker = reranker

    def find(
        self,
        source_artifacts: list[Artifact],
        target_artifacts: list[Artifact],
        top_k: int,
        threshold: float,
        run_logger: Optional[Any] = None,
    ) -> list[Candidate]:
        """Candidates ordered by source, then by descending similarity. The threshold is permissive by design."""
        if self.retrieval == "dependency":
            if top_k != DEPENDENCY_TOP_K or self.reranker is None:
                raise ValueError("Dependency retrieval requires a reranker and Top 7.")
        if not source_artifacts or not target_artifacts or top_k <= 0:
            return []
        if self.retrieval == "tfidf":
            similarities = tfidf_matrix(source_artifacts, target_artifacts, retrieval_text, self.chunk_size)
        elif self.retrieval in ("hybrid", "structured", "dependency"):
            similarities = hybrid_matrix(source_artifacts, target_artifacts, self.embedder, retrieval_text, self.chunk_size,
                                         self.extra_embedders)
            if self.retrieval == "structured":
                similarities = add_structure_signal(similarities, source_artifacts, target_artifacts)
        else:
            similarities = embedding_matrix(source_artifacts, target_artifacts, self.embedder, retrieval_text, self.chunk_size)
        if self.reranker is None:
            candidates = select_candidates(source_artifacts, target_artifacts, similarities, top_k, threshold)
        else:
            from agents.traceability_agent.rerank import POOL_SIZE, rerank

            pool = select_candidates(source_artifacts, target_artifacts, similarities, max(top_k, POOL_SIZE), threshold)
            candidates = rerank(self.reranker, pool, top_k)
        if self.retrieval == "dependency":
            from agents.traceability_agent.dependencies import expand_shortlist

            candidates = expand_shortlist(candidates, source_artifacts, target_artifacts, similarities, threshold)
        if run_logger:
            for source in source_artifacts:
                run_logger.emit(
                    "shortlist",
                    source_id=source.id,
                    targets=[{"id": c.target.id, "score": round(c.similarity, 4)} for c in candidates if c.source.id == source.id],
                )
        return candidates
