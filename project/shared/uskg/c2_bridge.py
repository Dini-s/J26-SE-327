"""Read Component 2 (Repository Intelligence) code files for C4. Read only.

What C2 writes, taken from its code (agents/repository_agent/services/uskg_graph_builder.py and
agents/repository_agent/acquisition/repository_loader.py), not assumed:

    (:Repository {id, name, url, provider, branch, status})-[:CONTAINS]->(:Package {id, module_id, ...})
    (:Package)-[:CONTAINS]->(:CodeFile {id: '<repository id>::<relative path>', file_path, file_name,
                                        language, module_id, lines_of_code, file_size_bytes})

C2 stores no source text on a CodeFile. It clones every repository to data/user_repositories/<repository id>
(repository ids are lowercase hex and '-'). C4 therefore reads the text of a C2 code file from that clone.

How C4 maps this onto its own model:
    project     = the Repository id (the key C2 uses everywhere)
    code target = the CodeFile node; C4's VERIFIED_TRACE edges point at it, matched as (c:CodeEntity|CodeFile)
A node that already carries :CodeEntity (C4's demo seed labels files :CodeFile:CodeEntity) is read by the
CodeEntity queries, so the C2 queries below skip it and no file is counted twice.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

# Labels a code target of a VERIFIED_TRACE may have: C4's CodeEntity or C2's CodeFile.
CODE_LABELS = "CodeEntity|CodeFile"

# C2 ids: see clone_repository() in C2's repository_loader.py.
_REPOSITORY_ID = re.compile(r"^[0-9a-f-]+$")
_MAX_TEXT_BYTES = 1_000_000

C2_CODE_FILES_QUERY = """
MATCH (repo:Repository)-[:CONTAINS]->(:Package)-[:CONTAINS]->(n:CodeFile)
WHERE NOT n:CodeEntity AND $type = 'code' AND ($project IS NULL OR repo.id = $project)
RETURN DISTINCT n.id AS id, 'code' AS type, '' AS text,
       n {.*, project: repo.id, repositoryName: repo.name, source: 'component-2'} AS props
"""

C2_REPOSITORIES_QUERY = """
MATCH (repo:Repository)
OPTIONAL MATCH (repo)-[:CONTAINS]->(:Package)-[:CONTAINS]->(f:CodeFile)
WHERE NOT f:CodeEntity
RETURN repo.id AS project, repo.name AS name, count(DISTINCT f) AS code_entities
"""

C2_CODE_FILE_COUNT_QUERY = """
MATCH (repo:Repository {id: $project})-[:CONTAINS]->(:Package)-[:CONTAINS]->(f:CodeFile)
WHERE NOT f:CodeEntity
RETURN count(DISTINCT f) AS n
"""


def repositories_dir() -> Path:
    """Where C2 clones repositories: C2_REPOSITORIES_DIR, else <project>/data/user_repositories (C2's CLONE_ROOT)."""
    configured = os.getenv("C2_REPOSITORIES_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "data" / "user_repositories"


def split_code_file_id(code_id: str) -> Optional[tuple[str, str]]:
    """'<repository id>::<relative path>' -> (repository id, relative path); None for any other id."""
    repository_id, sep, relative_path = (code_id or "").partition("::")
    if not sep or not relative_path or not _REPOSITORY_ID.match(repository_id):
        return None
    return repository_id, relative_path


def read_code_file(code_id: str, file_path: Optional[str] = None, root: Optional[Path] = None) -> str:
    """Source text of a C2 code file from C2's clone; '' when it is not a C2 id or the file is missing.

    Only files inside <root>/<repository id> are read, so an id or path cannot point elsewhere on disk.
    """
    parts = split_code_file_id(code_id)
    if parts is None:
        return ""
    repository_id, id_path = parts
    base = ((root or repositories_dir()) / repository_id).resolve()
    target = (base / (file_path or id_path)).resolve()
    if base not in target.parents or not target.is_file():
        return ""
    with open(target, "rb") as handle:
        return handle.read(_MAX_TEXT_BYTES).decode("utf-8", errors="replace")


def code_text(code_id: str, stored_text: str, props: Optional[dict[str, Any]] = None) -> str:
    """The text C4 judges: the stored text when the node has one, otherwise the C2 clone's file."""
    if stored_text:
        return stored_text
    return read_code_file(code_id, (props or {}).get("file_path"))


def merge_projects(rows: Iterable[dict[str, Any]], repositories: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add C2 repositories to C4's project list; a repository that already is a project gets its code files added."""
    merged = {row["project"]: dict(row) for row in rows}
    for repository in repositories:
        key = repository["project"]
        if key is None:
            continue
        row = merged.setdefault(key, {"project": key, "requirements": 0, "code_entities": 0, "links": 0, "decayed": 0})
        row["code_entities"] = int(row.get("code_entities") or 0) + int(repository.get("code_entities") or 0)
        if repository.get("name"):
            row["name"] = repository["name"]
    return sorted(merged.values(), key=lambda row: str(row["project"]))
