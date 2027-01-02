import argparse
import csv
from collections import defaultdict
from pathlib import Path

from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
    to_windows_long_path,
)

from agents.repository_agent.parsers.module_identity import get_module_identity

LANGUAGE_COLUMNS = {
    "java": "java_files",
    "python": "python_files",
    "javascript": "javascript_files",
    "typescript": "typescript_files",
}


def analyze_repository(repo_path):
    repo_path = Path(repo_path).resolve()

    if not repo_path.is_dir():
        raise FileNotFoundError(f"Repository not found: {repo_path}")

    records = discover_source_files(str(repo_path), include_tests=False)
    modules = defaultdict(
        lambda: {
            "repository": repo_path.name,
            "module_id": "",
            "language": "",
            "module_path": "",
            "source_file_count": 0,
            "java_files": 0,
            "python_files": 0,
            "javascript_files": 0,
            "typescript_files": 0,
            "lines_of_code": 0,
            "unreadable_files": 0,
        }
    )

    processed = set()

    for record in records:
        language = record.get("language")
        if language not in LANGUAGE_COLUMNS:
            continue

        if record.get("source_type") != "production_candidate":
            continue

        relative_path = Path(record["file_path"])
        file_path = repo_path / relative_path

        if relative_path in processed:
            continue
        processed.add(relative_path)

        try:
            with open(
                to_windows_long_path(file_path),
                "r",
                encoding="utf-8",
                errors="replace",
            ) as file:
                content = file.read()
        except OSError as exc:
            print(f"[READ WARNING] {file_path}: {exc}")
            continue

        identity = get_module_identity(repo_path, file_path, language, content)

        if identity is None:
            continue

        module = modules[identity["module_id"]]
        module["module_id"] = identity["module_id"]
        module["language"] = identity["language"]
        module["module_path"] = identity["module_path"]
        module["source_file_count"] += 1
        module[LANGUAGE_COLUMNS[language]] += 1
        module["lines_of_code"] += content.count("\n") + (1 if content else 0)

    return sorted(
        modules.values(), key=lambda item: (item["language"], item["module_id"])
    )


def main():
    parser = argparse.ArgumentParser(
        description="Multi-language structural analyzer V2"
    )
    parser.add_argument("repo_path")
    parser.add_argument("--output-dir", default="data/structural_v2")
    args = parser.parse_args()

    repo_path = Path(args.repo_path).resolve()
    modules = analyze_repository(repo_path)

    output_dir = Path(args.output_dir)
    if not output_dir.is_absolute():
        output_dir = Path.cwd() / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / f"{repo_path.name}_structure_v2.csv"

    fields = [
        "repository",
        "module_id",
        "language",
        "module_path",
        "source_file_count",
        "java_files",
        "python_files",
        "javascript_files",
        "typescript_files",
        "lines_of_code",
        "unreadable_files",
    ]

    with output_file.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(modules)

    print(f"\nRepository: {repo_path.name}")
    print(f"Modules identified: {len(modules)}")
    print(f"Source files: {sum(m['source_file_count'] for m in modules)}")
    print(f"Output: {output_file}")

    for language in LANGUAGE_COLUMNS:
        count = sum(m[LANGUAGE_COLUMNS[language]] for m in modules)
        if count:
            print(f"{language}: {count}")


if __name__ == "__main__":
    main()
