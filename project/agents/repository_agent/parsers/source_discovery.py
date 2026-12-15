from pathlib import Path

from agents.repository_agent.parsers.language_detector import detect_language


# Directories that should not be scanned.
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

# Exclude these from production architecture metrics by default.
PRODUCTION_EXCLUDED_DIRS = {
    "test",
    "tests",
    "testing",
    "js_tests",
    "docs",
    "doc",
    "documentation",
    "examples",
    "asv_bench",
}


def count_lines(file_path: Path) -> int:
    """Count source-file lines safely."""
    try:
        with file_path.open("r", encoding="utf-8", errors="replace") as file:
            return sum(1 for _ in file)
    except (OSError, PermissionError):
        return 0


def discover_source_files(
    repository_path: str,
    include_tests: bool = False,
    additional_exclusions: set[str] | None = None,
) -> list[dict]:
    """
    Discover supported source files in an unfamiliar repository.

    Returns repository-relative file paths, languages and LOC.
    """

    root = Path(repository_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError(f"Invalid repository directory: {repository_path}")

    excluded_dirs = set(DEFAULT_EXCLUDED_DIRS)

    if not include_tests:
        excluded_dirs.update(PRODUCTION_EXCLUDED_DIRS)

    if additional_exclusions:
        excluded_dirs.update(additional_exclusions)

    discovered_files = []

    for current_dir, dir_names, file_names in __import__("os").walk(root):
        # Prevent scanning excluded directories.
        dir_names[:] = [name for name in dir_names if name.lower() not in excluded_dirs]

        current_path = Path(current_dir)

        for file_name in file_names:
            file_path = current_path / file_name

            language = detect_language(str(file_path))

            if language is None:
                continue

            try:
                relative_path = file_path.relative_to(root).as_posix()
            except ValueError:
                continue

            discovered_files.append(
                {
                    "file_path": relative_path,
                    "language": language,
                    "loc": count_lines(file_path),
                }
            )

    return sorted(discovered_files, key=lambda item: item["file_path"].lower())
