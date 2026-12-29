import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from agents.repository_agent.evolution.build_r14_exact_range_evolution import (
    REPOSITORY,
    REPO_PATH,
    START,
    END,
    git,
    parse_history,
)

OUTPUT_DIR = ROOT / "data/evolution/r14_exact_range_validation"
OUTPUT_FILE = OUTPUT_DIR / "R14_historical_evolution_audit_v2.csv"

def classify(path):
    p = Path(path)
    name = p.name.lower()
    suffix = p.suffix.lower()

    if path.startswith(".github/"):
        return "repository_configuration"
    if name.startswith("readme"):
        return "documentation"
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp"}:
        return "asset"
    if name == "package.json":
        return "dependency_manifest"
    if name in {"package-lock.json", "yarn.lock", "pnpm-lock.yaml"}:
        return "dependency_lockfile"
    if name.startswith(("webpack.config.", "vite.config.", "rollup.config.")):
        return "build_tooling"
    return "other_non_application_file"

history = parse_history()
production_paths = {item["path"]: item for item in history}

changed_paths = git(
    "diff", "--name-status", "--no-renames", START, END
)

rows = []

for line in changed_paths.splitlines():
    status, path = line.split("\t", 1)
    path = path.replace("\\", "/")

    if path in production_paths:
        item = production_paths[path]
        rows.append({
            "repository": REPOSITORY,
            "historical_file_path": path,
            "git_change_status": status,
            "scope_status": "included_production_source",
            "source_type": "production_candidate",
            "module_id": item["module_id"],
        })
    else:
        rows.append({
            "repository": REPOSITORY,
            "historical_file_path": path,
            "git_change_status": status,
            "scope_status": "excluded_from_application_evolution",
            "source_type": classify(path),
            "module_id": "",
        })

if len(rows) != 25:
    raise ValueError(f"Expected 25 changed paths, found {len(rows)}")

included = sum(r["scope_status"] == "included_production_source" for r in rows)
excluded = len(rows) - included

if included != 16 or excluded != 9:
    raise ValueError(f"Unexpected audit totals: included={included}, excluded={excluded}")

if OUTPUT_FILE.exists():
    raise FileExistsError(f"Refusing to overwrite {OUTPUT_FILE}")

fields = [
    "repository",
    "historical_file_path",
    "git_change_status",
    "scope_status",
    "source_type",
    "module_id",
]

with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)

print(f"Corrected audit created: {OUTPUT_FILE}")
print(f"Included application files: {included}")
print(f"Excluded repository files: {excluded}")

for category in sorted({r["source_type"] for r in rows}):
    count = sum(r["source_type"] == category for r in rows)
    print(f"{category}: {count}")
