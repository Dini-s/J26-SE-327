import csv
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agents.repository_agent.parsers.class_structure_parser import (
    parse_repository_structure,
)
from agents.repository_agent.parsers.dependency_resolver import (
    resolve_repository_dependencies,
)
from agents.repository_agent.services.technology_detector import (
    detect_repository_technology,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPOSITORY_ROOT = PROJECT_ROOT / "data" / "user_repositories"

# Active multi-language V2 analyzers.
STRUCTURE_V2_MODULE = "agents.repository_agent.analysis.structure_analyzer_v2"
DEPENDENCY_V2_MODULE = "agents.repository_agent.dependency.dependency_analyzer_v2"
ARCHITECTURE_V2_MODULE = "agents.repository_agent.architecture.architecture_analyzer_v2"
ARCHITECTURE_IDENTIFIER_V2_MODULE = (
    "agents.repository_agent.architecture.architecture_identifier_v2"
)
# Git evolution analysis remains the existing implementation.
EVOLUTION_SCRIPT = (
    PROJECT_ROOT / "agents" / "repository_agent" / "evolution" / "evolution_analyzer.py"
)


def _run_script(*args: str) -> str:
    """Run an analyzer using the current Python environment."""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    result = subprocess.run(
        [sys.executable, *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )

    if result.returncode != 0:
        print(f"Analyzer command failed: {args}")
        if result.stdout:
            print(result.stdout)
        if result.stderr:
            print(result.stderr)
        raise RuntimeError(
            f"Analysis stage failed: {' '.join(args)}. "
            "Check the API server terminal for details."
        )

    if result.stdout:
        print(result.stdout)
    return result.stdout


def _read_csv(path: Path) -> list[dict]:
    """Read an analyzer CSV output, including a valid header-only CSV."""
    if not path.is_file():
        raise RuntimeError(f"Expected analysis output was not created: {path}")

    with path.open("r", newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def _read_json(path: Path) -> dict:
    """Read a JSON analyzer output."""
    if not path.is_file():
        raise RuntimeError(f"Expected analysis output was not created: {path}")

    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def _compact_class_declaration(declaration: dict) -> dict:
    """Remove source-code text while retaining class-level structural metadata."""

    def select_fields(items, allowed_fields):
        return [
            {key: item[key] for key in allowed_fields if key in item} for item in items
        ]

    return {
        "name": declaration.get("name"),
        "qualified_name": declaration.get("qualified_name"),
        "kind": declaration.get("kind"),
        "modifiers": declaration.get("modifiers", []),
        "annotations": declaration.get("annotations", []),
        "extends": declaration.get("extends", []),
        "implements": declaration.get("implements", []),
        "parent_class": declaration.get("parent_class"),
        "start_line": declaration.get("start_line"),
        "end_line": declaration.get("end_line"),
        "fields": select_fields(
            declaration.get("fields", []),
            ["name", "type", "modifiers", "annotations", "start_line", "end_line"],
        ),
        "constructors": [
            {
                **{
                    key: constructor[key]
                    for key in [
                        "name",
                        "modifiers",
                        "annotations",
                        "start_line",
                        "end_line",
                    ]
                    if key in constructor
                },
                "parameters": select_fields(
                    constructor.get("parameters", []),
                    ["name", "type", "annotations"],
                ),
            }
            for constructor in declaration.get("constructors", [])
        ],
        "methods": [
            {
                **{
                    key: method[key]
                    for key in [
                        "name",
                        "return_type",
                        "modifiers",
                        "annotations",
                        "start_line",
                        "end_line",
                    ]
                    if key in method
                },
                "parameters": select_fields(
                    method.get("parameters", []),
                    ["name", "type", "annotations"],
                ),
            }
            for method in declaration.get("methods", [])
        ],
    }


def _build_class_structure_payload(parsed_result: dict) -> dict:
    """Build a compact, serializable class structure payload."""
    files = []

    for file_result in parsed_result.get("results", []):
        relative_path = file_result.get("repository_relative_path")
        files.append(
            {
                "file_path": relative_path,
                "language": file_result.get("language"),
                "status": file_result.get("status"),
                "syntax_errors": file_result.get("syntax_errors"),
                "declarations": [
                    {
                        **_compact_class_declaration(declaration),
                        "package": file_result.get("package"),
                        "file_path": relative_path,
                    }
                    for declaration in file_result.get("declarations", [])
                ],
            }
        )

    return {
        "total_files_discovered": parsed_result.get("total_files_discovered", 0),
        "total_files_parsed": parsed_result.get("total_files_parsed", 0),
        "total_declarations": sum(
            len(file_result["declarations"]) for file_result in files
        ),
        "files": files,
    }


def _finding_summary(findings: list[dict]) -> dict:
    """Create a summary without assuming every finding has every optional field."""
    finding_types = sorted({row.get("finding_type") or "UNKNOWN" for row in findings})

    return {
        "total_candidates": len(findings),
        "confirmed": sum(
            1 for row in findings if str(row.get("status", "")).lower() == "confirmed"
        ),
        "candidate": sum(
            1 for row in findings if str(row.get("status", "")).lower() == "candidate"
        ),
        "by_type": {
            finding_type: sum(
                1
                for row in findings
                if (row.get("finding_type") or "UNKNOWN") == finding_type
            )
            for finding_type in finding_types
        },
    }


def analyze_registered_repository(repository_id: str) -> dict:
    """Run V2 structure/dependency/architecture plus class and Git analysis."""
    # Validate UUID-like ID before using it in a filesystem path.
    if not repository_id or any(
        char not in "0123456789abcdef-" for char in repository_id.lower()
    ):
        raise ValueError("Invalid repository ID.")

    repo_path = (REPOSITORY_ROOT / repository_id).resolve()
    if repo_path.parent != REPOSITORY_ROOT.resolve():
        raise ValueError("Invalid repository path.")

    if not repo_path.is_dir() or not (repo_path / ".git").exists():
        raise FileNotFoundError("Clone the repository before analyzing it.")

    run_id = str(uuid4())
    started_at = datetime.now(timezone.utc).isoformat()

    # Repository-specific V2 output paths.
    structure_v2_file = (
        PROJECT_ROOT / "data" / "structural_v2" / f"{repository_id}_structure_v2.csv"
    )
    dependency_v2_file = (
        PROJECT_ROOT
        / "data"
        / "dependencies_v2"
        / f"{repository_id}_dependencies_v2.csv"
    )
    dependency_v2_audit_file = (
        PROJECT_ROOT
        / "data"
        / "dependencies_v2"
        / f"{repository_id}_dependency_audit_v2.csv"
    )
    unresolved_v2_file = (
        PROJECT_ROOT
        / "data"
        / "dependencies_v2"
        / f"{repository_id}_unresolved_imports_v2.csv"
    )
    architecture_v2_metrics_file = (
        PROJECT_ROOT
        / "data"
        / "architecture_v2"
        / f"{repository_id}_architecture_metrics_v2.csv"
    )
    architecture_v2_findings_file = (
        PROJECT_ROOT
        / "data"
        / "architecture_v2"
        / f"{repository_id}_architecture_findings_v2.csv"
    )
    architecture_v2_audit_file = (
        PROJECT_ROOT
        / "data"
        / "architecture_v2"
        / f"{repository_id}_architecture_audit_v2.json"
    )
    architecture_identification_file = (
        PROJECT_ROOT
        / "data"
        / "architecture_v2"
        / f"{repository_id}_architecture_identification_v2.json"
    )

    # Existing Git evolution outputs.
    evolution_file = (
        PROJECT_ROOT / "data" / "evolution" / f"{repository_id}_evolution.csv"
    )
    file_evolution_file = (
        PROJECT_ROOT / "data" / "evolution" / f"{repository_id}_file_evolution.csv"
    )

    # ---------------------------------------------------------
    # 1. Multi-language structure analysis V2
    # ---------------------------------------------------------
    _run_script("-m", STRUCTURE_V2_MODULE, str(repo_path))
    structure_rows = _read_csv(structure_v2_file)

    # ---------------------------------------------------------
    # 2. Multi-language dependency analysis V2
    # ---------------------------------------------------------
    _run_script("-m", DEPENDENCY_V2_MODULE, str(repo_path))
    dependency_rows = _read_csv(dependency_v2_file)
    dependency_v2_audit_rows = _read_csv(dependency_v2_audit_file)
    unresolved_v2_rows = _read_csv(unresolved_v2_file)

    # ---------------------------------------------------------
    # 3. Architecture analysis V2
    # ---------------------------------------------------------
    _run_script("-m", ARCHITECTURE_V2_MODULE, str(repo_path))
    architecture_rows = _read_csv(architecture_v2_metrics_file)
    architecture_findings_rows = _read_csv(architecture_v2_findings_file)
    architecture_v2_audit = _read_json(architecture_v2_audit_file)

    # ---------------------------------------------------------
    # 4. Architecture identification V2
    # ---------------------------------------------------------
    _run_script(
        "-m",
        ARCHITECTURE_IDENTIFIER_V2_MODULE,
        str(repo_path),
    )

    architecture_identification = _read_json(architecture_identification_file)

    # ---------------------------------------------------------
    # 4. Git evolution analysis
    # ---------------------------------------------------------
    _run_script(str(EVOLUTION_SCRIPT), str(repo_path))
    evolution_rows = _read_csv(evolution_file)
    file_evolution_rows = _read_csv(file_evolution_file)

    evolution_summary = dict(evolution_rows[0]) if evolution_rows else {}
    for field in (
        "commit_count",
        "contributor_count",
        "files_changed",
        "total_insertions",
        "total_deletions",
        "total_churn",
    ):
        try:
            value = evolution_summary.get(field)
            evolution_summary[field] = int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            evolution_summary[field] = None

    # ---------------------------------------------------------
    # 5. Multi-language class structure and dependency analysis
    # ---------------------------------------------------------
    class_structure_result = parse_repository_structure(str(repo_path))
    class_dependency_result = resolve_repository_dependencies(
        class_structure_result["results"]
    )
    class_structure_payload = _build_class_structure_payload(class_structure_result)

    # ---------------------------------------------------------
    # 6. Technology detection
    # ---------------------------------------------------------
    technology_info = detect_repository_technology(repo_path)
    completed_at = datetime.now(timezone.utc).isoformat()

    architecture_v2_summary = {
        "structural_modules": architecture_v2_audit.get("structural_modules", 0),
        "dependency_edges": architecture_v2_audit.get("accepted_dependency_edges", 0),
        "invalid_dependency_edges": architecture_v2_audit.get(
            "invalid_dependency_edges", 0
        ),
        "circular_dependency_groups": architecture_v2_audit.get(
            "circular_dependency_groups", 0
        ),
        "modules_in_cycles": architecture_v2_audit.get("modules_in_cycles", 0),
        "architecture_findings": len(architecture_findings_rows),
    }

    return {
        "repository_id": repository_id,
        "run_id": run_id,
        "started_at": started_at,
        "completed_at": completed_at,
        "status": "Analysis Complete",
        "language": technology_info.get("language"),
        "technology": technology_info.get("technology"),
        "summary": {
            "packages": len(structure_rows),
            "dependency_edges": len(dependency_rows),
            "architecture_packages": len(architecture_rows),
            "files_with_evolution": len(file_evolution_rows),
        },
        # Compatibility keys now expose V2 results as the primary results.
        "structure": structure_rows,
        "dependencies": dependency_rows,
        "architecture": architecture_rows,
        "architecture_findings": architecture_findings_rows,
        "architecture_findings_summary": _finding_summary(architecture_findings_rows),
        # Class-level parser and dependency resolver outputs.
        "class_structure_analysis": {
            "status": "completed",
            **class_structure_payload,
        },
        "class_dependency_analysis": class_dependency_result,
        # Git evolution outputs.
        "evolution": evolution_rows,
        "evolution_summary": evolution_summary,
        "file_evolution": file_evolution_rows,
        "file_evolution_count": len(file_evolution_rows),
        # Explicit V2 detail bundle.
        "architecture_v2": {
            "structure": structure_rows,
            "dependencies": dependency_rows,
            "dependency_audit": dependency_v2_audit_rows,
            "unresolved_imports": unresolved_v2_rows,
            "metrics": architecture_rows,
            "findings": architecture_findings_rows,
            "audit": architecture_v2_audit,
            "summary": architecture_v2_summary,
        },
        "architecture_identification": architecture_identification,
    }
