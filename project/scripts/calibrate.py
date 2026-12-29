"""Calibrate the approval decision: does a model that combines the checks beat the raw LLM confidence?

    .venv/bin/python scripts/calibrate.py   # reads data/results/calibration_verdicts.json

Only verdicts where the LLM said "linked" are scored (approval only applies to them). Leave-one-project-out:
each project is held out once, the calibrator is fitted on the other projects only, and the held-out predictions
are pooled. Compared: the raw confidence, isotonic regression on the confidence alone, and logistic regression on
confidence + retrieval similarity + shortlist rank + the two guard flags.
"""
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "data/results/calibration_verdicts.json").read_text(encoding="utf-8"))["rows"]
rows = [r for r in DATA if r["is_linked"] and r["similarity"] is not None]
rank_fill = 30  # a verdict with no shortlist rank is treated as ranked beyond the shortlist


def features(rs):
    return np.array([[r["confidence"], r["similarity"], min(r["rank"] or rank_fill, rank_fill), float(r["ungrounded"]),
                      float(r["injection"])] for r in rs])


def ece(p, y, bins=10):
    total, err = len(p), 0.0
    for lo in np.linspace(0, 1, bins, endpoint=False):
        m = (p >= lo) & (p < lo + 1 / bins)
        if m.any():
            err += m.sum() / total * abs(p[m].mean() - y[m].mean())
    return err


def metrics(p, y, threshold):
    keep = p >= threshold
    precision = y[keep].mean() if keep.any() else float("nan")
    recall = y[keep].sum() / y.sum() if y.sum() else float("nan")
    return {"kept": int(keep.sum()), "precision": round(float(precision), 3), "recall": round(float(recall), 3),
            "brier": round(float(np.mean((p - y) ** 2)), 3), "ece": round(ece(p, y), 3)}


datasets = sorted({r["dataset"] for r in rows})
preds = {"raw confidence": [], "isotonic (confidence)": [], "logistic (all checks)": []}
labels = []
for held in datasets:
    train = [r for r in rows if r["dataset"] != held]
    test = [r for r in rows if r["dataset"] == held]
    yt = np.array([r["label"] for r in train], dtype=float)
    ye = np.array([r["label"] for r in test], dtype=float)
    labels.append(ye)
    preds["raw confidence"].append(np.array([r["confidence"] for r in test]))
    iso = IsotonicRegression(out_of_bounds="clip").fit([r["confidence"] for r in train], yt)
    preds["isotonic (confidence)"].append(iso.predict([r["confidence"] for r in test]))
    lr = LogisticRegression(max_iter=2000, C=1.0).fit(features(train), yt)
    preds["logistic (all checks)"].append(lr.predict_proba(features(test))[:, 1])

y = np.concatenate(labels)
print(f"linked verdicts scored: {len(y)} | correct: {int(y.sum())} | projects: {datasets}\n")
print(f"{'method':26s} {'threshold':>9s} {'kept':>5s} {'precision':>9s} {'recall':>7s} {'Brier':>6s} {'ECE':>6s}")
out = {}
for name, parts in preds.items():
    p = np.concatenate(parts)
    for thr in ([0.85] if name == "raw confidence" else [0.5, 0.7, 0.85]):
        m = metrics(p, y, thr)
        out[f"{name} @{thr}"] = m
        print(f"{name:26s} {thr:9.2f} {m['kept']:5d} {m['precision']:9.3f} {m['recall']:7.3f} {m['brier']:6.3f} {m['ece']:6.3f}")
(ROOT / "data/results/calibration_loo.json").write_text(json.dumps({"datasets": datasets, "results": out}, indent=1), encoding="utf-8")
print("\nsaved data/results/calibration_loo.json")
