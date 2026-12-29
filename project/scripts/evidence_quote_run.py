"""Run the evidence prompt (quote first, then coverage) on the 120 labelled pairs and keep the raw quotes.

    .venv/bin/python scripts/evidence_quote_run.py     # resumable; writes data/results/evidence_quote_gemma.json

Same 120 pairs as scripts/gemma_speed_check.py (eTour, iTrust, CM-1 from llm_compare.json; PetClinic from
llm_compare_petclinic.json). The saved rows keep the quote, the coverage and whether the quote really occurs in the
code, so precision can be read with and without the quote check.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.traceability_agent import prompts  # noqa: E402
from shared.llm.client import LLMClient, parse_evidence_reply  # noqa: E402
from shared.schemas.traceability import Artifact  # noqa: E402

RESULTS = ROOT / "data" / "results"
OUT = RESULTS / "evidence_quote_deepseek.json"
import os  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
MODEL = os.getenv("LLM_MODEL") or "deepseek-flash"  # the model .env is linked to

base = json.loads((RESULTS / "llm_compare.json").read_text())["models"]["gemma2-8k:latest"]
base_pc = json.loads((RESULTS / "llm_compare_petclinic.json").read_text())["models"]["gemma2-8k:latest"]
pairs = [(r["dataset"], r["source"], r["target"], r["label"]) for r in base + base_pc]
arts = {}
for ds in {d for d, *_ in pairs}:
    arts[ds] = {a["id"]: Artifact(**a) for a in json.loads((ROOT / f"data/processed/{ds}/artifacts.json").read_text())}

llm = LLMClient(model=MODEL, system_prompt=prompts.EVIDENCE_SYSTEM_PROMPT, response_mode="evidence", max_artifact_chars=6000)
result = json.loads(OUT.read_text()) if OUT.exists() else {"model": MODEL, "rows": []}
expert = LLMClient(model=MODEL, system_prompt=prompts.SYSTEM_PROMPT, user_prompt_template=prompts.USER_PROMPT_TEMPLATE, max_artifact_chars=6000)
for i, (ds, s, t, y) in enumerate(pairs):
    if i < len(result["rows"]):
        continue
    started = time.time()
    row = {"dataset": ds, "source": s, "target": t, "label": y}
    try:
        src, tgt = arts[ds][s], arts[ds][t]
        user = llm.user_prompt_template.format(source_type=src.type, source_id=src.id, source_text=llm._clip(src.text),
                                               target_type=tgt.type, target_id=tgt.id, target_text=llm._clip(tgt.text))
        resp = llm.client.chat.completions.create(model=MODEL, temperature=0.0, response_format={"type": "json_object"},
                                                  messages=[{"role": "system", "content": llm.system_prompt},
                                                            {"role": "user", "content": user}])
        data = json.loads(resp.choices[0].message.content)
        verdict = parse_evidence_reply(data, llm._clip(tgt.text))
        quoted = str(data.get("evidence") or "")
        row.update(raw_coverage=str(data.get("coverage", "")), quote=quoted, linked=verdict["is_linked"],
                   confidence=verdict["confidence"], rejected_by_quote_check=verdict["reasoning"].startswith("Rejected"))
        ex = expert.verify_link(src, tgt)  # same pair, expert prompt (no quote), same model
        row.update(expert_linked=ex["is_linked"], expert_confidence=ex["confidence"])
    except Exception as exc:  # noqa: BLE001 - a failed answer counts as "not linked", as in the other runs
        row.update(error=f"{type(exc).__name__}: {str(exc)[:120]}", linked=None, confidence=None)
    row["seconds"] = round(time.time() - started, 1)
    result["rows"].append(row)
    OUT.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    print(i + 1, len(pairs), row.get("linked"), flush=True)
print("done", OUT)
