import argparse
import csv
import subprocess
from collections import defaultdict
from pathlib import Path

from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
)
from agents.repository_agent.parsers.module_identity import (
    get_module_identity,
)
from agents.repository_agent.analysis.structure_analyzer_v2 import (
    LANGUAGE_COLUMNS,
)


BASE_DIR = Path.cwd()

REPOSITORIES = {
    "R01_spring_petclinic": {
        "path": "data/raw/R01_spring_petclinic",
        "snapshot": "500158f732419217507c7656904b8e6aa1bcc0d6",
        "since": "2025-09-29T16:37:54+01:00",
        "until": "2026-09-29T16:37:54+01:00",
    },
    "R12_django": {
        "path": "data/raw/R12_django",
        "snapshot": "56b3b1bf02099ec86c6a4ef7ed17dd674689cedd",
        "since": "2025-12-12T09:53:47-05:00",
        "until": "2026-12-12T09:53:47-05:00",
    },
    "R14_mern_social": {
        "path": "data/raw/R14_mern_social",
        "snapshot": "4a81f6c87b98fe54a8c92d33a6302f58876ecde1",
        "since": "2019-07-15T01:26:06+06:00",
        "until": "2020-07-15T01:26:06+06:00",
    },
}

STRUCTURAL_DIR = Path("data/structural_v2_scope_combined")
OUTPUT_DIR = Path("data/processed")

COMMIT_MARKER = "--EVOLUTION-COMMIT--"


def run_git(repo_path, arguments):
    command = [
        "git",
        "-c",
        "gc.auto=0",
        "-c",
        "maintenance.auto=false",
        "-c",
        "core.commitGraph=false",
        "-c",
        "core.quotePath=false",
        "-C",
        str(repo_path),
        *arguments,
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )

    return result.stdout


def verify_snapshot(repo_path, expected_commit):
    actual_commit = run_git(repo_path, ["rev-parse", "HEAD"]).strip()

    if actual_commit != expected_commit:
        raise RuntimeError(
            f"Snapshot mismatch in {repo_path.name}.\n"
            f"Expected: {expected_commit}\n"
            f"Actual:   {actual_commit}"
        )


def load_structural_modules(repository):
    file_path = STRUCTURAL_DIR / f"{repository}_structure_v2.csv"

    if not file_path.is_file():
        raise FileNotFoundError(file_path)

    with file_path.open("r", encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))

    module_ids = set()

    for row in rows:
        module_id = row["module_id"]

        if module_id in module_ids:
            raise ValueError(f"Duplicate structural module: {repository} / {module_id}")

        module_ids.add(module_id)

    return rows


def discover_current_module_files(repo_path):
    """
    Reproduce the Structural V2 file-to-module mapping.
    """

    records = discover_source_files(
        str(repo_path),
        include_tests=False,
    )

    file_to_module = {}

    for record in records:
        language = record.get("language")

        if language not in LANGUAGE_COLUMNS:
            continue

        if record.get("source_type") != "production_candidate":
            continue

        relative_path = Path(record["file_path"])
        absolute_path = repo_path / relative_path
        relative_key = relative_path.as_posix()

        if relative_key in file_to_module:
            raise ValueError(f"Duplicate discovered file: {relative_key}")

        try:
            content = absolute_path.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise RuntimeError(
                f"Could not read current source file {absolute_path}: {exc}"
            ) from exc

        identity = get_module_identity(
            repo_path,
            absolute_path,
            language,
            content,
        )

        if identity is None:
            continue

        file_to_module[relative_key] = identity["module_id"]

    return file_to_module


def collect_git_history(repo_path, since, until):
    """
    Collect one batched Git history query.

    --no-renames intentionally keeps old and new paths
    separate. Historical paths are mapped only when they
    exactly match a current production source path.
    """

    arguments = [
        "log",
        "HEAD",
        f"--since={since}",
        f"--until={until}",
        "--no-merges",
        "--no-renames",
        "--numstat",
        f"--format={COMMIT_MARKER}%H%x09%an%x09%ae",
    ]

    output = run_git(repo_path, arguments)

    current_commit = None
    current_author = None
    changes = []

    for line in output.splitlines():
        if line.startswith(COMMIT_MARKER):
            metadata = line[len(COMMIT_MARKER) :].split("\t")

            if len(metadata) != 3:
                raise ValueError(f"Unexpected Git commit metadata: {line}")

            current_commit = metadata[0]
            author_name = metadata[1].strip()
            author_email = metadata[2].strip().lower()

            current_author = author_email if author_email else author_name
            continue

        if not line.strip():
            continue

        parts = line.split("\t", 2)

        if len(parts) != 3:
            raise ValueError(f"Unexpected Git numstat line: {line}")

        if current_commit is None:
            raise ValueError("Git file change appeared before commit metadata.")

        insertions_text, deletions_text, file_path = parts

        insertions = 0 if insertions_text == "-" else int(insertions_text)
        deletions = 0 if deletions_text == "-" else int(deletions_text)

        changes.append(
            {
                "commit": current_commit,
                "author": current_author,
                "file_path": file_path.replace("\\", "/"),
                "insertions": insertions,
                "deletions": deletions,
            }
        )

    return changes


def analyze_repository(repository, config):
    repo_path = Path(config["path"]).resolve()

    if not repo_path.is_dir():
        raise FileNotFoundError(repo_path)

    verify_snapshot(repo_path, config["snapshot"])

    structural_modules = load_structural_modules(repository)

    file_to_module = discover_current_module_files(repo_path)

    structural_ids = {row["module_id"] for row in structural_modules}

    discovered_ids = set(file_to_module.values())

    if structural_ids != discovered_ids:
        missing = structural_ids - discovered_ids
        unexpected = discovered_ids - structural_ids

        raise ValueError(
            f"Structural/discovery module mismatch for {repository}.\n"
            f"Missing: {sorted(missing)}\n"
            f"Unexpected: {sorted(unexpected)}"
        )

    statistics = {
        module_id: {
            "commits": set(),
            "contributors": set(),
            "files": set(),
            "insertions": 0,
            "deletions": 0,
        }
        for module_id in structural_ids
    }

    audit_rows = []

    history = collect_git_history(
        repo_path,
        config["since"],
        config["until"],
    )

    for change in history:
        relative_path = change["file_path"]
        module_id = file_to_module.get(relative_path)

        if module_id is None:
            audit_rows.append(
                {
                    "repository": repository,
                    "commit": change["commit"],
                    "author": change["author"],
                    "historical_file_path": relative_path,
                    "audit_status": ("not_in_current_production_snapshot"),
                    "insertions": change["insertions"],
                    "deletions": change["deletions"],
                }
            )
            continue

        module = statistics[module_id]

        module["commits"].add(change["commit"])

        if change["author"]:
            module["contributors"].add(change["author"])

        module["files"].add(relative_path)
        module["insertions"] += change["insertions"]
        module["deletions"] += change["deletions"]

    output_rows = []

    for structural_row in structural_modules:
        module_id = structural_row["module_id"]
        stats = statistics[module_id]

        commit_count = len(stats["commits"])
        insertions = stats["insertions"]
        deletions = stats["deletions"]

        output_rows.append(
            {
                "repository": repository,
                "module_id": module_id,
                "language": structural_row["language"],
                "module_path": structural_row["module_path"],
                "evolution_commit_count": commit_count,
                "evolution_contributor_count": len(stats["contributors"]),
                "evolution_files_changed": len(stats["files"]),
                "evolution_insertions": insertions,
                "evolution_deletions": deletions,
                "evolution_total_churn": insertions + deletions,
                "evolution_activity_status": (
                    "active" if commit_count else "zero_activity"
                ),
            }
        )

    print(
        f"{repository}: "
        f"modules={len(output_rows)}, "
        f"history_file_changes={len(history)}, "
        f"mapped={len(history) - len(audit_rows)}, "
        f"unmapped={len(audit_rows)}"
    )

    return output_rows, audit_rows


def main():
    parser = argparse.ArgumentParser(
        description="Generate module-level Evolution V2 features."
    )

    parser.add_argument(
        "--output-dir",
        default=str(OUTPUT_DIR),
    )

    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    all_features = []
    all_audit = []

    for repository, config in REPOSITORIES.items():
        features, audit = analyze_repository(
            repository,
            config,
        )

        all_features.extend(features)
        all_audit.extend(audit)

    feature_file = output_dir / "evolution_features_scope_update.csv"

    audit_file = output_dir / "evolution_mapping_audit_scope_update.csv"

    feature_fields = [
        "repository",
        "module_id",
        "language",
        "module_path",
        "evolution_commit_count",
        "evolution_contributor_count",
        "evolution_files_changed",
        "evolution_insertions",
        "evolution_deletions",
        "evolution_total_churn",
        "evolution_activity_status",
    ]

    audit_fields = [
        "repository",
        "commit",
        "author",
        "historical_file_path",
        "audit_status",
        "insertions",
        "deletions",
    ]

    with feature_file.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=feature_fields,
        )
        writer.writeheader()
        writer.writerows(all_features)

    with audit_file.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=audit_fields,
        )
        writer.writeheader()
        writer.writerows(all_audit)

    print("\n========== EVOLUTION V2 SUMMARY ==========")
    print(f"Total module records: {len(all_features)}")
    print(
        "Active modules:",
        sum(row["evolution_activity_status"] == "active" for row in all_features),
    )
    print(
        "Zero-activity modules:",
        sum(
            row["evolution_activity_status"] == "zero_activity" for row in all_features
        ),
    )
    print(f"Unmapped history records: {len(all_audit)}")
    print(f"Features saved: {feature_file}")
    print(f"Audit saved: {audit_file}")


if __name__ == "__main__":
    main()
