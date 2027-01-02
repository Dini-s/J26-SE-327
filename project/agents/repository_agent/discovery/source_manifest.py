import argparse
import csv
import subprocess
from pathlib import Path

from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
)


REASON_MAP = {
    "production_candidate": "no_exclusion_rule_matched",
    "example": "example_directory",
    "test": "test_directory",
    "generated": "generated_directory",
    "benchmark": "benchmark_directory",
    "development_tooling": "development_tooling_directory",
    "build_tooling": "build_tooling_directory",
    "configuration": "configuration_file",
    "documentation": "documentation_directory",
}


FIELDNAMES = [
    "repository_id",
    "snapshot_id",
    "file_path",
    "language",
    "source_type",
    "included",
    "reason",
    "loc",
    "file_size_bytes",
    "is_empty",
    "read_status",
]


def get_snapshot_id(
    repository_path: Path,
    supplied_snapshot: str | None = None,
):
    """Get the supplied snapshot ID or current Git commit."""

    if supplied_snapshot:
        return supplied_snapshot

    try:
        result = subprocess.run(
            ["git", "-C", str(repository_path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    except (subprocess.CalledProcessError, FileNotFoundError):
        return "working_tree"


def discover_manifest(
    repository_path: str,
    repository_id: str,
    snapshot_id: str | None = None,
):
    """Generate a snapshot-aware manifest using shared discovery."""

    root = Path(repository_path).resolve()

    if not root.is_dir():
        raise ValueError(f"Invalid repository directory: {repository_path}")

    actual_snapshot = get_snapshot_id(root, snapshot_id)

    discovered_files = discover_source_files(
        repository_path=str(root),
        include_tests=True,
    )

    manifest = []

    for item in discovered_files:
        source_type = item["source_type"]

        manifest.append(
            {
                "repository_id": repository_id,
                "snapshot_id": actual_snapshot,
                "file_path": item["file_path"],
                "language": item["language"],
                "source_type": source_type,
                "included": source_type == "production_candidate",
                "reason": REASON_MAP.get(
                    source_type,
                    "other_exclusion",
                ),
                "loc": item["loc"],
                "file_size_bytes": item["file_size_bytes"],
                "is_empty": item["is_empty"],
                "read_status": item["read_status"],
            }
        )

    return sorted(
        manifest,
        key=lambda item: item["file_path"].lower(),
    )


def save_manifest(
    manifest: list[dict],
    output_path: Path,
):
    """Save manifest records as CSV."""

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with output_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=FIELDNAMES,
        )

        writer.writeheader()
        writer.writerows(manifest)


def main():
    parser = argparse.ArgumentParser(
        description="Generate a repository source manifest"
    )

    parser.add_argument("--repo", required=True)
    parser.add_argument("--repo-id", required=True)
    parser.add_argument("--snapshot-id", default=None)
    parser.add_argument("--output", default=None)

    args = parser.parse_args()

    manifest = discover_manifest(
        repository_path=args.repo,
        repository_id=args.repo_id,
        snapshot_id=args.snapshot_id,
    )

    output_path = (
        Path(args.output)
        if args.output
        else Path("data/manifests") / f"{args.repo_id}_source_manifest.csv"
    )

    save_manifest(manifest, output_path)

    included = sum(row["included"] for row in manifest)

    excluded = len(manifest) - included

    read_errors = sum(row["read_status"] == "read_error" for row in manifest)

    empty_files = sum(row["is_empty"] is True for row in manifest)

    print("\nSource manifest generated successfully.")
    print(f"Repository: {args.repo_id}")
    print(
        "Snapshot:",
        manifest[0]["snapshot_id"] if manifest else "unknown",
    )
    print(f"Total source files: {len(manifest)}")
    print(f"Production candidates: {included}")
    print(f"Excluded records: {excluded}")
    print(f"Empty files: {empty_files}")
    print(f"Read errors: {read_errors}")
    print(f"Output: {output_path}")


if __name__ == "__main__":
    main()
