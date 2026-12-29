import csv
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from agents.repository_agent.parsers.source_discovery import classify_source_path
from agents.repository_agent.parsers.module_identity import get_module_identity

REPOSITORY = "R14_mern_social"
REPO_PATH = ROOT / "data/raw/R14_mern_social"

START = "0486d1a1f306da37a206e81e956b7f22065c3749"
END = "4a81f6c87b98fe54a8c92d33a6302f58876ecde1"

STRUCTURAL_FILE = ROOT / "data/structural_v2/R14_mern_social_structure_v2.csv"
OUTPUT_DIR = ROOT / "data/evolution/r14_exact_range_validation"

FEATURE_FILE = OUTPUT_DIR / "R14_historical_evolution_features.csv"
AUDIT_FILE = OUTPUT_DIR / "R14_historical_evolution_audit.csv"
MANIFEST_FILE = OUTPUT_DIR / "R14_historical_evolution_manifest.json"

FEATURE_FIELDS = [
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

AUDIT_FIELDS = [
    "repository",
    "historical_file_path",
    "git_change_status",
    "scope_status",
    "source_type",
    "module_id",
]

EXPECTED_TOTALS = {
    "files": 16,
    "insertions": 61,
    "deletions": 53,
    "churn": 114,
    "active_modules": 7,
    "zero_activity_modules": 4,
}


def git(*args):
    result = subprocess.run(
        ["git", "-C", str(REPO_PATH), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return result.stdout


def load_structural_modules():
    with STRUCTURAL_FILE.open(
        "r", encoding="utf-8-sig", newline=""
    ) as file:
        rows = list(csv.DictReader(file))

    modules = {}

    for row in rows:
        module_id = row["module_id"]

        if module_id in modules:
            raise ValueError(f"Duplicate structural module: {module_id}")

        modules[module_id] = row

    if len(modules) != 11:
        raise ValueError(f"Expected 11 structural modules, found {len(modules)}")

    return modules


def parse_history():
    output = git(
        "log",
        "--reverse",
        "--no-merges",
        "--format=COMMIT%x09%H%x09%an%x09%ae",
        "--numstat",
        f"{START}..{END}",
    )

    records = []
    current_commit = None
    current_author = None
    current_email = None

    for line in output.splitlines():
        if line.startswith("COMMIT\t"):
            parts = line.split("\t", 3)
            current_commit = parts[1]
            current_author = parts[2]
            current_email = parts[3] if len(parts) > 3 else ""
            continue

        if not line.strip() or current_commit is None:
            continue

        parts = line.split("\t", 2)

        if len(parts) != 3:
            continue

        insertions, deletions, path = parts

        if insertions == "-" or deletions == "-":
            continue

        path = path.replace("\\", "/")
        extension = Path(path).suffix.lower()

        if extension not in {".js", ".jsx", ".ts", ".tsx"}:
            continue

        classification = classify_source_path(path)

        if (
            not classification.get("included", False)
            or classification.get("source_type") != "production_candidate"
        ):
            continue

        language = (
            "typescript" if extension in {".ts", ".tsx"} else "javascript"
        )

        identity = get_module_identity(
            REPO_PATH,
            REPO_PATH / Path(path),
            language,
            "",
        )

        if identity is None:
            continue

        records.append({
            "commit": current_commit,
            "author": current_author,
            "email": current_email,
            "path": path,
            "module_id": identity["module_id"],
            "language": identity["language"],
            "module_path": identity["module_path"],
            "insertions": int(insertions),
            "deletions": int(deletions),
        })

    return records


def build_features(modules, history):
    stats = {
        module_id: {
            "commits": set(),
            "contributors": set(),
            "files": set(),
            "insertions": 0,
            "deletions": 0,
        }
        for module_id in modules
    }

    for record in history:
        module_id = record["module_id"]

        if module_id not in stats:
            raise ValueError(
                f"Historical module not found in structural snapshot: {module_id}"
            )

        item = stats[module_id]
        item["commits"].add(record["commit"])

        if record["email"]:
            item["contributors"].add(record["email"].lower())
        elif record["author"]:
            item["contributors"].add(record["author"].lower())

        item["files"].add(record["path"])
        item["insertions"] += record["insertions"]
        item["deletions"] += record["deletions"]

    rows = []

    for module_id, structural in modules.items():
        item = stats[module_id]
        commit_count = len(item["commits"])

        rows.append({
            "repository": REPOSITORY,
            "module_id": module_id,
            "language": structural["language"],
            "module_path": structural["module_path"],
            "evolution_commit_count": commit_count,
            "evolution_contributor_count": len(item["contributors"]),
            "evolution_files_changed": len(item["files"]),
            "evolution_insertions": item["insertions"],
            "evolution_deletions": item["deletions"],
            "evolution_total_churn": (
                item["insertions"] + item["deletions"]
            ),
            "evolution_activity_status": (
                "active" if commit_count else "zero_activity"
            ),
        })

    return rows


def build_audit(history):
    changed_paths = git(
        "diff",
        "--name-status",
        "--no-renames",
        START,
        END,
    )

    production_paths = {item["path"]: item for item in history}
    audit = []

    for line in changed_paths.splitlines():
        parts = line.split("\t", 1)

        if len(parts) != 2:
            continue

        change_status, path = parts
        path = path.replace("\\", "/")

        if path in production_paths:
            item = production_paths[path]
            audit.append({
                "repository": REPOSITORY,
                "historical_file_path": path,
                "git_change_status": change_status,
                "scope_status": "included_production_source",
                "source_type": "production_candidate",
                "module_id": item["module_id"],
            })
            continue

        classification = classify_source_path(path)

        audit.append({
            "repository": REPOSITORY,
            "historical_file_path": path,
            "git_change_status": change_status,
            "scope_status": "excluded_from_application_evolution",
            "source_type": classification.get(
                "source_type", "non_application_file"
            ),
            "module_id": "",
        })

    return audit


def main():
    if not REPO_PATH.is_dir():
        raise FileNotFoundError(REPO_PATH)

    if git("rev-parse", "HEAD").strip() != END:
        raise ValueError("R14 repository HEAD does not match the end checkpoint.")

    if git("cat-file", "-t", START).strip() != "commit":
        raise ValueError("Start checkpoint is unavailable.")

    if git("cat-file", "-t", END).strip() != "commit":
        raise ValueError("End checkpoint is unavailable.")

    if git("merge-base", "--is-ancestor", START, END) is not None:
        pass

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    for path in (FEATURE_FILE, AUDIT_FILE, MANIFEST_FILE):
        if path.exists():
            raise FileExistsError(
                f"Refusing to overwrite existing output: {path}"
            )

    modules = load_structural_modules()
    history = parse_history()
    features = build_features(modules, history)
    audit = build_audit(history)

    total_files = sum(row["evolution_files_changed"] for row in features)
    insertions = sum(row["evolution_insertions"] for row in features)
    deletions = sum(row["evolution_deletions"] for row in features)
    active = sum(
        row["evolution_activity_status"] == "active" for row in features
    )
    zero = len(features) - active

    observed = {
        "files": total_files,
        "insertions": insertions,
        "deletions": deletions,
        "churn": insertions + deletions,
        "active_modules": active,
        "zero_activity_modules": zero,
    }

    if observed != EXPECTED_TOTALS:
        raise ValueError(
            f"Validation failed.\nExpected: {EXPECTED_TOTALS}\n"
            f"Observed: {observed}"
        )

    with FEATURE_FILE.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.DictWriter(file, fieldnames=FEATURE_FIELDS)
        writer.writeheader()
        writer.writerows(features)

    with AUDIT_FILE.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.DictWriter(file, fieldnames=AUDIT_FIELDS)
        writer.writeheader()
        writer.writerows(audit)

    manifest = {
        "repository": REPOSITORY,
        "start_commit": START,
        "end_commit": END,
        "git_range": f"{START}..{END}",
        "total_commits_including_merges": 19,
        "non_merge_commits": 16,
        "source_scope": "production_candidate JavaScript/TypeScript files",
        "module_mapping": "Structural V2 module_identity.py",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "validation": observed,
        "structural_module_count": len(modules),
        "history_source_record_count": len(history),
        "audit_record_count": len(audit),
        "label_status": (
            "No verified architecture-drift labels generated. "
            "Evolution activity features only."
        ),
    }

    with MANIFEST_FILE.open("w", encoding="utf-8") as file:
        json.dump(manifest, file, indent=2)

    print("R14 exact-range evolution extraction completed.")
    print(f"Features: {FEATURE_FILE}")
    print(f"Audit: {AUDIT_FILE}")
    print(f"Manifest: {MANIFEST_FILE}")
    print(f"Validation: {observed}")


if __name__ == "__main__":
    main()
