"""Rerank a bounded shortlist with a requirement–code cross-encoder."""

from itertools import groupby

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from agents.traceability_agent.preprocess import retrieval_text
from agents.traceability_agent.retrieval import Candidate, chunk_words, zscore_fuse

MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"
POOL_SIZE = 20
WEIGHT = 0.5


def pair_for(model, candidate: Candidate) -> tuple[str, str]:
    requirement = retrieval_text(candidate.source)
    chunks = chunk_words(retrieval_text(candidate.target), 80)
    if len(chunks) > 2:
        try:
            matrix = TfidfVectorizer(lowercase=True, stop_words="english").fit_transform([requirement, *chunks])
            similarity = (matrix[0] @ matrix[1:].T).toarray().ravel()
            chunks = [chunks[index] for index in sorted(np.argsort(-similarity, kind="stable")[:2])]
        except ValueError as exc:
            if "empty vocabulary" not in str(exc):
                raise
            chunks = chunks[:2]
    tokens = model.tokenizer(requirement, add_special_tokens=False, truncation=True, max_length=160)["input_ids"]
    return model.tokenizer.decode(tokens), " ... ".join(chunks)


def rerank(model, candidates: list[Candidate], top_k: int) -> list[Candidate]:
    if not candidates:
        return []
    scores = model.predict([pair_for(model, candidate) for candidate in candidates], batch_size=32, show_progress_bar=False)
    selected = []
    for _, group in groupby(zip(candidates, scores), key=lambda row: row[0].source.id):
        pool = list(group)
        retrieval = zscore_fuse([np.asarray([[c.similarity for c, _ in pool]])])[0]
        cross_encoder = zscore_fuse([np.asarray([[score for _, score in pool]])])[0]
        order = np.argsort(-(retrieval + WEIGHT * cross_encoder), kind="stable")[:top_k]
        selected.extend(pool[index][0] for index in order)
    return selected
