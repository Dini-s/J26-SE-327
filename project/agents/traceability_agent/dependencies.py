"""Select Java and JSP call dependencies for the last three shortlist slots."""

from collections import defaultdict
from itertools import groupby
from pathlib import PurePosixPath
import re
from typing import Sequence

import numpy as np

from agents.traceability_agent.config import DEPENDENCY_TOP_K
from agents.traceability_agent.retrieval import Candidate
from shared.schemas.traceability import Artifact

SEED_COUNT = 4
DEPENDENCY_COUNT = DEPENDENCY_TOP_K - SEED_COUNT

_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_CONSTRUCTOR = re.compile(rf"\bnew\s+({_IDENTIFIER})(?:\s*<[^;{{}}()]*>)?\s*\(")
_DIRECT_CALL = re.compile(rf"\b({_IDENTIFIER})\s*\.\s*({_IDENTIFIER})\s*\(")
_TYPED_VARIABLE = re.compile(rf"\b({_IDENTIFIER})(?:\s*<[^;{{}}()]*>)?(?:\s*\[\s*\])*\s+({_IDENTIFIER})(?=\s*(?:[;=,)]|\[))")
_RETURNING_METHOD = re.compile(rf"\b({_IDENTIFIER})\s+(get{_IDENTIFIER})\s*\([^;{{}}]*\)\s*(?:throws\s+[^{{;]*)?\{{")
_FACTORY_CHAIN = re.compile(rf"\b({_IDENTIFIER})\s*\.\s*(get{_IDENTIFIER})\s*\(\s*\)\s*\.\s*({_IDENTIFIER})\s*\(")
_NON_CODE = re.compile(r'/\*.*?\*/|//[^\r\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.DOTALL)
_SCRIPTLET = re.compile(r"<%(?!@|--)[!=]?(.*?)%>", re.DOTALL)


def dependency_graph(targets: Sequence[Artifact]) -> dict[str, set[str]]:
    """Infer direct call edges and skip ambiguous class names within a project."""
    aliases = defaultdict(list)
    code = {}
    for artifact in targets:
        path = PurePosixPath(str(artifact.metadata.get("file_path") or artifact.id.rsplit(":", 1)[-1]))
        language = artifact.metadata.get("language")
        if artifact.type == "code" and (language == "java" or path.suffix == ".java"):
            if re.fullmatch(_IDENTIFIER, path.stem):
                aliases[path.stem].append(artifact.id)
            code[artifact.id] = _NON_CODE.sub(" ", artifact.text)
        elif artifact.type == "code" and (language == "jsp" or path.suffix == ".jsp"):
            code[artifact.id] = _NON_CODE.sub(" ", "\n".join(_SCRIPTLET.findall(artifact.text)))

    classes = {name: ids[0] for name, ids in aliases.items() if len(ids) == 1}
    getters = {target for text in code.values() for target, method in _RETURNING_METHOD.findall(text)
               if target in classes and method == f"get{target}"}
    graph = {}
    for source, text in code.items():
        names = set(_CONSTRUCTOR.findall(text))
        variables = defaultdict(set)
        for target, variable in _TYPED_VARIABLE.findall(text):
            variables[variable].add(target)
        for receiver, _ in _DIRECT_CALL.findall(text):
            if receiver in classes:
                names.add(receiver)
            elif len(variables[receiver]) == 1:
                names.update(variables[receiver])
        names.update(getter[3:] for _, getter, _ in _FACTORY_CHAIN.findall(text) if getter[3:] in getters)
        outgoing = {classes[name] for name in names if name in classes}
        graph[source] = outgoing - {source}
    return graph


def expand_shortlist(candidates: list[Candidate], sources: Sequence[Artifact], targets: Sequence[Artifact],
                     similarities: np.ndarray, threshold: float) -> list[Candidate]:
    """Keep the first four reranked files, then choose up to three one-hop files by hybrid score."""
    graph = dependency_graph(targets)
    target_index = {target.id: index for index, target in enumerate(targets)}
    source_index = {source.id: index for index, source in enumerate(sources)}
    selected = []
    for source_id, group in groupby(candidates, key=lambda row: row.source.id):
        ranked = list(group)
        seeds = ranked[:SEED_COUNT]
        seed_ids = {row.target.id for row in seeds}
        score_row = similarities[source_index[source_id]]
        reachable = {target for seed in seeds for target in graph.get(seed.target.id, ())} - seed_ids
        neighbors = sorted(reachable, key=lambda target: (-score_row[target_index[target]], target))
        additions = [Candidate(seeds[0].source, targets[target_index[target]], float(score_row[target_index[target]]))
                     for target in neighbors[:DEPENDENCY_COUNT] if score_row[target_index[target]] >= threshold]
        used = seed_ids | {candidate.target.id for candidate in additions}
        fallbacks = [candidate for candidate in ranked[SEED_COUNT:] if candidate.target.id not in used]
        selected.extend((seeds + additions + fallbacks)[:DEPENDENCY_TOP_K])
    return selected
