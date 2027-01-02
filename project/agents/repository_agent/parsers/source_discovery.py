import os
from pathlib import Path, PurePosixPath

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

TEST_DIRS = {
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
}

DOCUMENTATION_DIRS = {
    "docs",
    "doc",
    "documentation",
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
    "proto-generated",
    "proto2-generated",
    "protobuf-generated",
    "generated-sources-java",
}

BENCHMARK_DIRS = {
    "benchmark",
    "benchmarks",
    "jmh",
    "asv_bench",
}

DEVELOPMENT_TOOLING_DIRS = {
    ".agents",
    "ci",
    "dev-support",
    "scripts",
}

BUILD_TOOLING_DIRS = {
    ".mvn",
}

BUILD_TOOLING_FILES = {
    "gruntfile.js",
    "gruntfile.cjs",
    "gruntfile.mjs",
    "gulpfile.js",
    "gulpfile.cjs",
    "gulpfile.mjs",
    "generate_pxi.py",
    "generate_version.py",
}

BUILD_CONFIG_PREFIXES = (
    "webpack.config.",
    "vite.config.",
    "rollup.config.",
    "babel.config.",
    "postcss.config.",
)

BUILD_CONFIG_NAMES = {
    "webpack.config.js",
    "webpack.config.cjs",
    "webpack.config.mjs",
    "vite.config.js",
    "vite.config.ts",
    "rollup.config.js",
    "babel.config.js",
}

TEST_FILE_NAMES = {
    "test.py",
    "tests.py",
    "test.js",
    "tests.js",
    "test.ts",
    "tests.ts",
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


def inspect_file(file_path: Path) -> dict:
    """
    Inspect file size and line count.

    read_status distinguishes genuinely empty files from read errors.
    """
    try:
        with open(to_windows_long_path(file_path), "rb") as file:
            content = file.read()

        text = content.decode("utf-8", errors="replace")
        loc = sum(1 for _ in text.splitlines())

        return {
            "loc": loc,
            "file_size_bytes": len(content),
            "is_empty": len(content) == 0,
            "read_status": "empty" if len(content) == 0 else "readable",
        }

    except (OSError, PermissionError, ValueError):
        return {
            "loc": 0,
            "file_size_bytes": None,
            "is_empty": None,
            "read_status": "read_error",
        }


def count_lines(file_path: Path) -> int:
    """Backward-compatible line-count helper."""
    return inspect_file(file_path)["loc"]


def classify_source_path(relative_path: str) -> dict:
    """
    Classify source files using repository-relative path evidence.

    Django's django/test directory contains production framework
    utilities and is treated as production source.

    Other test directories and test files remain excluded.
    """

    path = PurePosixPath(relative_path)

    parts = tuple(part.lower() for part in path.parts[:-1])
    filename = path.name.lower()

    def result(source_type: str, included: bool = False) -> dict:
        return {
            "source_type": source_type,
            "included": included,
        }

    # 1. Test directory classification
    is_django_test_framework = (
        len(parts) >= 2 and parts[0] == "django" and parts[1] == "test"
    )

    if any(part in TEST_DIRS for part in parts):
        if not is_django_test_framework:
            return result("test")

    # 2. Test file classification
    if filename in TEST_FILE_NAMES:
        return result("test")

    if (
        filename.startswith("test_")
        or filename.endswith("_test.py")
        or filename.endswith(".test.js")
        or filename.endswith(".test.jsx")
        or filename.endswith(".test.ts")
        or filename.endswith(".test.tsx")
        or filename.endswith(".spec.js")
        or filename.endswith(".spec.jsx")
        or filename.endswith(".spec.ts")
        or filename.endswith(".spec.tsx")
    ):
        return result("test")

    # 3. Generated source
    if any(part in GENERATED_DIRS for part in parts):
        return result("generated")

    # 4. Detect standard production source roots
    source_root_index = None

    for i in range(len(parts) - 2):
        if parts[i : i + 3] in (
            ("src", "main", "java"),
            ("src", "main", "python"),
            ("src", "main", "javascript"),
        ):
            source_root_index = i
            break

    # Production source roots take priority over example and benchmark
    # module/directory names.
    if source_root_index is not None:
        return result("production_candidate", included=True)

    # 5. Benchmarks
    if any(part in BENCHMARK_DIRS for part in parts):
        return result("benchmark")

    # 6. Documentation
    if any(part in DOCUMENTATION_DIRS for part in parts):
        return result("documentation")

    # 7. Examples
    is_example_module = any(
        part in EXAMPLE_DIRS or part.endswith("-examples") or part.endswith("_examples")
        for part in parts
    )

    if is_example_module:
        return result("example")

    # 8. Development tooling
    if any(part in DEVELOPMENT_TOOLING_DIRS for part in parts):
        return result("development_tooling")

    # 9. Build tooling
    if any(part in BUILD_TOOLING_DIRS for part in parts):
        return result("build_tooling")

    if filename in BUILD_TOOLING_FILES:
        return result("build_tooling")

    if filename.startswith(BUILD_CONFIG_PREFIXES):
        return result("build_tooling")

    if filename in BUILD_CONFIG_NAMES:
        return result("build_tooling")

    # 10. Application configuration
    if "config" in parts and filename in {
        "config.js",
        "config.ts",
        "config.py",
        "config.json",
    }:
        return result("configuration")

    return result("production_candidate", included=True)


def discover_source_files(
    repository_path: str,
    include_tests: bool = False,
    additional_exclusions: set[str] | None = None,
) -> list[dict]:
    """
    Discover supported source files in a repository.

    Returns repository-relative paths, languages, source classifications,
    LOC, file sizes and file-reading status.

    include_tests=True retains non-production classifications in the
    discovery result. Production eligibility remains available through
    the source_type field.
    """

    root = Path(repository_path).resolve()

    if not root.is_dir():
        raise ValueError(f"Invalid repository directory: {repository_path}")

    excluded_dirs = {name.lower() for name in DEFAULT_EXCLUDED_DIRS}

    if not include_tests:
        excluded_dirs.update(TEST_DIRS)
        excluded_dirs.update(DOCUMENTATION_DIRS)
        excluded_dirs.update(GENERATED_DIRS)

    if additional_exclusions:
        excluded_dirs.update(name.lower() for name in additional_exclusions)

    discovered_files = []

    for current_dir, dir_names, file_names in os.walk(root):
        current_path = Path(current_dir)

        relative_dir = current_path.relative_to(root).as_posix().lower()

        # Keep normal exclusions, but allow only Django's
        # framework directory: django/test/.
        dir_names[:] = [
            name
            for name in dir_names
            if (
                name.lower() not in excluded_dirs
                or (relative_dir == "django" and name.lower() == "test")
            )
        ]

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

                file_stats = inspect_file(file_path)

                discovered_files.append(
                    {
                        "file_path": relative_path,
                        "language": language,
                        "source_type": classification["source_type"],
                        "loc": file_stats["loc"],
                        "file_size_bytes": file_stats["file_size_bytes"],
                        "is_empty": file_stats["is_empty"],
                        "read_status": file_stats["read_status"],
                    }
                )

            except (OSError, ValueError):
                continue

    return sorted(
        discovered_files,
        key=lambda item: item["file_path"].lower(),
    )
