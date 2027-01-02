from pathlib import Path

# Directories that should never be scanned.
DEFAULT_EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".idea",
    ".vscode",
    ".pytest_cache",
    ".mypy_cache",
    ".next",
    ".nuxt",
    "site-packages",
}

# Directory names commonly associated with tests.
TEST_DIRS = {
    "test",
    "tests",
    "testing",
    "testsuite",
    "testfixtures",
    "test-fixtures",
    "integration-test",
    "integration-tests",
    "js_tests",
}

# Generated source directories.
GENERATED_DIRS = {
    "generated",
    "generated-sources",
    "generated-sources-java",
    "proto",
    "proto-generated",
    "proto2-generated",
    "protobuf-generated",
    "build",
    "target",
    "dist",
    "out",
}

# Benchmark directories.
BENCHMARK_DIRS = {
    "benchmark",
    "benchmarks",
    "jmh",
    "asv_bench",
}

# Documentation and example directories.
DOCUMENTATION_DIRS = {
    "docs",
    "doc",
    "documentation",
    "examples",
}


def classify_source_file(file_path: str) -> dict:
    """
    Classify a repository-relative source file.

    Returns:
        {
            "source_type": classification,
            "included": bool,
            "reason": explanation
        }
    """

    path = Path(file_path)
    parts = tuple(part.lower() for part in path.parts)

    if any(part in DEFAULT_EXCLUDED_DIRS for part in parts):
        return {
            "source_type": "excluded",
            "included": False,
            "reason": "excluded_directory",
        }

    if any(part in TEST_DIRS for part in parts):
        return {
            "source_type": "test",
            "included": False,
            "reason": "test_directory",
        }

    if any(part in GENERATED_DIRS for part in parts):
        return {
            "source_type": "generated",
            "included": False,
            "reason": "generated_directory",
        }

    if any(part in BENCHMARK_DIRS for part in parts):
        return {
            "source_type": "benchmark",
            "included": False,
            "reason": "benchmark_directory",
        }

    if any(part in DOCUMENTATION_DIRS for part in parts):
        return {
            "source_type": "documentation",
            "included": False,
            "reason": "documentation_or_example_directory",
        }

    return {
        "source_type": "production_candidate",
        "included": True,
        "reason": "no_exclusion_rule_matched",
    }
