"""Data access and aggregation for the dashboard (no web framework in here, so it is testable).

Two data sources are combined:
* run logs written by the pipeline (``data/runs/<run>/events.jsonl``), for live progress,
* Neo4j (the USKG), when reachable, for the persisted graph.
Processed datasets (``data/processed/<name>/``) supply artifact text and ground truth.
"""

import json
import os
import re
import time
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = Path(os.getenv("DASHBOARD_RUNS_DIR", PROJECT_ROOT / "data" / "runs"))
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"


# ---------------------------------------------------------------- run logs
def read_events(run_dir: Path) -> list[dict[str, Any]]:
    """All parseable events of a run (a half-written last line is ignored)."""
    events: list[dict[str, Any]] = []
    with open(run_dir / "events.jsonl", encoding="utf-8") as fh:
        for line in fh:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                break
    return events


@lru_cache(maxsize=4)
def load_dataset(name: str) -> dict[str, Any]:
    """Artifacts (by id) and ground-truth pairs of a processed dataset ({} if missing)."""
    base = PROCESSED_DIR / name
    if not (base / "artifacts.json").exists():
        return {"artifacts": {}, "truth": set()}
    artifacts = {a["id"]: a for a in json.loads((base / "artifacts.json").read_text(encoding="utf-8"))}
    truth = {(t["source_id"], t["target_id"]) for t in json.loads((base / "traces.json").read_text(encoding="utf-8"))}
    return {"artifacts": artifacts, "truth": truth}


# ---------------------------------------------------------------- Neo4j
_neo_cache: dict[str, Any] = {"at": 0.0, "value": None}


def _neo4j_driver() -> Any:
    from neo4j import GraphDatabase

    return GraphDatabase.driver(
        os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.getenv("NEO4J_PASSWORD", "")),
        connection_timeout=2,
        max_transaction_retry_time=1,
    )


def neo4j_status(ttl: float = 5.0) -> dict[str, Any]:
    """Connectivity and node/edge counts, cached briefly so polling never hammers the DB."""
    if _neo_cache["value"] is not None and time.time() - _neo_cache["at"] < ttl:
        return _neo_cache["value"]
    result: dict[str, Any] = {"connected": False, "uri": os.getenv("NEO4J_URI", "bolt://localhost:7687")}
    try:
        with _neo4j_driver() as driver:
            driver.verify_connectivity()
            counts = {}
            for key, query in {
                "requirements": "MATCH (n:Requirement) RETURN count(n) AS c",
                "code_entities": "MATCH (n:CodeEntity|CodeFile) RETURN count(n) AS c",
                "verified_traces": "MATCH ()-[v:VERIFIED_TRACE]->() RETURN count(v) AS c",
                "decayed": "MATCH ()-[v:VERIFIED_TRACE {status:'decayed'}]->() RETURN count(v) AS c",
                "decay_flags": "MATCH (d:DecayFlag) RETURN count(d) AS c",
            }.items():
                records, _, _ = driver.execute_query(query)
                counts[key] = records[0]["c"]
            result.update(connected=True, counts=counts)
    except Exception as exc:  # any failure (refused, auth, missing driver) just means "not connected"
        result["error"] = f"{type(exc).__name__}: {exc}"[:200]
    _neo_cache.update(at=time.time(), value=result)
    return result


# ---------------------------------------------------------------- LLM server
def llm_status() -> dict[str, Any]:
    """Whether the configured OpenAI-compatible server answers (the API key is never returned)."""
    base = (os.getenv("LLM_BASE_URL") or "").rstrip("/")
    if not base:
        return {"configured": False}
    if urlsplit(base).hostname == "api.deepseek.com":
        url = base + "/models"
    else:
        root = base[:-3] if base.endswith("/v1") else base
        url = root + "/api/version"
    request = urllib.request.Request(url)
    if os.getenv("LLM_API_KEY"):
        request.add_header("Authorization", f"Bearer {os.getenv('LLM_API_KEY')}")
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return {"configured": True, "reachable": True, "model": os.getenv("LLM_MODEL"),
                    "info": json.loads(response.read().decode())}
    except Exception as exc:
        return {"configured": True, "reachable": False, "model": os.getenv("LLM_MODEL"),
                "error": f"{type(exc).__name__}"}


def neo4j_projects() -> list[dict[str, Any]]:
    """Projects (repositories) in the graph with node / link counts, for the project selector."""
    from shared.uskg import c2_bridge
    from shared.uskg.client import _PROJECTS_QUERY

    with _neo4j_driver() as driver:
        records, _, _ = driver.execute_query(_PROJECTS_QUERY)
        repositories, _, _ = driver.execute_query(c2_bridge.C2_REPOSITORIES_QUERY)
    # C2's Repository nodes are projects too (key: repository id), with their CodeFile count
    return c2_bridge.merge_projects([dict(r) for r in records], [dict(r) for r in repositories])


def _c2_code_files(driver: Any, project: Optional[str]) -> int:
    """CodeFile nodes that C2 wrote for this repository (read-only; 0 for projects that are not C2 repositories)."""
    from shared.uskg import c2_bridge
    rows, _, _ = driver.execute_query(c2_bridge.C2_CODE_FILE_COUNT_QUERY, project=project)
    return int(rows[0]["n"]) if rows else 0


def neo4j_candidate_targets(project: Optional[str]) -> int:
    """How many things the pipeline can shortlist for a project: code, test and design elements (the same kinds as stage 1)."""
    with _neo4j_driver() as driver:
        rows, _, _ = driver.execute_query(
            """MATCH (c:CodeEntity) WHERE coalesce(c.kind,'code') IN ['code','test','design']
                 AND coalesce(c.project, c.repo, c.dataset) = $project
               RETURN count(c) AS n""", project=project)
        c2_files = _c2_code_files(driver, project)
    return (int(rows[0]["n"]) if rows else 0) + c2_files


def neo4j_unlinked(project: Optional[str]) -> dict[str, Any]:
    """Requirements of a project that no VERIFIED_TRACE starts from yet, plus how many requirements / code files it has."""
    with _neo4j_driver() as driver:
        rows, _, _ = driver.execute_query(
            """MATCH (r:Requirement) WHERE coalesce(r.project, r.repo, r.dataset) = $project
               RETURN r.id AS id, EXISTS { (r)-[:VERIFIED_TRACE]->() } AS linked,
                      COUNT { (r)-[:VERIFIED_TRACE {status:'pending_review'}]->() } AS pending,
                      EXISTS { MATCH (r)-[v:VERIFIED_TRACE]->() WHERE coalesce(v.status,'verified') = 'verified' } AS approved ORDER BY r.id""", project=project)
        code, _, _ = driver.execute_query(
            """MATCH (c:CodeEntity) WHERE coalesce(c.kind,'code') = 'code' AND coalesce(c.project, c.repo, c.dataset) = $project
               RETURN count(c) AS n""", project=project)
        links, _, _ = driver.execute_query(
            """MATCH (r:Requirement)-[v:VERIFIED_TRACE]->() WHERE coalesce(r.project, r.repo, r.dataset) = $project
               RETURN count(v) AS n""", project=project)
        c2_files = _c2_code_files(driver, project)
    unlinked = [r["id"] for r in rows if not r["linked"]]
    return {"awaitingApproval": sum(not r.get("approved", False) for r in rows), "pendingReview": sum(r.get("pending", 0) for r in rows), "requirements": len(rows), "unlinked": len(unlinked), "ids": unlinked[:200], "codeFiles": code[0]["n"] + c2_files, "links": links[0]["n"]}


# ---------------------------------------------------------------- trace links of one project (for the React dashboard)
def _present_status(row: dict[str, Any]) -> str:
    """Return the user-facing state without changing the authoritative USKG status."""
    status = row.get("status") or "verified"
    if status == "pending_review" and row.get("review") == "unsure" and row.get("reviewedHash") == row.get("textHash"):
        return "deferred"
    if status == "verified" and row.get("review") == "correct" and row.get("reviewedHash") == row.get("textHash"):
        return "verified"
    return status


def neo4j_links(project: str, max_links: int = 2000) -> dict[str, Any]:
    """Every VERIFIED_TRACE of a project with its reason, the DecayFlags and the requirements that have no link (read-only)."""
    where = "coalesce(r.project, r.repo, r.dataset) = $project"
    with _neo4j_driver() as driver:
        links, _, _ = driver.execute_query(
            f"""MATCH (r:Requirement)-[v:VERIFIED_TRACE]->(c:CodeEntity|CodeFile) WHERE {where}
                RETURN r.id AS requirement, coalesce(r.text, '') AS requirementText, c.id AS code, coalesce(c.kind, 'code') AS codeKind,
                       coalesce(v.status, 'verified') AS status, v.confidence AS confidence, coalesce(v.justification, '') AS reason,
                       v.textHash AS textHash, v.humanReview AS review, v.reviewedHash AS reviewedHash,
                       toString(v.verifiedAt) AS verifiedAt, toString(v.lastCheckedAt) AS lastCheckedAt
                ORDER BY r.id, v.confidence DESC LIMIT $n""", project=project, n=max_links)
        flags, _, _ = driver.execute_query(
            f"""MATCH (r:Requirement)-[:HAS_DECAY]->(d:DecayFlag) WHERE {where}
                RETURN r.id AS requirement, d.codeEntityId AS code, d.previousConfidence AS previousConfidence,
                       coalesce(d.reason, '') AS reason, toString(d.flaggedAt) AS flaggedAt, toString(d.resolvedAt) AS resolvedAt ORDER BY d.flaggedAt DESC LIMIT 500""", project=project)
        orphans, _, _ = driver.execute_query(
            f"""MATCH (r:Requirement) WHERE NOT EXISTS {{ MATCH (r)-[v:VERIFIED_TRACE]->() WHERE coalesce(v.status,'verified') = 'verified' }} AND {where}
                RETURN r.id AS requirement, coalesce(r.text, '') AS requirementText ORDER BY r.id""", project=project)
        counts, _, _ = driver.execute_query(
            """MATCH (r:Requirement) WHERE coalesce(r.project, r.repo, r.dataset) = $project WITH count(r) AS requirements
               OPTIONAL MATCH (c:CodeEntity) WHERE coalesce(c.project, c.repo, c.dataset) = $project
               RETURN requirements, count(c) AS codeEntities""", project=project)
        c2_files = _c2_code_files(driver, project)
        totals, _, _ = driver.execute_query(
            """MATCH (r:Requirement)-[v:VERIFIED_TRACE]->(c:CodeEntity|CodeFile)
               WHERE coalesce(r.project, r.repo, r.dataset) = $project
               RETURN count(v) AS total,
                      count(CASE WHEN coalesce(v.status,'verified') = 'verified' THEN 1 END) AS approved,
                      count(CASE WHEN v.status = 'pending_review' AND coalesce(v.humanReview,'') = 'unsure' AND v.reviewedHash IS NOT NULL AND v.reviewedHash = v.textHash THEN 1 END) AS deferred,
                      count(CASE WHEN v.status = 'pending_review' AND NOT (coalesce(v.humanReview,'') = 'unsure' AND v.reviewedHash IS NOT NULL AND v.reviewedHash = v.textHash) THEN 1 END) AS needsReview,
                      count(CASE WHEN v.status = 'rejected' THEN 1 END) AS rejected,
                      count(CASE WHEN v.status = 'decayed' THEN 1 END) AS broken""", project=project)

    def cut(text: Any, n: int) -> str:
        return (text or "")[:n]

    presented = [{**dict(r), "status": _present_status(dict(r)), "requirementText": cut(r["requirementText"], 400), "reason": cut(r["reason"], 700)} for r in links]
    total = dict(totals[0]) if totals else {}
    return {
        "project": project,
        "requirements": counts[0]["requirements"] if counts else 0,
        "codeEntities": (counts[0]["codeEntities"] if counts else 0) + c2_files,
        "links": presented,
        "totals": {"all": total.get("total", 0), "verified": total.get("approved", 0), "deferred": total.get("deferred", 0),
                   "pending_review": total.get("needsReview", 0), "rejected": total.get("rejected", 0), "decayed": total.get("broken", 0)},
        "decayFlags": [{**dict(r), "reason": cut(r["reason"], 700)} for r in flags],
        "orphans": [{**dict(r), "requirementText": cut(r["requirementText"], 400)} for r in orphans],
    }


def neo4j_review_queue(project: str, state: str = "needs_review", page: int = 1, page_size: int = 40,
                       requirement: Optional[str] = None, code: Optional[str] = None) -> dict[str, Any]:
    """Read the complete review queue with server-side pagination."""
    allowed = {"needs_review", "deferred", "verified", "rejected", "decayed", "all"}
    if state not in allowed:
        raise ValueError("state must be needs_review, deferred, verified, rejected, decayed or all")
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    predicates = {
        "needs_review": "v.status = 'pending_review' AND NOT (coalesce(v.humanReview,'') = 'unsure' AND v.reviewedHash IS NOT NULL AND v.reviewedHash = v.textHash)",
        "deferred": "v.status = 'pending_review' AND (coalesce(v.humanReview,'') = 'unsure' AND v.reviewedHash IS NOT NULL AND v.reviewedHash = v.textHash)",
        "verified": "coalesce(v.status,'verified') = 'verified'",
        "rejected": "v.status = 'rejected'",
        "decayed": "v.status = 'decayed'",
        "all": "true",
    }
    where = predicates[state]
    if requirement:
        where += " AND r.id = $requirement"
    if code:
        where += " AND c.id = $code"
    with _neo4j_driver() as driver:
        rows, _, _ = driver.execute_query(
            f"""MATCH (r:Requirement)-[v:VERIFIED_TRACE]->(c:CodeEntity|CodeFile)
                WHERE coalesce(r.project, r.repo, r.dataset) = $project AND {where}
                RETURN r.id AS requirement, coalesce(r.text,'') AS requirementText, c.id AS code,
                       coalesce(c.kind,'code') AS codeKind, coalesce(v.status,'verified') AS uskgStatus,
                       v.confidence AS confidence, coalesce(v.justification,'') AS reason,
                       v.textHash AS textHash, v.humanReview AS review, v.reviewedHash AS reviewedHash,
                       toString(v.lastCheckedAt) AS lastCheckedAt
                ORDER BY r.id, c.id SKIP $skip LIMIT $limit""",
            project=project, requirement=requirement, code=code, skip=(page - 1) * page_size, limit=page_size)
        count, _, _ = driver.execute_query(
            f"""MATCH (r:Requirement)-[v:VERIFIED_TRACE]->(c:CodeEntity|CodeFile)
                WHERE coalesce(r.project, r.repo, r.dataset) = $project AND {where}
                RETURN count(v) AS total""", project=project, requirement=requirement, code=code)
    items = []
    for row in rows:
        item = dict(row)
        # the query names the stored status `uskgStatus`; without it every queue item fell back to "verified" and showed as Approved
        item["status"] = _present_status({**item, "status": item.get("uskgStatus")})
        item["requirementText"] = item["requirementText"][:400]
        item["reason"] = item["reason"][:700]
        items.append(item)
    return {"project": project, "state": state, "page": page, "pageSize": page_size,
            "total": count[0]["total"] if count else 0, "items": items}


def strip_license(text: str) -> str:
    """Drop a leading /* ... */ block when it is a copyright / licence header (useless for judging a link)."""
    stripped = text.lstrip()
    if stripped.startswith("/*"):
        end = stripped.find("*/")
        if end != -1 and re.search(r"copyright|license", stripped[:end], re.IGNORECASE):
            return stripped[end + 2 :].lstrip()
    return text


def neo4j_code_text(code_id: str, limit: Optional[int] = 6000) -> str:
    """The stored text of one code entity (read-only), for the labelling page."""
    with _neo4j_driver() as driver:
        rows, _, _ = driver.execute_query("MATCH (c:CodeEntity|CodeFile {id: $id}) RETURN coalesce(c.text, '') AS text, properties(c) AS props LIMIT 1", id=code_id)
    from shared.uskg import c2_bridge
    # C2 stores no text on a CodeFile: read it from C2's clone
    text = c2_bridge.code_text(code_id, rows[0]["text"], rows[0]["props"]) if rows else ""
    return text if limit is None else strip_license(text)[:limit]


# ---------------------------------------------------------------- USKG graph (Neo4j)
def _trim(text: Any, n: int = 1200) -> str:
    return (text or "")[:n]


GRAPH_MODES = ("links", "code", "requirements", "all")
# kind shown in the dashboard for each label a component may write (first match wins); everything is read-only here
_KIND_BY_LABEL = [("Repository", "repository"), ("Package", "package"), ("CodeFile", "code"), ("CodeEntity", "code"),
                  ("EvolutionFeature", "evolution"), ("Finding", "finding"), ("Document", "document"), ("UserStory", "story"),
                  ("AcceptanceCriterion", "criterion"), ("TechnicalTask", "task"), ("AnalysisFinding", "analysis"),
                  ("Risk", "risk"), ("Requirement", "requirement")]
_CODE_LABELS = ["Repository", "Package", "CodeEntity", "EvolutionFeature", "Finding"]
_REQ_LABELS = ["Requirement", "Document", "UserStory", "AcceptanceCriterion", "TechnicalTask", "AnalysisFinding", "Risk"]
_STRUCTURE_RELS = "CONTAINS|DEPENDS_ON|HAS_EVOLUTION|INVOLVES_PACKAGE|FROM_DOCUMENT|HAS_STORY|HAS_CRITERION|HAS_TASK|HAS_FINDING|HAS_RISK|SIMILAR_TO"


def _prop_view(props: dict[str, Any]) -> dict[str, Any]:
    """Short, JSON-safe copy of node properties for the inspector (long text is left to the dedicated text field)."""
    out: dict[str, Any] = {}
    for key, value in props.items():
        if key in ("id", "text", "source", "dataset", "repo", "project"):
            continue
        if isinstance(value, (list, tuple)):
            value = ", ".join(str(v) for v in value)
        out[key] = value if isinstance(value, (int, float, bool)) or value is None else str(value)[:300]
    return out


def _structure(driver: Any, project: Optional[str], labels: list[str], nodes: dict[str, dict], edges: list[dict]) -> None:
    """Add the nodes C1 / C2 wrote for a project (repository, packages, files, requirement details ...) and their relationships."""
    records, _, _ = driver.execute_query(
        """MATCH (n) WHERE any(l IN labels(n) WHERE l IN $labels)
             AND ($project IS NULL OR coalesce(n.project, n.repo, n.dataset) = $project)
           RETURN n.id AS id, labels(n) AS labels, properties(n) AS props LIMIT 1500""", labels=labels, project=project)
    key: dict[str, str] = {}
    for r in records:
        kind = next((k for l, k in _KIND_BY_LABEL if l in r["labels"]), None)
        if kind is None or r["id"] is None:
            continue
        gid = f"{'r' if kind == 'requirement' else 'c' if kind == 'code' else 's'}:{r['id']}"
        key[r["id"]] = gid
        props = r["props"]
        label = (r["id"] if kind in ("code", "requirement") else props.get("name") or props.get("cycle_id") or props.get("text") or r["id"])
        if kind == "package":
            label = str(label).rsplit(".", 1)[-1] if not str(label).startswith("templates") else str(label)
        node = nodes.setdefault(gid, {"id": gid, "label": str(label), "kind": kind, "text": _trim(props.get("text"))})
        node["props"] = _prop_view(props)
        if kind == "code":
            node["codeKind"] = props.get("kind", "code")
        if kind == "requirement" and "orphan" in node:
            node.pop("orphan")
    if not key:
        return
    rels, _, _ = driver.execute_query(
        f"""MATCH (a)-[r:{_STRUCTURE_RELS}]->(b) WHERE a.id IN $ids AND b.id IN $ids
            RETURN a.id AS a, type(r) AS rel, b.id AS b, properties(r) AS props""", ids=list(key))
    for r in rels:
        edges.append({"from": key[r["a"]], "to": key[r["b"]], "category": "rel", "rel": r["rel"],
                      "confidence": (r["props"] or {}).get("similarity")})


def neo4j_uskg_graph(max_traces: int = 400, max_orphans: int = 40, project: Optional[str] = None, mode: str = "links") -> dict[str, Any]:
    """The USKG as the dashboard shows it.

    ``links`` (default): requirements, linked code entities, VERIFIED_TRACE edges (verified or decayed), DecayFlag nodes
    with HAS_DECAY edges, plus some orphan requirements. ``code``: the structure C2 wrote (repository, packages, files,
    dependencies, evolution, findings). ``requirements``: the requirements with the C1 details around them. ``all``: everything.
    """
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    if mode not in GRAPH_MODES:
        mode = "links"
    if mode in ("code", "requirements"):
        with _neo4j_driver() as driver:
            _structure(driver, project, _CODE_LABELS if mode == "code" else _REQ_LABELS, nodes, edges)
        return {"source": "neo4j", "mode": mode, "nodes": list(nodes.values()), "edges": edges}

    def req(rid: str, text: Any = "", **extra: Any) -> str:
        nid = f"r:{rid}"
        nodes.setdefault(nid, {"id": nid, "label": rid, "kind": "requirement", "text": _trim(text), **extra})
        return nid

    with _neo4j_driver() as driver:
        traces, _, _ = driver.execute_query(
            """MATCH (r:Requirement)-[v:VERIFIED_TRACE]->(c:CodeEntity|CodeFile)
               WHERE $project IS NULL OR coalesce(r.project, r.repo, r.dataset) = $project
               RETURN r.id AS s, coalesce(r.text,'') AS rtext, c.id AS t, coalesce(c.text,'') AS ctext,
                      coalesce(c.kind,'code') AS ckind,
                      CASE WHEN v.status = 'pending_review' AND (coalesce(v.humanReview,'') = 'unsure' AND v.reviewedHash IS NOT NULL AND v.reviewedHash = v.textHash)
                           THEN 'deferred' ELSE coalesce(v.status,'verified') END AS status,
                      v.confidence AS confidence,
                      v.justification AS reasoning, toString(v.lastCheckedAt) AS checked
               LIMIT $n""", n=max_traces, project=project)
        flags, _, _ = driver.execute_query(
            """MATCH (r:Requirement)-[:HAS_DECAY]->(d:DecayFlag)
               WHERE d.resolvedAt IS NULL AND ($project IS NULL OR coalesce(r.project, r.repo, r.dataset) = $project)
               RETURN r.id AS rid, coalesce(r.text,'') AS rtext, toString(id(d)) AS did, d.codeEntityId AS cid,
                      d.previousConfidence AS prev, d.reason AS reason, toString(d.flaggedAt) AS at
               LIMIT 200""", project=project)
        orphans, _, _ = driver.execute_query(
            """MATCH (r:Requirement)
               WHERE NOT EXISTS { MATCH (r)-[v:VERIFIED_TRACE]->() WHERE coalesce(v.status,'verified') = 'verified' }
                 AND ($project IS NULL OR coalesce(r.project, r.repo, r.dataset) = $project)
               RETURN r.id AS rid, coalesce(r.text,'') AS rtext LIMIT $n""", n=max_orphans, project=project)

    for t in traces:
        rn = req(t["s"], t["rtext"])
        cn = f"c:{t['t']}"
        nodes.setdefault(cn, {"id": cn, "label": t["t"], "kind": "code", "codeKind": t["ckind"], "text": _trim(t["ctext"])})
        edges.append({"from": rn, "to": cn, "category": t["status"] or "verified",
                      "confidence": t["confidence"], "reasoning": t["reasoning"], "checked": t["checked"]})
    for f in flags:
        rn = req(f["rid"], f["rtext"])
        dn = f"d:{f['did']}"
        nodes[dn] = {"id": dn, "label": "DecayFlag", "kind": "decayflag", "text": f["reason"] or "",
                     "codeEntityId": f["cid"], "previousConfidence": f["prev"], "flaggedAt": f["at"]}
        edges.append({"from": rn, "to": dn, "category": "has_decay", "confidence": f["prev"], "reasoning": f["reason"], "checked": f["at"]})
    for o in orphans:
        req(o["rid"], o["rtext"], orphan=True)
    if mode == "all":
        with _neo4j_driver() as driver:
            _structure(driver, project, _CODE_LABELS + _REQ_LABELS, nodes, edges)
    return {"source": "neo4j", "mode": mode, "nodes": list(nodes.values()), "edges": edges}


# ---------------------------------------------------------------- pipeline stages and run summaries
RESULTS_FILE = PROJECT_ROOT / "data" / "results" / "summary.json"


def load_results() -> dict[str, Any]:
    """Measured evaluation results recorded in data/results/summary.json (plus any saved decay-injection report)."""
    data = json.loads(RESULTS_FILE.read_text(encoding="utf-8")) if RESULTS_FILE.exists() else {}
    decay_files = sorted((RESULTS_FILE.parent).glob("decay_injection_*.json"))
    data["decay_injection"] = json.loads(decay_files[-1].read_text(encoding="utf-8")) if decay_files else None
    return data


def redis_status() -> dict[str, Any]:
    """Whether the redis package is installed and a server answers (decay events need both)."""
    try:
        import redis
    except ImportError:
        return {"installed": False, "reachable": False}
    try:
        redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"), socket_connect_timeout=1).ping()
        return {"installed": True, "reachable": True}
    except Exception:
        return {"installed": True, "reachable": False}
