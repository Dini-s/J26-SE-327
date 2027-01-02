import re
from pathlib import Path

JAVA_PACKAGE_PATTERN = re.compile(
    r"^\s*package\s+([\w$]+(?:\s*\.\s*[\w$]+)*)\s*;",
    re.MULTILINE,
)

SOURCE_ROOT_NAMES = {"src", "app", "lib", "source", "sources"}

IGNORED_PARTS = {
    "node_modules", "vendor", "build", "dist", "target",
    "coverage", "__pycache__", ".git", ".venv", "venv",
}


def normalise_path(path):
    return Path(path).as_posix().strip("/")


def get_module_identity(repo_root, file_path, language, content=""):
    """
    Return a consistent language-qualified module identity.

    Java: declared package.
    Python: top-level Python package where available.
    JavaScript/TypeScript: first directory below a recognised source root.
    """

    repo_root = Path(repo_root).resolve()
    file_path = Path(file_path).resolve()

    try:
        relative = file_path.relative_to(repo_root)
    except ValueError:
        raise ValueError(f"File is outside repository: {file_path}")

    parts = relative.parts
    lower_parts = [part.lower() for part in parts]

    if any(part in IGNORED_PARTS or part.startswith(".") for part in lower_parts):
        return None

    if language == "java":
        match = JAVA_PACKAGE_PATTERN.search(content)
        if match:
            module_path = re.sub(r"\s+", "", match.group(1))
        else:
            module_path = normalise_path(relative.parent)

    elif language == "python":
        parent = file_path.parent
        package_dirs = []

        while parent != repo_root and (parent / "__init__.py").is_file():
            package_dirs.insert(0, parent.name)
            parent = parent.parent

        if package_dirs:
            module_path = ".".join(package_dirs)
        else:
            module_path = normalise_path(relative.parent)

    elif language in {"javascript", "typescript"}:
        source_root_index = None

        for index, part in enumerate(lower_parts[:-1]):
            if part in SOURCE_ROOT_NAMES:
                source_root_index = index
                break

        if source_root_index is not None:
            remaining = parts[source_root_index + 1:-1]
            module_path = normalise_path(
                Path(*remaining) if remaining else Path(parts[source_root_index])
            )
        else:
            module_path = normalise_path(relative.parent)

    else:
        return None

    if not module_path or module_path == ".":
        module_path = "(root)"

    module_path = module_path.replace("\\", "/")

    return {
        "language": language,
        "module_path": module_path,
        "module_id": f"{language}::{module_path}",
    }
