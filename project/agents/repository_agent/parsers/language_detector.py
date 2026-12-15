from pathlib import Path


LANGUAGE_EXTENSIONS = {
    ".java": "java",
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".pyx": "cython",
    ".pxd": "cython_interface",
    ".pxi": "cython",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
}


def detect_language(file_path: str) -> str | None:
    """
    Identify a source file's language using its extension.

    Returns None when the extension is not supported.
    """
    extension = Path(file_path).suffix.lower()
    return LANGUAGE_EXTENSIONS.get(extension)


def detect_repository_languages(file_paths: list[str]) -> set[str]:
    """
    Identify all supported languages present in a repository.
    """
    languages = {detect_language(file_path) for file_path in file_paths}

    languages.discard(None)
    return languages
