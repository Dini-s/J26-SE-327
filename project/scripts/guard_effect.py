"""LLM-free: what the grounding and injection guards would do to the saved PetClinic verdicts.

    .venv/bin/python scripts/guard_effect.py
Reports, for linked verdicts, how many get capped to review and how many of those were actually correct.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.traceability_agent import guards  # noqa: E402
from apps.seed import petclinic_gold  # noqa: E402

data = json.loads((ROOT / "data/results/petclinic_verdicts.json").read_text(encoding="utf-8"))["pairs"]
gold = {(r, c) for r, cs in petclinic_gold.gold_pairs().items() for c in cs}
arts = json.loads((ROOT / "data/processed/petclinic/artifacts.json").read_text(encoding="utf-8"))
code = {a["id"]: a["text"] for a in arts if a["type"] != "requirement"}
req_text = {a["id"]: a["text"] for a in arts if a["type"] == "requirement"}

linked = capped = capped_correct = kept = kept_correct = 0
for key, v in data.items():
    req, target = key.split("||", 1)
    if not v.get("is_linked") or target not in code:
        continue
    linked += 1
    correct = (req, target) in gold
    _, reasons = guards.apply(True, float(v.get("confidence", 0)), v.get("reasoning", ""), req_text.get(req, ""), code[target])
    if reasons:
        capped += 1
        capped_correct += correct
    else:
        kept += 1
        kept_correct += correct
print(f"linked verdicts: {linked}")
print(f"capped to review by a guard: {capped} (of which correct: {capped_correct})")
print(f"not capped: {kept} (of which correct: {kept_correct}, precision {kept_correct / kept:.2f})" if kept else "not capped: 0")
