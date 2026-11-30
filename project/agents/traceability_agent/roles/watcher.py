"""Stage 3 (Watch): when code or requirements change, re-check the affected links and link anything new.

The work itself lives in :mod:`agents.traceability_agent.changes` (``apply_change``): this role is the entry point
the coordinator and the dashboard use for it, so the three roles share one interface.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


class Watcher:
    """Handles one change event: decay check on the affected links, then linking of new requirements."""

    def __init__(self, uskg: Any, llm: Any, embedder: Any, runs_dir: Path, top_k: int = 3, retrieval: str = "hybrid",
                 extra_embedders: Optional[Any] = None) -> None:
        self.uskg = uskg
        self.llm = llm
        self.embedder = embedder
        self.runs_dir = runs_dir
        self.top_k = top_k
        self.retrieval = retrieval
        self.extra_embedders = extra_embedders

    def on_change(self, change: Any, publisher: Optional[Any] = None) -> dict[str, Any]:
        from agents.traceability_agent.changes import apply_change

        return apply_change(change, self.uskg, self.llm, self.embedder, self.runs_dir, publisher=publisher, top_k=self.top_k,
                            retrieval=self.retrieval, extra_embedders=self.extra_embedders)
