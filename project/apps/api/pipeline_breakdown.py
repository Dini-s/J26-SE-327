"""Compare logged link runs and current graph decisions against ground-truth pairs."""

from collections import Counter
from typing import Iterable, Optional

from shared.schemas.traceability import TraceabilityLink


def build(
    gold: Iterable[tuple[str, str]],
    shortlists: dict[str, dict[str, Optional[bool]]],
    traces: Iterable[TraceabilityLink],
) -> dict:
    counts = Counter({
        "missed_shortlist": 0,
        "rejected_by_ai": 0,
        "pending_review": 0,
        "verified": 0,
        "rejected": 0,
        "decayed": 0,
        "unresolved": 0,
    })
    saved = {(link.source_id, link.target_id): link.status for link in traces}
    requirements = set()
    for source, target in set(gold):
        shortlist = shortlists.get(source)
        if shortlist is None:
            continue
        requirements.add(source)
        status = saved.get((source, target))
        if status is not None:
            counts[status] += 1
        elif target not in shortlist:
            counts["missed_shortlist"] += 1
        elif shortlist[target] is False:
            counts["rejected_by_ai"] += 1
        else:
            counts["unresolved"] += 1
    return {"counts": dict(counts), "known_links": sum(counts.values()), "requirements": len(requirements)}
