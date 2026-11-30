"""Stage 1 (Find): shortlist the most likely code candidates for each requirement. Recall matters most here."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from agents.traceability_agent.preprocess import retrieval_text
from agents.traceability_agent.retrieval import Candidate, embedding_matrix, hybrid_matrix, select_candidates, tfidf_matrix
from shared.schemas.traceability import Artifact


class Retriever:
    """Scores every (source, target) pair and keeps the best ``top_k`` targets per source."""

    def __init__(self, embedder: Any, retrieval: str, chunk_size: Optional[int], extra_embedders: Sequence[Any] = ()) -> None:
        self.embedder = embedder
        self.retrieval = retrieval
        self.chunk_size = chunk_size
        self.extra_embedders = list(extra_embedders)

    def find(
        self,
        source_artifacts: list[Artifact],
        target_artifacts: list[Artifact],
        top_k: int,
        threshold: float,
        run_logger: Optional[Any] = None,
    ) -> list[Candidate]:
        """Candidates ordered by source, then by descending similarity. The threshold is permissive by design."""
        if not source_artifacts or not target_artifacts or top_k <= 0:
            return []
        if self.retrieval == "tfidf":
            similarities = tfidf_matrix(source_artifacts, target_artifacts, retrieval_text, self.chunk_size)
        elif self.retrieval == "hybrid":
            similarities = hybrid_matrix(source_artifacts, target_artifacts, self.embedder, retrieval_text, self.chunk_size,
                                         self.extra_embedders)
        else:
            similarities = embedding_matrix(source_artifacts, target_artifacts, self.embedder, retrieval_text, self.chunk_size)
        candidates = select_candidates(source_artifacts, target_artifacts, similarities, top_k, threshold)
        if run_logger:
            for source in source_artifacts:
                run_logger.emit(
                    "shortlist",
                    source_id=source.id,
                    targets=[{"id": c.target.id, "score": round(c.similarity, 4)} for c in candidates if c.source.id == source.id],
                )
        return candidates
