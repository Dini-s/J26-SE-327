"""Collect labelled verdicts from the saved run logs (data/runs/*/events.jsonl) for calibration.

    .venv/bin/python scripts/calibration_data.py   # writes data/results/calibration_verdicts.json

Each verdict gets its expert label (the dataset's traces.json) and the features a calibrator can use:
the LLM confidence, the retrieval similarity, the rank in the shortlist, and the two guard checks.
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.traceability_agent import guards  # noqa: E402

RUNS = ROOT / "data" / "runs"
OUT = ROOT / "data" / "results" / "calibration_verdicts.json"


def dataset_of(name: str):
    key = name.lower().replace("aspire/", "").replace("local/", "").replace("-", "")
    for ds in ("itrust", "etour", "cm1", "ebt", "eanci", "smos", "libest", "petclinic"):
        if ds in key:
            return ds
    return None


gold_cache, code_cache = {}, {}


def gold_of(ds):
    if ds not in gold_cache:
        p = ROOT / "data" / "processed" / ds / "traces.json"
        gold_cache[ds] = {(t["source_id"], t["target_id"]) for t in json.loads(p.read_text(encoding="utf-8"))} if p.exists() else None
    return gold_cache[ds]


def code_of(ds):
    if ds not in code_cache:
        p = ROOT / "data" / "processed" / ds / "artifacts.json"
        arts = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        code_cache[ds] = ({a["id"]: a["text"] for a in arts if a["type"] != "requirement"},
                          {a["id"]: a["text"] for a in arts if a["type"] == "requirement"})
    return code_cache[ds]


rows, skipped = [], Counter()
for run in sorted(RUNS.glob("*/events.jsonl")):
    events = [json.loads(l) for l in run.read_text(encoding="utf-8").splitlines() if l.strip()]
    start = next((e for e in events if e.get("type") == "run_start"), {})
    ds = dataset_of(start.get("project") or start.get("dataset") or "")
    if not ds or gold_of(ds) is None:
        skipped["no labelled dataset"] += 1
        continue
    gold = gold_of(ds)
    code, reqs = code_of(ds)
    rank = {}
    for e in events:
        if e.get("type") == "shortlist":
            for i, t in enumerate(e.get("targets", []), start=1):
                rank[(e["source_id"], t["id"])] = (i, t["score"])
    for e in events:
        if e.get("type") != "verdict" or e.get("is_linked") is None:
            continue
        key = (e["source_id"], e["target_id"])
        target_text = code.get(e["target_id"], "")
        rows.append({
            "dataset": ds, "run": run.parent.name, "requirement": e["source_id"], "target": e["target_id"],
            "label": key in gold, "is_linked": bool(e["is_linked"]), "confidence": float(e["confidence"]),
            "similarity": rank.get(key, (None, None))[1], "rank": rank.get(key, (None, None))[0],
            "ungrounded": guards.ungrounded(e.get("reasoning", ""), target_text),
            "injection": bool(guards.injection_hits(target_text)),
        })
OUT.write_text(json.dumps({"rows": rows, "skipped": dict(skipped)}, indent=1, ensure_ascii=False), encoding="utf-8")
print("verdicts:", len(rows), "| positives:", sum(r["label"] for r in rows), "| by dataset:", dict(Counter(r["dataset"] for r in rows)))
print("skipped runs:", dict(skipped))
