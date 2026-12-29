"""Stage 2 (Verify): the LLM confirms or rejects each shortlisted pair. Precision matters most here."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from openai import APIError

from agents.traceability_agent.config import MAX_VERIFY_SECONDS
from agents.traceability_agent import guards
from agents.traceability_agent.focus import focus_code
from agents.traceability_agent.preprocess import llm_text
from agents.traceability_agent.retrieval import Candidate
from agents.traceability_agent.semdiff import fingerprint_pair
from agents.traceability_agent.utils import content_hash
from shared.schemas.link_policy import approval_status
from shared.schemas.traceability import Artifact, TraceabilityLink

logger = logging.getLogger(__name__)

MAX_CONSECUTIVE_LLM_FAILURES = 3  # abort instead of grinding through candidates while the LLM server is down


class Verifier:
    """Asks the LLM about each candidate and keeps the answers it accepts."""

    def __init__(self, llm: Any, pass_threshold: float, focus_chars: int = 0) -> None:
        self.llm = llm
        self.pass_threshold = pass_threshold
        self.focus_chars = focus_chars

    def inputs(self, source: Artifact, target: Artifact) -> tuple[Artifact, Artifact]:
        """The two artifacts as the LLM sees them: boilerplate removed, and the code cut to the matching parts if asked."""
        source_text, target_text = llm_text(source), llm_text(target)
        if self.focus_chars:
            target_text = focus_code(target_text, source_text, self.focus_chars)
        return source.model_copy(update={"text": source_text}), target.model_copy(update={"text": target_text})

    def check_pair(self, source: Artifact, target: Artifact) -> tuple[dict, int]:
        """Verify a pair and widen the context once when the model explicitly needs it."""
        source_art, target_art = self.inputs(source, target)
        if not target_art.text.strip():
            return {"is_linked": False, "confidence": 0.0, "reasoning": "No implementation to verify."}, 0
        result = self.llm.verify_link(source_art, target_art)
        if self.focus_chars and result.get("needs_context"):
            full_text = llm_text(target)
            if full_text != target_art.text:
                return self.llm.verify_link(source_art, target_art.model_copy(update={"text": full_text})), 2
        return result, 1

    def verify(
        self,
        candidates: list[Candidate],
        on_link: Optional[Callable[[TraceabilityLink], None]] = None,
        run_logger: Optional[Any] = None,
        latencies: Optional[list[float]] = None,
    ) -> list[TraceabilityLink]:
        """Confirm the pairs the LLM says are linked with enough confidence.

        A malformed reply skips that candidate. A transport error (server down, timeouts after the SDK's own retries)
        skips it too, but ``MAX_CONSECUTIVE_LLM_FAILURES`` in a row stops the run with the error. ``on_link`` gets each
        confirmed link straight away, so a later crash does not lose the links already confirmed.
        """
        links: list[TraceabilityLink] = []
        consecutive_failures = 0
        if run_logger:
            run_logger.emit("verify_start", total=len(candidates))
        for index, candidate in enumerate(candidates, start=1):
            try:
                started = time.perf_counter()
                result, api_calls = self.check_pair(candidate.source, candidate.target)
                elapsed = time.perf_counter() - started
                if latencies is not None:
                    latencies.append(elapsed)
                if elapsed > MAX_VERIFY_SECONDS:
                    logger.warning("Slow verification (%.1fs > %.1fs)", elapsed, MAX_VERIFY_SECONDS)

                consecutive_failures = 0
                is_linked = result["is_linked"]
                if not isinstance(is_linked, bool):
                    raise ValueError(f"is_linked must be a bool, got {is_linked!r}")
                confidence = float(result["confidence"])
                # checks that do not ask the LLM again: a link is capped to review, never rejected (see guards.py)
                confidence, guard_reasons = guards.apply(is_linked, confidence, str(result.get("reasoning", "")),
                                                         candidate.source.text, llm_text(candidate.target))
                if guard_reasons:
                    result = {**result, "reasoning": f"{result.get('reasoning', '')} [Needs review: {'; '.join(guard_reasons)}]"}
                kept = is_linked and confidence >= self.pass_threshold
                if run_logger:
                    run_logger.emit(
                        "verdict",
                        index=index,
                        source_id=candidate.source.id,
                        target_id=candidate.target.id,
                        similarity=round(candidate.similarity, 4),
                        is_linked=is_linked,
                        confidence=confidence,
                        reasoning=str(result.get("reasoning", "")),
                        latency=round(elapsed, 2),
                        kept=kept,
                        api_calls=api_calls,
                        match_type=result.get("match_type"),
                        approval_status=approval_status(confidence, kept),
                    )
                if not kept:
                    continue
                link = TraceabilityLink(
                    source_id=candidate.source.id,
                    target_id=candidate.target.id,
                    link_type=f"{candidate.source.type}_to_{candidate.target.type}",
                    confidence=confidence,
                    justification=str(result["reasoning"]),
                    text_hash=content_hash(candidate.source, candidate.target),
                    sem_fingerprint=fingerprint_pair(candidate.source, candidate.target, llm_text(candidate.target)),
                )
                link = link.model_copy(update={"status": approval_status(confidence)})
                links.append(link)
                if on_link is not None:
                    on_link(link)
            except APIError as exc:
                consecutive_failures += 1
                if run_logger:
                    run_logger.emit(
                        "llm_error",
                        index=index,
                        source_id=candidate.source.id,
                        target_id=candidate.target.id,
                        error=f"{type(exc).__name__}: {str(exc)[:150]}",
                    )
                logger.warning("LLM call failed for %s -> %s: %s", candidate.source.id, candidate.target.id, type(exc).__name__)
                if consecutive_failures >= MAX_CONSECUTIVE_LLM_FAILURES:
                    raise
            except (KeyError, TypeError, ValueError) as exc:
                if run_logger:
                    run_logger.emit("malformed", index=index, source_id=candidate.source.id,
                                    target_id=candidate.target.id, error=str(exc))
                logger.warning("Skipping %s -> %s: malformed LLM response (%s)", candidate.source.id, candidate.target.id, exc)
        return links
