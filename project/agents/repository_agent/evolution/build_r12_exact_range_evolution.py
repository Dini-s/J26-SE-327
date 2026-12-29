import csv
import json
import subprocess
from collections import defaultdict
from pathlib import Path
from datetime import datetime, timezone

from agents.repository_agent.parsers.source_discovery import discover_source_files
from agents.repository_agent.parsers.module_identity import get_module_identity
from agents.repository_agent.analysis.structure_analyzer_v2 import LANGUAGE_COLUMNS


REPOSITORY = "R12_django"
REPO_PATH = Path("data/raw/R12_django").resolve()
STRUCTURAL_FILE = Path(
    "data/structural_v2_scope_combined/R12_django_structure_v2.csv"
)

START = "e95468ed97b1c250939da316218c39dad577ba32"
END = "56b3b1bf02099ec86c6a4ef7ed17dd674689cedd"

OUTPUT_DIR = Path("data/evolution/r12_exact_range_validation")

FEATURE_FILE = OUTPUT_DIR / "R12_historical_evolution_features.csv"
AUDIT_FILE = OUTPUT_DIR / "R12_historical_evolution_audit.csv"
MANIFEST_FILE = OUTPUT_DIR / "R12_historical_evolution_manifest.json"

MARKER = "--EVOLUTION-COMMIT--"


def git(args):
    command = [
        "git",
        "-c", "gc.auto=0",
        "-c", "maintenance.auto=false",
        "-c", "core.commitGraph=false",
        "-c", "core.quotePath=false",
        "-C", str(REPO_PATH),
        *args,
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return result.stdout.strip()


def verify_checkpoints():
    actual_head = git(["rev-parse", "HEAD"])

    if actual_head != END:
        raise RuntimeError(
            f"HEAD mismatch. Expected {END}, found {actual_head}"
        )

    git(["cat-file", "-e", f"{START}^{{commit}}"])
    git(["cat-file", "-e", f"{END}^{{commit}}"])

    subprocess.run(
        ["git", "-C", str(REPO_PATH), "merge-base", "--is-ancestor", START, END],
        check=True,
        capture_output=True,
    )


def load_structural_modules():
    if not STRUCTURAL_FILE.is_file():
        raise FileNotFoundError(STRUCTURAL_FILE)

    with STRUCTURAL_FILE.open(
        "r", encoding="utf-8-sig", newline=""
    ) as f:
        rows = list(csv.DictReader(f))

    ids = [row["module_id"] for row in rows]

    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate module IDs in structural snapshot.")

    return rows


def discover_current_module_files():
    records = discover_source_files(
        str(REPO_PATH),
        include_tests=False,
    )

    file_to_module = {}

    for record in records:
        language = record["language"]

        if language not in LANGUAGE_COLUMNS:
            continue

        if record["source_type"] != "production_candidate":
            continue

        relative_path = Path(record["file_path"])
        absolute_path = REPO_PATH / relative_path
        key = relative_path.as_posix()

        if key in file_to_module:
            raise ValueError(f"Duplicate source path: {key}")

        content = absolute_path.read_text(
            encoding="utf-8",
            errors="replace",
        )

        identity = get_module_identity(
            REPO_PATH,
            absolute_path,
            language,
            content,
        )

        if identity is not None:
            file_to_module[key] = identity["module_id"]

    return file_to_module


def collect_history():
    output = git([
        "log",
        f"{START}..{END}",
        "--no-merges",
        "--no-renames",
        "--numstat",
        f"--format={MARKER}%H%x09%an%x09%ae",
    ])

    changes = []
    commit = None
    author = None

    for line in output.splitlines():
        if line.startswith(MARKER):
            metadata = line[len(MARKER):].split("\t")

            if len(metadata) != 3:
                raise ValueError(f"Invalid commit metadata: {line}")

            commit = metadata[0]
            name = metadata[1].strip()
            email = metadata[2].strip().lower()
            author = email or name
            continue

        if not line.strip():
            continue

        parts = line.split("\t", 2)

        if len(parts) != 3 or commit is None:
            raise ValueError(f"Invalid numstat record: {line}")

        insertions = 0 if parts[0] == "-" else int(parts[0])
        deletions = 0 if parts[1] == "-" else int(parts[1])

        changes.append({
            "commit": commit,
            "author": author,
            "file_path": parts[2].replace("\\", "/"),
            "insertions": insertions,
            "deletions": deletions,
        })

    return changes


def main():
    if not REPO_PATH.is_dir():
        raise FileNotFoundError(REPO_PATH)

    if not STRUCTURAL_FILE.is_file():
        raise FileNotFoundError(STRUCTURAL_FILE)

    for path in (FEATURE_FILE, AUDIT_FILE, MANIFEST_FILE):
        if path.exists():
            raise FileExistsError(
                f"Refusing to overwrite existing file: {path}"
            )

    verify_checkpoints()

    structural_modules = load_structural_modules()
    structural_ids = {
        row["module_id"] for row in structural_modules
    }

    file_to_module = discover_current_module_files()
    discovered_ids = set(file_to_module.values())

    if structural_ids != discovered_ids:
        raise ValueError(
            "Structural/discovery mismatch.\n"
            f"Missing: {sorted(structural_ids - discovered_ids)}\n"
            f"Unexpected: {sorted(discovered_ids - structural_ids)}"
        )

    stats = {
        module_id: {
            "commits": set(),
            "contributors": set(),
            "files": set(),
            "insertions": 0,
            "deletions": 0,
        }
        for module_id in structural_ids
    }

    history = collect_history()
    audit = []

    for change in history:
        module_id = file_to_module.get(change["file_path"])

        if module_id is None:
            audit.append({
                "repository": REPOSITORY,
                "commit": change["commit"],
                "author": change["author"],
                "historical_file_path": change["file_path"],
                "audit_status": "not_in_current_production_snapshot",
                "insertions": change["insertions"],
                "deletions": change["deletions"],
            })
            continue

        module = stats[module_id]
        module["commits"].add(change["commit"])

        if change["author"]:
            module["contributors"].add(change["author"])

        module["files"].add(change["file_path"])
        module["insertions"] += change["insertions"]
        module["deletions"] += change["deletions"]

    features = []

    for row in structural_modules:
        module_id = row["module_id"]
        item = stats[module_id]

        commit_count = len(item["commits"])
        insertions = item["insertions"]
        deletions = item["deletions"]

        features.append({
            "repository": REPOSITORY,
            "module_id": module_id,
            "language": row["language"],
            "module_path": row["module_path"],
            "evolution_commit_count": commit_count,
            "evolution_contributor_count": len(item["contributors"]),
            "evolution_files_changed": len(item["files"]),
            "evolution_insertions": insertions,
            "evolution_deletions": deletions,
            "evolution_total_churn": insertions + deletions,
            "evolution_activity_status": (
                "active" if commit_count else "zero_activity"
            ),
        })

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    feature_fields = list(features[0].keys())
    audit_fields = [
        "repository",
        "commit",
        "author",
        "historical_file_path",
        "audit_status",
        "insertions",
        "deletions",
    ]

    with FEATURE_FILE.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=feature_fields)
        writer.writeheader()
        writer.writerows(features)

    with AUDIT_FILE.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=audit_fields)
        writer.writeheader()
        writer.writerows(audit)

    manifest = {
        "repository": REPOSITORY,
        "start_commit": START,
        "end_commit": END,
        "git_range": f"{START}..{END}",
        "non_merge_commit_count": int(
            git(["rev-list", "--count", "--no-merges", f"{START}..{END}"])
        ),
        "history_file_change_records": len(history),
        "mapped_history_records": len(history) - len(audit),
        "unmapped_history_records": len(audit),
        "structural_module_count": len(structural_modules),
        "active_module_count": sum(
            r["evolution_activity_status"] == "active" for r in features
        ),
        "zero_activity_module_count": sum(
            r["evolution_activity_status"] == "zero_activity"
            for r in features
        ),
        "total_insertions": sum(r["evolution_insertions"] for r in features),
        "total_deletions": sum(r["evolution_deletions"] for r in features),
        "total_churn": sum(r["evolution_total_churn"] for r in features),
        "mapping_policy": "current_production_snapshot_exact_path",
        "limitations": [
            "Historical file changes are mapped using current production source paths.",
            "Deleted and renamed historical paths may remain unmapped.",
            "Unmapped records are not automatically classified as production changes.",
            "Evolution activity is not ground-truth architecture drift.",
        ],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    with MANIFEST_FILE.open("x", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print("\n===== R12 EXACT-RANGE EVOLUTION SUMMARY =====")
    print("Structural modules:", len(features))
    print("Active modules:", manifest["active_module_count"])
    print("Zero-activity modules:", manifest["zero_activity_module_count"])
    print("History records:", len(history))
    print("Mapped records:", len(history) - len(audit))
    print("Unmapped records:", len(audit))
    print("Insertions:", manifest["total_insertions"])
    print("Deletions:", manifest["total_deletions"])
    print("Total churn:", manifest["total_churn"])
    print("\nSaved:")
    print(FEATURE_FILE)
    print(AUDIT_FILE)
    print(MANIFEST_FILE)


if __name__ == "__main__":
    main()
