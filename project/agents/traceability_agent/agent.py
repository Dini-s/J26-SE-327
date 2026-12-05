"""Traceability agent: retrieval-then-verify trace link recovery.

Why two stages (retrieval-then-verify)?
    Comparing every requirement with every artifact using an LLM is too slow and
    costly, and pure embedding similarity is noisy: related-sounding text is not
    necessarily a true trace. The two stages trade off recall and precision:

    1. Embedding similarity is cheap and high-RECALL. It shortlists the top-k
       plausible targets per source so true links are unlikely to be missed.
    2. LLM verification (role-prompted as a "software traceability expert", as in
       TraceLLM) is expensive but high-PRECISION. It only sees the shortlist,
       and filters out the false positives that similarity lets through.

    Rule-based or embedding-only methods must pick one point on the
    precision/recall curve; combining the stages gets both at bounded cost.
"""

import logging
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from openai import APIError

from agents.traceability_agent.config import (
    CHUNK_WORDS,
    FOCUS_CHARS,
    MAX_VERIFY_SECONDS,
    PASS_THRESHOLD,
    SIMILARITY_THRESHOLD,
    TOP_K,
)
from agents.traceability_agent.roles.retriever import Retriever
from agents.traceability_agent.roles.verifier import MAX_CONSECUTIVE_LLM_FAILURES, MAX_VERIFY_SECONDS, Verifier  # noqa: F401 (re-exported)
from agents.traceability_agent.roles.watcher import Watcher
from agents.traceability_agent.prompts import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE
from agents.traceability_agent.preprocess import llm_text, retrieval_text
from agents.traceability_agent.run_log import RunLogger
from agents.traceability_agent.semdiff import fingerprint_pair
from agents.traceability_agent.retrieval import (
    Candidate,
    embedding_matrix,
    hybrid_matrix,
    select_candidates,
    tfidf_matrix,
)
from agents.traceability_agent.utils import content_hash
from shared.embeddings.embedder import Embedder
from shared.llm.client import LLMClient
from shared.schemas.link_policy import approval_status
from shared.schemas.traceability import Artifact, TraceabilityLink, TraceabilityResponse
from shared.uskg.client import USKGClient

logger = logging.getLogger(__name__)
RUNS_DIR = Path(__file__).resolve().parents[2] / "data" / "runs"


__all__ = ["Candidate", "TraceabilityAgent"]


class TraceabilityAgent:
    """Finds, verifies and stores trace links from requirements to code entities."""

    SOURCE_TYPES: tuple[str, ...] = ("requirement",)
    TARGET_TYPES: tuple[str, ...] = ("code", "test", "design")

    def __init__(
        self,
        uskg: Optional[Any] = None,
        embedder: Optional[Embedder] = None,
        llm: Optional[LLMClient] = None,
        pass_threshold: float = PASS_THRESHOLD,
        retrieval: str = "hybrid",
        top_k: int = TOP_K,
        similarity_threshold: Optional[float] = SIMILARITY_THRESHOLD,
        chunk_size: Optional[int] = CHUNK_WORDS,
        run_logger: Optional[RunLogger] = None,
        project: Optional[str] = None,
        extra_embedders: Optional[Sequence[Any]] = None,
        focus_chars: int = FOCUS_CHARS,
        reranker: Any = None,
    ) -> None:
        """Wire up dependencies (injectable so tests can pass mocks).

        Args:
            uskg: Graph client (``USKGClient`` or ``InMemoryUSKG``); a default
                ``USKGClient`` is created from the environment if omitted.
            embedder: Embedding model wrapper; defaults to the configured model.
            llm: LLM wrapper; defaults to one using the traceability-expert prompts.
            pass_threshold: Minimum LLM confidence for a confirmed link to be kept.
            retrieval: Stage-1 method: ``embeddings``, ``tfidf`` or ``hybrid`` (TF-IDF and
                embeddings fused by z-score).
            top_k: Candidates shortlisted per requirement.
            similarity_threshold: Minimum score to shortlist; ``None`` ranks by ``top_k`` only.
            run_logger: If given, shortlist and verdict events are appended to it for the dashboard.
            project: Only read and link artifacts of this project / repository (``None`` = whole graph).
            chunk_size: Score each target as its best chunk of this many words, so long files
                aren't judged on their first few lines only; ``None`` embeds whole texts.
            focus_chars: If above 0, the LLM sees only the parts of a long code file that match the requirement, up to
                about this many characters (``agents/traceability_agent/focus.py``); 0 = the whole file (default).
            extra_embedders: Further embedding models fused into ``hybrid`` retrieval (none by default, so tests and
                evaluations stay as measured; the CLI passes the configured ones, see ``configured_extra_embedders``).
        """
        if retrieval not in ("embeddings", "tfidf", "hybrid", "structured", "dependency"):
            raise ValueError(f"Unknown retrieval method: {retrieval!r}")
        self.retrieval = retrieval
        self.top_k = top_k
        self.similarity_threshold = similarity_threshold
        self.chunk_size = chunk_size
        self.run_logger = run_logger
        self.project = project
        self.extra_embedders = list(extra_embedders or [])
        self.focus_chars = focus_chars
        self.reranker = reranker
        self.uskg = uskg if uskg is not None else USKGClient()
        self.embedder = embedder if embedder is not None else Embedder()
        self.llm = (
            llm
            if llm is not None
            else LLMClient(system_prompt=SYSTEM_PROMPT, user_prompt_template=USER_PROMPT_TEMPLATE)
        )
        self.pass_threshold = pass_threshold
        self.verification_latencies: list[float] = []  # seconds per LLM call (NFR: <= 5 s)

    def load_artifacts(self) -> tuple[list[Artifact], list[Artifact]]:
        """Pull source and target artifacts from the USKG.

        Returns:
            ``(source_artifacts, target_artifacts)``.
        """
        scope = {"project": self.project} if self.project else {}
        sources = [a for t in self.SOURCE_TYPES for a in self.uskg.get_artifacts(t, **scope)]
        targets = [a for t in self.TARGET_TYPES for a in self.uskg.get_artifacts(t, **scope)]
        return sources, targets

    def find_candidates(
        self,
        source_artifacts: list[Artifact],
        target_artifacts: list[Artifact],
        top_k: Optional[int] = None,
        threshold: Optional[float] = None,
    ) -> list[Candidate]:
        """Stage 1 (Find, see roles/retriever.py): shortlist likely targets per source by similarity.

        Args:
            source_artifacts: Artifacts to find links from.
            target_artifacts: Artifacts to find links to.
            top_k: Maximum candidates per source (default: the agent's ``top_k``).
            threshold: Minimum score to shortlist (default: the agent's setting; ``None`` there means no cutoff).
        """
        top_k = self.top_k if top_k is None else top_k
        if threshold is None:
            threshold = self.similarity_threshold if self.similarity_threshold is not None else float("-inf")
        retriever = Retriever(self.embedder, self.retrieval, self.chunk_size, self.extra_embedders, self.reranker)
        return retriever.find(source_artifacts, target_artifacts, top_k, threshold, run_logger=self.run_logger)

    def llm_inputs(self, source: Artifact, target: Artifact) -> tuple[Artifact, Artifact]:
        """The two artifacts as the LLM sees them (see roles/verifier.py)."""
        return Verifier(self.llm, self.pass_threshold, self.focus_chars).inputs(source, target)

    def verify_candidates(
        self,
        candidates: list[Candidate],
        on_link: Optional[Callable[[TraceabilityLink], None]] = None,
    ) -> list[TraceabilityLink]:
        """Stage 2 (Verify, see roles/verifier.py): have the LLM confirm each shortlisted pair."""
        verifier = Verifier(self.llm, self.pass_threshold, self.focus_chars)
        return verifier.verify(candidates, on_link=on_link, run_logger=self.run_logger, latencies=self.verification_latencies)

    def watch_change(self, change: Any, publisher: Optional[Any] = None) -> dict[str, Any]:
        """Stage 3 (Watch, see roles/watcher.py): handle one change event for this project."""
        watcher = Watcher(self.uskg, self.llm, self.embedder, RUNS_DIR, top_k=self.top_k, retrieval=self.retrieval,
                          extra_embedders=self.extra_embedders)
        return watcher.on_change(change, publisher=publisher)

    def run(self, write: bool = True, skip_existing: bool = True) -> TraceabilityResponse:
        """Run the pipeline in order: load -> Find -> Verify -> write (the coordinator's job).

        Args:
            write: If False, skip persisting to the USKG (used by evaluation).
            skip_existing: Don't re-verify pairs that already have a ``VERIFIED_TRACE`` edge; the decay monitor
                (Watch) owns re-checking those.

        Returns:
            The newly confirmed links.
        """
        sources, targets = self.load_artifacts()
        candidates = self.find_candidates(sources, targets)
        if skip_existing:
            existing = {(t.source_id, t.target_id) for t in self.uskg.get_traces()}
            candidates = [c for c in candidates if (c.source.id, c.target.id) not in existing]
        links = self.verify_candidates(candidates, on_link=self.uskg.write_link if write else None)
        return TraceabilityResponse(links=links)
