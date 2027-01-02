import json
from pathlib import Path
import os
import re


EXCLUDED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
}


FRONTEND_PACKAGES = {
    "react",
    "react-dom",
    "vue",
    "angular",
    "next",
}


BACKEND_PACKAGES = {
    "express",
    "fastify",
    "koa",
    "nestjs",
    "django",
    "flask",
    "fastapi",
}


ENTRY_POINT_NAMES = {
    "server.js",
    "app.js",
    "express.js",
    "main.js",
    "index.js",
    "manage.py",
    "main.py",
}

DEPLOYMENT_FILE_RULES = {
    "container": {
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
    },
    "orchestration": {
        "chart.yaml",
    },
    "platform": {
        "procfile",
        "vercel.json",
        "netlify.toml",
        "render.yaml",
        "render.yml",
        "fly.toml",
        "railway.json",
        "railway.toml",
        "serverless.yml",
        "serverless.yaml",
    },
}


def load_package_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def classify_application(dependencies: set[str]) -> str:
    has_frontend = bool(dependencies & FRONTEND_PACKAGES)
    has_backend = bool(dependencies & BACKEND_PACKAGES)

    if has_frontend and has_backend:
        return "combined_application"

    if has_frontend:
        return "frontend_application"

    if has_backend:
        return "backend_application"

    return "unknown"


def extract_build_commands(scripts: dict) -> dict:
    build_keywords = {"build", "compile", "bundle"}

    return {
        name: command
        for name, command in scripts.items()
        if name.lower() in build_keywords
    }


def extract_runtime_commands(scripts: dict) -> dict:
    runtime_keywords = {
        "start",
        "start:dev",
        "start:prod",
        "dev",
        "development",
        "serve",
    }

    return {
        name: command
        for name, command in scripts.items()
        if name.lower() in runtime_keywords
    }


def discover_webpack_configuration(
    application_root: Path, repository_root: Path
) -> list[dict]:

    configurations = []

    config_files = [
        "webpack.config.js",
        "webpack.config.client.js",
        "webpack.config.client.production.js",
        "webpack.config.server.js",
    ]

    for file_name in config_files:
        config_path = application_root / file_name

        if not config_path.is_file():
            continue

        try:
            content = config_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        entry_paths = []

        entry_block = re.search(r"entry\s*:\s*\[(.*?)\]", content, re.DOTALL)

        if entry_block:
            entry_content = entry_block.group(1)

            entry_paths = list(
                dict.fromkeys(re.findall(r"""['"]([^'"]+)['"]""", entry_content))
            )

        output_path_match = re.search(
            r"""output\s*:\s*\{.*?path\s*:\s*path\.join\(\s*CURRENT_WORKING_DIR\s*,\s*['"]([^'"]+)['"]""",
            content,
            re.DOTALL,
        )

        filename_match = re.search(r"""filename\s*:\s*['"]([^'"]+)['"]""", content)

        target_match = re.search(r"""target\s*:\s*['"]([^'"]+)['"]""", content)

        configurations.append(
            {
                "file": config_path.relative_to(repository_root).as_posix(),
                "entry_paths": entry_paths,
                "output_directory": output_path_match.group(1)
                if output_path_match
                else None,
                "output_filename": filename_match.group(1) if filename_match else None,
                "target": target_match.group(1) if target_match else "unknown",
            }
        )

    return configurations


def discover_deployment_evidence(root: Path) -> list[dict]:
    evidence = []

    for current_dir, dir_names, file_names in os.walk(root):
        dir_names[:] = [name for name in dir_names if name.lower() not in EXCLUDED_DIRS]

        current_path = Path(current_dir)

        for file_name in file_names:
            lower_name = file_name.lower()

            # Dockerfile and Dockerfile variants
            if lower_name == "dockerfile" or lower_name.startswith("dockerfile."):
                evidence.append(
                    {
                        "type": "container",
                        "file": (current_path / file_name).relative_to(root).as_posix(),
                    }
                )
                continue

            for category, known_files in DEPLOYMENT_FILE_RULES.items():
                if lower_name in known_files:
                    evidence.append(
                        {
                            "type": category,
                            "file": (current_path / file_name)
                            .relative_to(root)
                            .as_posix(),
                        }
                    )

    return evidence


def discover_deployment_candidates(repository_path: str) -> dict:
    root = Path(repository_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError(f"Invalid repository: {repository_path}")

    deployment_evidence = discover_deployment_evidence(root)

    candidates = []

    for current_dir, dir_names, file_names in os.walk(root):
        dir_names[:] = [name for name in dir_names if name.lower() not in EXCLUDED_DIRS]

        current_path = Path(current_dir)

        if "package.json" not in file_names:
            continue

        manifest = current_path / "package.json"
        package_data = load_package_json(manifest)

        dependencies = set(package_data.get("dependencies", {}).keys()) | set(
            package_data.get("devDependencies", {}).keys()
        )

        scripts = package_data.get("scripts", {})

        relative_root = current_path.relative_to(root).as_posix()

        if relative_root == ".":
            relative_root = "."

        entry_points = []

        for search_dir, child_dirs, child_files in os.walk(current_path):
            child_dirs[:] = [
                name for name in child_dirs if name.lower() not in EXCLUDED_DIRS
            ]

            search_path = Path(search_dir)

            for file_name in child_files:
                lower_name = file_name.lower()

                is_named_entry = lower_name in {
                    "server.js",
                    "app.js",
                    "express.js",
                    "main.js",
                    "manage.py",
                    "main.py",
                }

                is_index_entry = lower_name == "index.js" and search_path in {
                    current_path,
                    current_path / "src",
                }

                if is_named_entry or is_index_entry:
                    entry_points.append(
                        (search_path / file_name).relative_to(root).as_posix()
                    )

        candidates.append(
            {
                "name": package_data.get("name") or current_path.name,
                "application_root": relative_root,
                "type": classify_application(dependencies),
                "manifest": manifest.relative_to(root).as_posix(),
                "dependencies": sorted(dependencies),
                "scripts": scripts,
                "build_commands": extract_build_commands(scripts),
                "runtime_commands": extract_runtime_commands(scripts),
                "build_configurations": discover_webpack_configuration(
                    current_path, root
                ),
                "entry_points": sorted(entry_points),
            }
        )

    return {
        "repository": root.name,
        "deployment_candidates": candidates,
        "deployment_evidence": deployment_evidence,
        "deployment_configuration_detected": bool(deployment_evidence),
        "deployment_style": "unknown",
        "confidence": None,
        "evidence": [
            "Package manifests",
            "Application entry points",
            "Deployment configuration files",
        ],
    }
