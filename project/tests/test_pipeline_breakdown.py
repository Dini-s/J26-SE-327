import json

from apps.api.history import latest_link_shortlists
from apps.api.pipeline_breakdown import build
from shared.schemas.traceability import TraceabilityLink


def test_latest_completed_shortlist_per_requirement(tmp_path):
    def write(index, project, shortlists, *, finished=True, written=True):
        directory = tmp_path / f"{index:02}-link-hybrid-top3"
        directory.mkdir()
        events = [{"type": "run_start", "project": project}, *shortlists]
        if finished:
            events.append({"type": "run_end", "written": written})
        (directory / "events.jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf-8")

    first = {"type": "shortlist", "source_id": "R1", "targets": [{"id": "A"}]}
    second = {"type": "shortlist", "source_id": "R2", "targets": []}
    updated = {"type": "shortlist", "source_id": "R1", "targets": [{"id": "B"}]}
    verdict = {"type": "verdict", "source_id": "R1", "target_id": "B", "kept": False}
    write(1, "iTrust", [first, second])
    write(2, "iTrust", [updated, verdict])
    write(3, "iTrust", [first], finished=False)
    write(4, "iTrust", [first], written=False)
    write(5, "eTour", [first])

    assert latest_link_shortlists("iTrust", tmp_path) == {"R1": {"B": False}, "R2": {}}


def test_breakdown_counts_each_known_pair_once_and_uses_current_review_status():
    shortlists = {"R1": {"ai_reject": False, "pending": True, "approved": None,
                        "human_reject": True, "decayed": True, "no_verdict": None, "unsaved": True}}
    gold = [("R1", target) for target in [*shortlists["R1"], "missed"]]
    gold += [("R1", "missed"), ("R2", "never_processed")]
    saved = [TraceabilityLink(source_id="R1", target_id=target, status=status,
                              link_type="requirement_to_code", confidence=0.8, justification="")
             for target, status in [("pending", "pending_review"), ("approved", "verified"),
                                    ("human_reject", "rejected"), ("decayed", "decayed")]]

    assert build(gold, shortlists, saved) == {
        "counts": {"missed_shortlist": 1, "rejected_by_ai": 1, "pending_review": 1,
                   "verified": 1, "rejected": 1, "decayed": 1, "unresolved": 2},
        "known_links": 8,
        "requirements": 1,
    }
