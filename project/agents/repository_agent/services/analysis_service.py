import csv
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path


from agents.repository_agent.services.technology_detector import (
    detect_repository_technology,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPOSITORY_ROOT = PROJECT_ROOT / "data" / "user_repositories"

STRUCTURE_SCRIPT = (
    PROJECT_ROOT / "agents" / "repository_agent" / "analysis" / "structure_analyzer.py"
)
DEPENDENCY_SCRIPT = (
    PROJECT_ROOT
    / "agents"
    / "repository_agent"
    / "dependency"
    / "dependency_analyzer.py"
)
ARCHITECTURE_SCRIPT = (
    PROJECT_ROOT
    / "agents"
    / "repository_agent"
    / "architecture"
    / "architecture_analyzer.py"
)
EVOLUTION_SCRIPT = (
    PROJECT_ROOT / "agents" / "repository_agent" / "evolution" / "evolution_analyzer.py"
)

# V2 analyzers
STRUCTURE_V2_SCRIPT = (
    PROJECT_ROOT
    / "agents"
    / "repository_agent"
    / "analysis"
    / "structure_analyzer_v2.py"
)

DEPENDENCY_V2_SCRIPT = (
    PROJECT_ROOT
    / "agents"
    / "repository_agent"
    / "dependency"
    / "dependency_analyzer_v2.py"
)

ARCHITECTURE_V2_SCRIPT = (
    PROJECT_ROOT
    / "agents"
    / "repository_agent"
    / "architecture"
    / "architecture_analyzer_v2.py"
)


def _run_script(*args: str) -> str:
    """Run an existing analyzer and return its console output."""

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
        print(f"Analyzer failed: {args[0]}")
        print(result.stdout)
        print(result.stderr)

        raise RuntimeError(
            f"Analysis stage failed: {Path(args[0]).name}. "
            "Check the API server terminal for details."
        )

    return result.stdout


def _read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        raise RuntimeError(f"Expected analysis output was not created: {path}")

    with path.open("r", newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def analyze_registered_repository(repository_id: str) -> dict:
    """Run structure, dependency, architecture and evolution analysis."""

    # IDs are UUIDs; validate before building filesystem paths.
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

    # Each registered repository gets its own output files.
    structure_file = (
        PROJECT_ROOT / "data" / "structural" / f"{repository_id}_structure.csv"
    )
    dependency_file = (
        PROJECT_ROOT / "data" / "dependencies" / f"{repository_id}_dependencies.csv"
    )
    architecture_file = (
        PROJECT_ROOT / "data" / "architecture" / f"{repository_id}_architecture.csv"
    )
    evolution_file = (
        PROJECT_ROOT / "data" / "evolution" / f"{repository_id}_evolution.csv"
    )
    file_evolution_file = (
        PROJECT_ROOT / "data" / "evolution" / f"{repository_id}_file_evolution.csv"
    )
    findings_file = (
        PROJECT_ROOT
        / "data"
        / "processed"
        / "architecture_violations"
        / f"{repository_id}_findings.csv"
    )

    # V2 output files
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

    # 1. Structure analysis
    _run_script(str(STRUCTURE_SCRIPT), str(repo_path))
    structure_rows = _read_csv(structure_file)

    # 2. Dependency analysis
    _run_script(
        str(DEPENDENCY_SCRIPT),
        str(repo_path),
        "--output-dir",
        str(PROJECT_ROOT / "data" / "dependencies"),
    )
    dependency_rows = _read_csv(dependency_file)

    # 3. Architecture analysis: consumes the two CSVs above
    _run_script(str(ARCHITECTURE_SCRIPT), str(repo_path))
    architecture_rows = _read_csv(architecture_file)
    # The analyzer always writes this file; an empty CSV means no candidates.
    findings_rows = _read_csv(findings_file) if findings_file.is_file() else []

    # 4. V2 structure analysis
    _run_script(
        "-m",
        "agents.repository_agent.analysis.structure_analyzer_v2",
        str(repo_path),
    )
    structure_v2_rows = _read_csv(structure_v2_file)

    # 5. V2 dependency analysis
    _run_script(
        "-m",
        "agents.repository_agent.dependency.dependency_analyzer_v2",
        str(repo_path),
    )
    dependency_v2_rows = _read_csv(dependency_v2_file)
    dependency_v2_audit_rows = _read_csv(dependency_v2_audit_file)
    unresolved_v2_rows = _read_csv(unresolved_v2_file)

    # 6. V2 architecture analysis
    _run_script(
        "-m",
        "agents.repository_agent.architecture.architecture_analyzer_v2",
        str(repo_path),
    )
    architecture_v2_metrics_rows = _read_csv(architecture_v2_metrics_file)
    architecture_v2_findings_rows = _read_csv(architecture_v2_findings_file)

    with architecture_v2_audit_file.open("r", encoding="utf-8") as file:
        architecture_v2_audit = json.load(file)

    # 7. Git evolution analysis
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
    technology_info = detect_repository_technology(repo_path)
    completed_at = datetime.now(timezone.utc).isoformat()

    return {
        "repository_id": repository_id,
        "run_id": run_id,
        "started_at": started_at,
        "completed_at": completed_at,
        "status": "Analysis Complete",
        "language": technology_info["language"],
        "technology": technology_info["technology"],
        "summary": {
            "packages": len(structure_rows),
            "dependency_edges": len(dependency_rows),
            "architecture_packages": len(architecture_rows),
            "files_with_evolution": len(file_evolution_rows),
        },
        "structure": structure_rows,
        "dependencies": dependency_rows,
        "architecture": architecture_rows,
        "architecture_findings": findings_rows,
        "architecture_findings_summary": {
            "total_candidates": len(findings_rows),
            "confirmed": sum(
                1
                for row in findings_rows
                if row.get("status", "").lower() == "confirmed"
            ),
            "candidate": sum(
                1
                for row in findings_rows
                if row.get("status", "").lower() == "candidate"
            ),
            "by_type": {
                finding_type: sum(
                    1
                    for row in findings_rows
                    if row.get("finding_type") == finding_type
                )
                for finding_type in sorted(
                    {row.get("finding_type", "UNKNOWN") for row in findings_rows}
                )
            },
        },
        "evolution": evolution_rows,  # retained for backward compatibility
        "evolution_summary": evolution_summary,
        "file_evolution": file_evolution_rows,
        "file_evolution_count": len(file_evolution_rows),
        # V2 analysis results
        "architecture_v2": {
            "structure": structure_v2_rows,
            "dependencies": dependency_v2_rows,
            "dependency_audit": dependency_v2_audit_rows,
            "unresolved_imports": unresolved_v2_rows,
            "metrics": architecture_v2_metrics_rows,
            "findings": architecture_v2_findings_rows,
            "audit": architecture_v2_audit,
            "summary": {
                "structural_modules": architecture_v2_audit["structural_modules"],
                "dependency_edges": architecture_v2_audit["accepted_dependency_edges"],
                "invalid_dependency_edges": architecture_v2_audit[
                    "invalid_dependency_edges"
                ],
                "circular_dependency_groups": architecture_v2_audit[
                    "circular_dependency_groups"
                ],
                "modules_in_cycles": architecture_v2_audit["modules_in_cycles"],
                "architecture_findings": len(architecture_v2_findings_rows),
            },
        },
    }
