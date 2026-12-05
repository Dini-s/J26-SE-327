"""LLM-free experiments on the stage-1 shortlist: does splitting requirements or expanding candidates raise recall@k?

    .venv/bin/python scripts/shortlist_experiments.py        # writes data/results/shortlist_experiments.json

Compared on the seven expert-labelled datasets (no LLM call, so it takes minutes, not hours):
  baseline   the pipeline's stage 1: TF-IDF + MiniLM, best 60-word chunk, z-score fusion
  split      each requirement is cut into sentences; each sentence is scored, a target keeps its best score
  expand     the top-3 hits of each requirement also bring their 2 most similar code files (code-to-code TF-IDF),
             ranked below the hit they came from. This is a text proxy for the code graph, not the real C2 graph.
Recall@k = true links found in the top k / all true links of the requirements that have one.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402

from agents.traceability_agent.preprocess import retrieval_text  # noqa: E402
from agents.traceability_agent.retrieval import cosine_matrix, embedding_matrix, tfidf_matrix, zscore_fuse  # noqa: E402
from shared.embeddings.embedder import Embedder  # noqa: E402
from shared.schemas.traceability import Artifact  # noqa: E402

DATASETS = ["itrust", "etour", "smos", "eanci", "libest", "cm1", "ebt"]
KS = (5, 10, 20)
CHUNK = 60


def load(name):
    arts = [Artifact(**a) for a in json.loads((ROOT / f"data/processed/{name}/artifacts.json").read_text(encoding="utf-8"))]
    traces = json.loads((ROOT / f"data/processed/{name}/traces.json").read_text(encoding="utf-8"))
    reqs = [a for a in arts if a.type == "requirement"]
    code = [a for a in arts if a.type != "requirement"]
    ri = {a.id: i for i, a in enumerate(reqs)}
    ci = {a.id: j for j, a in enumerate(code)}
    gold = {}
    for t in traces:
        if t["source_id"] in ri and t["target_id"] in ci:
            gold.setdefault(ri[t["source_id"]], set()).add(ci[t["target_id"]])
    return reqs, code, gold


def recall(scores, gold, k):
    hit = total = 0
    for i, truth in gold.items():
        top = set(int(c) for c in np.argsort(-scores[i], kind="stable")[:k])
        hit += len(top & truth)
        total += len(truth)
    return hit / total if total else 0.0


def sentences(text):
    parts = [p.strip() for p in re.split(r"(?<=[.;!?])\s+|\s+-\s+|\n+", text) if len(p.strip()) > 8]
    return parts or [text]


def run(name, mini):
    reqs, code, gold = load(name)
    if not gold:
        return None
    tf = tfidf_matrix(reqs, code, retrieval_text, CHUNK)
    em = embedding_matrix(reqs, code, mini, retrieval_text, CHUNK)
    base = zscore_fuse([tf, em])
    out = {"requirements_with_links": len(gold), "true_links": sum(len(v) for v in gold.values()),
           "code_files": len(code), "baseline": {f"recall@{k}": recall(base, gold, k) for k in KS}}

    # split: score each sentence of each requirement, keep the best sentence per target
    split = np.zeros_like(base)
    for i, req in enumerate(reqs):
        parts = sentences(retrieval_text(req))
        if len(parts) == 1:
            split[i] = base[i]
            continue
        pseudo = [Artifact(id=f"{req.id}#{j}", type="requirement", text=p) for j, p in enumerate(parts)]
        tf_p = tfidf_matrix(pseudo, code, retrieval_text, CHUNK)
        em_p = embedding_matrix(pseudo, code, mini, retrieval_text, CHUNK)
        split[i] = zscore_fuse([tf_p, em_p]).max(axis=0)
    out["split"] = {f"recall@{k}": recall(split, gold, k) for k in KS}

    # expand: add the two code files most similar to each top-3 hit, ranked just below that hit
    code_sim = cosine_matrix(
        TfidfVectorizer(lowercase=True, stop_words="english").fit_transform([retrieval_text(c) for c in code]).toarray(),
        TfidfVectorizer(lowercase=True, stop_words="english").fit_transform([retrieval_text(c) for c in code]).toarray(),
    ) if code else np.zeros((0, 0))
    expanded = base.copy()
    for i in range(len(reqs)):
        top = np.argsort(-base[i], kind="stable")
        best = base[i].max()
        for rank, hit in enumerate(top[:3]):
            for n in np.argsort(-code_sim[hit], kind="stable")[1:3]:
                expanded[i, n] = max(expanded[i, n], base[i, hit] - 1e-3 * (rank + 1))
    out["expand"] = {f"recall@{k}": recall(expanded, gold, k) for k in KS}
    return out


def main():
    mini = Embedder("all-MiniLM-L6-v2")
    results = {}
    for name in DATASETS:
        r = run(name, mini)
        if r:
            results[name] = r
            print(name, {k: round(v, 3) for k, v in r["baseline"].items()}, "| split", {k: round(v, 3) for k, v in r["split"].items()},
                  "| expand", {k: round(v, 3) for k, v in r["expand"].items()}, flush=True)
    pooled = {}
    for method in ("baseline", "split", "expand"):
        pooled[method] = {f"recall@{k}": float(np.mean([results[d][method][f"recall@{k}"] for d in results])) for k in KS}
    print("\nmean over datasets:")
    for method, vals in pooled.items():
        print(f"  {method:9s}", {k: round(v, 3) for k, v in vals.items()})
    out = ROOT / "data" / "results" / "shortlist_experiments.json"
    out.write_text(json.dumps({"datasets": results, "mean": pooled}, indent=1), encoding="utf-8")
    print("saved", out)


if __name__ == "__main__":
    main()
