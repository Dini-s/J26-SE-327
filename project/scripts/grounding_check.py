"""LLM-free check: does a verdict's reasoning name code that really exists in the target file?

    .venv/bin/python scripts/grounding_check.py    # reads data/results/petclinic_verdicts.json

For each verdict the reasoning is scanned for code identifiers (CamelCase names, @annotations, method names with
parentheses, backticked words). The share of those identifiers found in the target code is the grounding score.
Compared with PetClinic's gold labels: does a low score go with a wrong "linked" answer?
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.seed import petclinic_gold  # noqa: E402

IDENT = re.compile(r"`([A-Za-z_][\w.]*)`|(@[A-Za-z]+)|\b([A-Za-z_]\w*\(\))|\b([A-Z][a-z]+(?:[A-Z][a-z0-9]*)+)\b")


def identifiers(text):
    out = set()
    for m in IDENT.finditer(text):
        token = next(g for g in m.groups() if g)
        token = token.strip("`").rstrip("()").lstrip("@")
        if len(token) >= 3:
            out.add(token)
    return out


def main():
    data = json.loads((ROOT / "data/results/petclinic_verdicts.json").read_text(encoding="utf-8"))["pairs"]
    gold = {(r, c) for r, cs in petclinic_gold.gold_pairs().items() for c in cs}
    code_text = {}
    for a in json.loads((ROOT / "data/processed/petclinic/artifacts.json").read_text(encoding="utf-8")):
        if a["type"] != "requirement":
            code_text[a["id"]] = a["text"]
    rows = []
    for key, v in data.items():
        req, target = key.split("||", 1)
        if not v.get("is_linked") or target not in code_text:
            continue
        ids = identifiers(v.get("reasoning", ""))
        if not ids:
            continue
        found = sum(1 for t in ids if t in code_text[target])
        rows.append({"grounding": found / len(ids), "correct": (req, target) in gold, "confidence": v.get("confidence")})
    grounded = [r for r in rows if r["grounding"] >= 0.5]
    ungrounded = [r for r in rows if r["grounding"] < 0.5]
    print(f"linked verdicts with identifiers in the reasoning: {len(rows)}")
    for name, group in (("grounded (>= half the names exist in the code)", grounded), ("ungrounded (< half)", ungrounded)):
        if group:
            prec = sum(r["correct"] for r in group) / len(group)
            print(f"  {name:48s} n={len(group):3d}  precision={prec:.2f}")
        else:
            print(f"  {name:48s} n=0")


if __name__ == "__main__":
    main()
