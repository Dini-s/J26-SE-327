from pathlib import Path

from tree_sitter import Parser
from tree_sitter_language_pack import get_language

from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
)

from agents.repository_agent.parsers.java_structure_extractor import (
    extract_java_structure,
)

from agents.repository_agent.parsers.python_structure_extractor import (
    extract_python_structure,
)

from agents.repository_agent.parsers.javascript_structure_extractor import (
    extract_javascript_structure,
)

from agents.repository_agent.parsers.typescript_structure_extractor import (
    extract_typescript_structure,
)

SUPPORTED_LANGUAGES = {
    "java": "java",
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
}


def create_parser(language: str) -> Parser:
    """Create a Tree-sitter parser for a supported language."""
    grammar_name = SUPPORTED_LANGUAGES.get(language)

    if grammar_name is None:
        raise ValueError(f"Unsupported language: {language}")

    return Parser(get_language(grammar_name))


def _node_text(source: bytes, node) -> str:
    """Extract source text represented by a syntax node."""
    return source[node.start_byte : node.end_byte].decode(
        "utf-8",
        errors="replace",
    )


def _walk_nodes(node):
    """Yield a syntax node and all its descendants."""
    yield node

    for child in node.children:
        yield from _walk_nodes(child)


def parse_source_file(file_path: str, language: str) -> dict:
    """Parse a source file using its language-specific extractor."""
    path = Path(file_path)

    if language == "java":
        return extract_java_structure(str(path))

    if language == "python":
        return extract_python_structure(str(path))

    if language == "javascript":
        return extract_javascript_structure(str(path))

    if language == "typescript":
        return extract_typescript_structure(str(path))

    return {
        "file_path": str(path),
        "language": language,
        "status": "extraction_not_implemented",
        "declarations": [],
        "imports": [],
        "syntax_errors": None,
    }


def parse_repository_structure(repository_path: str) -> dict:
    """
    Discover and parse supported source files in a repository.
    """
    repository_root = Path(repository_path).resolve()

    discovered_files = discover_source_files(
        str(repository_root),
        include_tests=False,
    )

    results = []

    for file_info in discovered_files:
        language = file_info["language"]

        if language not in SUPPORTED_LANGUAGES:
            continue

        absolute_path = repository_root / file_info["file_path"]

        try:
            result = parse_source_file(
                str(absolute_path),
                language,
            )
            result["repository_relative_path"] = file_info["file_path"]
            results.append(result)

        except (OSError, ValueError, RuntimeError) as error:
            results.append(
                {
                    "file_path": str(absolute_path),
                    "repository_relative_path": file_info["file_path"],
                    "language": language,
                    "status": "failed",
                    "error": str(error),
                    "declarations": [],
                    "imports": [],
                    "syntax_errors": None,
                }
            )

    return {
        "repository_path": str(repository_root),
        "total_files_discovered": len(discovered_files),
        "total_files_parsed": sum(result["status"] == "parsed" for result in results),
        "results": results,
    }
