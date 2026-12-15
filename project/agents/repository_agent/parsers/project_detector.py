import json
from pathlib import Path
import tomllib

from agents.repository_agent.parsers.language_detector import (
    detect_repository_languages,
)


# Files that identify common project types and build systems.
MANIFEST_FILES = {
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "setup.cfg",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "tsconfig.json",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "Dockerfile",
}

EXCLUDED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "tests",
    "test",
    "docs",
    "doc",
    "js_tests",
    "asv_bench",
}


def discover_manifests(repository_path: Path) -> list[str]:
    """Find project manifest and configuration files."""

    manifests = []

    for current_dir, dir_names, file_names in __import__("os").walk(repository_path):
        dir_names[:] = [name for name in dir_names if name.lower() not in EXCLUDED_DIRS]

        for file_name in file_names:
            if file_name in MANIFEST_FILES:
                relative_path = (Path(current_dir) / file_name).relative_to(
                    repository_path
                )

                manifests.append(relative_path.as_posix())

    return sorted(manifests)


def detect_frameworks(
    repository_path: Path,
    manifests: list[str],
) -> tuple[set[str], set[str]]:

    frameworks = set()
    build_tools = set()

    for manifest in manifests:
        manifest_path = repository_path / manifest
        file_name = manifest_path.name.lower()

        if file_name == "package.json":
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))

                dependencies = {
                    **data.get("dependencies", {}),
                    **data.get("devDependencies", {}),
                }

                if "react" in dependencies:
                    frameworks.add("react")

                if "express" in dependencies:
                    frameworks.add("express")

                if "next" in dependencies:
                    frameworks.add("next.js")

                if "vue" in dependencies:
                    frameworks.add("vue")

                if "angular" in dependencies:
                    frameworks.add("angular")

                if "webpack" in dependencies:
                    build_tools.add("webpack")

                if "vite" in dependencies:
                    build_tools.add("vite")

                if "grunt" in dependencies:
                    build_tools.add("grunt")

            except (json.JSONDecodeError, OSError):
                continue

        elif file_name == "pyproject.toml":
            try:
                with manifest_path.open("rb") as file:
                    data = tomllib.load(file)

                project = data.get("project", {})
                project_name = project.get("name", "").lower()

                dependencies = [
                    dependency.lower() for dependency in project.get("dependencies", [])
                ]

                if project_name == "django":
                    frameworks.add("django")

                if any(dep.startswith("django") for dep in dependencies):
                    frameworks.add("django")

                if any(dep.startswith("fastapi") for dep in dependencies):
                    frameworks.add("fastapi")

                if any(dep.startswith("flask") for dep in dependencies):
                    frameworks.add("flask")

                backend = data.get("build-system", {}).get("build-backend", "")

                if backend.startswith("setuptools"):
                    build_tools.add("setuptools")

                elif backend.startswith("mesonpy"):
                    build_tools.add("meson")

            except (tomllib.TOMLDecodeError, OSError):
                continue

        elif file_name == "requirements.txt":
            try:
                content = manifest_path.read_text(
                    encoding="utf-8", errors="replace"
                ).lower()

                if any(
                    line.strip().startswith("django") for line in content.splitlines()
                ):
                    frameworks.add("django")

                if any(
                    line.strip().startswith("fastapi") for line in content.splitlines()
                ):
                    frameworks.add("fastapi")

                if any(
                    line.strip().startswith("flask") for line in content.splitlines()
                ):
                    frameworks.add("flask")

            except OSError:
                continue

        elif file_name == "pom.xml":
            build_tools.add("maven")

        elif file_name in {
            "build.gradle",
            "build.gradle.kts",
            "settings.gradle",
            "settings.gradle.kts",
        }:
            build_tools.add("gradle")

    return frameworks, build_tools


def detect_project_type(
    languages: set[str],
    frameworks: set[str],
    manifests: list[str],
) -> str:

    if "django" in frameworks:
        return "python_web_application"

    if "fastapi" in frameworks or "flask" in frameworks:
        return "python_web_application"

    if "react" in frameworks or "next.js" in frameworks:
        return "javascript_web_application"

    if "java" in languages:
        return "java_application"

    if languages.intersection({"javascript", "typescript"}):
        return "javascript_application"

    if "python" in languages:
        return "python_application"

    return "unknown"


def detect_project(repository_path: str) -> dict:
    """Analyze a repository and return its detected project information."""

    root = Path(repository_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError(f"Invalid repository directory: {repository_path}")

    manifests = discover_manifests(root)

    # Discover languages using the existing language detector.
    source_files = []

    for current_dir, dir_names, file_names in __import__("os").walk(root):
        dir_names[:] = [name for name in dir_names if name.lower() not in EXCLUDED_DIRS]

        for file_name in file_names:
            source_files.append(str(Path(current_dir) / file_name))

    languages = detect_repository_languages(source_files)

    frameworks, build_tools = detect_frameworks(root, manifests)

    project_type = detect_project_type(languages, frameworks, manifests)

    return {
        "repository": root.name,
        "languages": sorted(languages),
        "frameworks": sorted(frameworks),
        "build_tools": sorted(build_tools),
        "project_type": project_type,
        "manifests": manifests,
        "architecture_style": "unknown",
        "evidence": manifests,
    }
