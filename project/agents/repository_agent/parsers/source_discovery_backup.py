import os
from pathlib import Path

from agents.repository_agent.parsers.language_detector import detect_language


DEFAULT_EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".idea",
    ".vscode",
    "build",
    "dist",
    "coverage",
    "vendor",
    "site-packages",
}

PRODUCTION_EXCLUDED_DIRS = {
    "test",
    "tests",
    "testing",
    "testsuite",
    "testframework",
    "testfixtures",
    "test-fixtures",
    "integration-test",
    "integration-tests",
    "js_tests",
    "docs",
    "doc",
    "documentation",
    "asv_bench",
}

EXAMPLE_DIRS = {
    "example",
    "examples",
}

GENERATED_DIRS = {
    "generated",
    "generated-sources",
    "target",
    "out",
}

BENCHMARK_DIRS = {
    "benchmark",
    "benchmarks",
    "jmh",
}


def to_windows_long_path(file_path: Path) -> str:
    """Convert an absolute Windows path to extended-length format."""
    absolute_path = str(file_path.resolve())

    if os.name == "nt" and not absolute_path.startswith("\\\\?\\"):
        return "\\\\?\\" + absolute_path

    return absolute_path


def safe_is_file(file_path: Path) -> bool:
    try:
        return os.path.isfile(to_windows_long_path(file_path))
    except (OSError, ValueError):
        return False


def count_lines(file_path: Path) -> int:
    """Count source-file lines, supporting Windows long paths."""
    try:
        with open(
            to_windows_long_path(file_path),
            "r",
            encoding="utf-8",
            errors="replace",
        ) as file:
            return sum(1 for _ in file)
    except (OSError, PermissionError, ValueError):
        return 0


def classify_source_path(relative_path: str) -> dict:
    """Classify source files using repository-relative directory evidence."""

    parts = tuple(part.lower() for part in Path(relative_path).parts[:-1])

    path_lower = relative_path.lower()

    # Tests
    if any(part in TEST_DIRS for part in parts):
        return {"source_type": "test", "included": False}

    # Generated source
    if any(
        part in GENERATED_DIRS
        or part
        in {
            "proto-generated",
            "proto2-generated",
            "protobuf-generated",
            "generated-sources-java",
        }
        for part in parts
    ):
        return {"source_type": "generated", "included": False}

    # Benchmarks
    if any(part in BENCHMARK_DIRS for part in parts):
        return {"source_type": "benchmark", "included": False}

    # Development tooling
    if "dev-support" in parts:
        return {"source_type": "development_tooling", "included": False}

    # Build tooling
    if parts and parts[0] == ".mvn":
        return {"source_type": "build_tooling", "included": False}

    # Examples: only classify directory components before the source root.
    source_root_index = None

    for i in range(len(parts) - 2):
        if parts[i : i + 3] in (
            ("src", "main", "java"),
            ("src", "main", "python"),
            ("src", "main", "javascript"),
        ):
            source_root_index = i
            break

    if source_root_index is not None:
        pre_source_parts = parts[:source_root_index]
    else:
        pre_source_parts = parts

    if any(part in EXAMPLE_DIRS for part in pre_source_parts):
        return {"source_type": "example", "included": False}

    return {
        "source_type": "production_candidate",
        "included": True,
    }


TEST_DIRS = PRODUCTION_EXCLUDED_DIRS


def discover_source_files(
    repository_path: str,
    include_tests: bool = False,
    additional_exclusions: set[str] | None = None,
) -> list[dict]:
    """
    Discover supported source files in a repository.

    Returns repository-relative file paths, languages and LOC.
    """

    root = Path(repository_path).resolve()

    if not root.is_dir():
        raise ValueError(f"Invalid repository directory: {repository_path}")

    excluded_dirs = {name.lower() for name in DEFAULT_EXCLUDED_DIRS}

    if not include_tests:
        excluded_dirs.update(name.lower() for name in PRODUCTION_EXCLUDED_DIRS)

    if additional_exclusions:
        excluded_dirs.update(name.lower() for name in additional_exclusions)

    discovered_files = []

    for current_dir, dir_names, file_names in os.walk(root):
        dir_names[:] = [name for name in dir_names if name.lower() not in excluded_dirs]

        current_path = Path(current_dir)

        for file_name in file_names:
            file_path = current_path / file_name

            try:
                if not safe_is_file(file_path):
                    continue

                language = detect_language(file_name)

                if language is None:
                    continue

                relative_path = file_path.relative_to(root).as_posix()
                classification = classify_source_path(relative_path)

                if not include_tests and not classification["included"]:
                    continue

                discovered_files.append(
                    {
                        "file_path": relative_path,
                        "language": language,
                        "loc": count_lines(file_path),
                        "source_type": classification["source_type"],
                    }
                )

            except (OSError, ValueError):
                continue

    return sorted(
        discovered_files,
        key=lambda item: item["file_path"].lower(),
    )
