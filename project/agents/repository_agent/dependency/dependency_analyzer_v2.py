import argparse
import ast
import csv
import re
from collections import defaultdict
from pathlib import Path

from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
    to_windows_long_path,
)
from agents.repository_agent.parsers.module_identity import get_module_identity


SUPPORTED_LANGUAGES = {"java", "python", "javascript", "typescript"}

JAVA_PACKAGE = re.compile(
    r"^\s*package\s+([\w$]+(?:\.[\w$]+)*)\s*;",
    re.MULTILINE,
)

JAVA_IMPORT = re.compile(
    r"^\s*import\s+(?:static\s+)?([\w.$]+)(?:\.\*)?\s*;",
    re.MULTILINE,
)

JS_IMPORT_PATTERNS = [
    re.compile(r"""(?:import|export)\s+(?:[^;]*?\s+from\s+)?["']([^"']+)["']"""),
    re.compile(r"""require\s*\(\s*["']([^"']+)["']\s*\)"""),
    re.compile(r"""import\s*\(\s*["']([^"']+)["']\s*\)"""),
]

JS_EXTENSIONS = [
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".json",
]


def strip_java_comments(source):
    """Remove Java comments while preserving strings and line positions."""
    result = []
    i = 0
    length = len(source)

    while i < length:
        # Java text block
        if source.startswith('"""', i):
            result.append('"""')
            i += 3

            while i < length:
                if source.startswith('"""', i):
                    result.append('"""')
                    i += 3
                    break

                if source[i] == "\\" and i + 1 < length:
                    result.append(source[i : i + 2])
                    i += 2
                else:
                    result.append(source[i])
                    i += 1

        # Normal string literal
        elif source[i] == '"':
            result.append(source[i])
            i += 1

            while i < length:
                result.append(source[i])

                if source[i] == "\\" and i + 1 < length:
                    i += 1
                    result.append(source[i])

                elif source[i] == '"':
                    i += 1
                    break

                i += 1

        # Character literal
        elif source[i] == "'":
            result.append(source[i])
            i += 1

            while i < length:
                result.append(source[i])

                if source[i] == "\\" and i + 1 < length:
                    i += 1
                    result.append(source[i])

                elif source[i] == "'":
                    i += 1
                    break

                i += 1

        # Single-line comment
        elif source.startswith("//", i):
            while i < length and source[i] != "\n":
                result.append(" ")
                i += 1

        # Multiline comment / Javadoc
        elif source.startswith("/*", i):
            result.extend([" ", " "])
            i += 2

            while i < length and not source.startswith("*/", i):
                result.append("\n" if source[i] == "\n" else " ")
                i += 1

            if i < length:
                result.extend([" ", " "])
                i += 2

        else:
            result.append(source[i])
            i += 1

    return "".join(result)


def is_java_import_used(imported_name, java_content, match):
    """Check whether an explicit Java import is referenced outside its declaration."""

    # Preserve wildcard imports because individual imported types
    # cannot be determined from the wildcard declaration alone.
    if re.search(r"\.\*\s*;", match.group(0)):
        return True

    simple_name = imported_name.rsplit(".", 1)[-1]

    # Remove this import declaration before checking usage.
    content_without_import = (
        java_content[: match.start()]
        + " " * (match.end() - match.start())
        + java_content[match.end() :]
    )

    return (
        re.search(
            rf"\b{re.escape(simple_name)}\b",
            content_without_import,
        )
        is not None
    )


def read_source(path):
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            with open(
                to_windows_long_path(path),
                "r",
                encoding=encoding,
            ) as file:
                return file.read()

        except UnicodeDecodeError:
            continue

        except OSError as exc:
            print(f"[READ WARNING] {path}: {exc}")
            return None

    return None


def get_python_module_name(repo_path, file_path):
    relative = file_path.relative_to(repo_path)
    parts = list(relative.with_suffix("").parts)

    if parts and parts[-1] == "__init__":
        parts.pop()

    return ".".join(parts)


def infer_common_namespace(package_names):
    """Infer the common namespace from discovered Java packages."""

    if not package_names:
        return ""

    package_parts = [package.split(".") for package in package_names]

    common_parts = []

    for parts in zip(*package_parts):
        if all(part == parts[0] for part in parts):
            common_parts.append(parts[0])
        else:
            break

    return ".".join(common_parts)


# Repository-specific namespace overrides.


JAVA_NAMESPACE_OVERRIDES = {
    "R05_lucene": ("org.apache.lucene",),
    "R08_apache_maven": ("org.apache.maven",),
    "R11_key_cloak": ("org.keycloak",),
}


def get_java_internal_namespaces(repo_name, package_names):
    """Return one or more project-specific Java namespace prefixes."""

    overrides = JAVA_NAMESPACE_OVERRIDES.get(repo_name)

    if overrides:
        return tuple(
            namespace.strip().rstrip(".")
            for namespace in overrides
            if namespace and namespace.strip()
        )

    inferred = infer_common_namespace(package_names)

    return (inferred,) if inferred else ()


def is_within_java_namespace(imported_name, namespaces):
    """Check whether an import belongs to one of the configured namespaces."""

    return any(
        imported_name == namespace or imported_name.startswith(namespace + ".")
        for namespace in namespaces
    )


def resolve_java_import(imported_name, package_lookup):
    """Resolve a Java import using the longest matching package prefix."""

    matching_packages = sorted(
        package_lookup.keys(),
        key=len,
        reverse=True,
    )

    for package_name in matching_packages:
        if imported_name == package_name or imported_name.startswith(
            package_name + "."
        ):
            return package_lookup[package_name]

    return None


def resolve_python_import(repo_path, file_path, node, module_lookup):
    """Resolve absolute and relative Python imports to repository modules."""

    results = set()

    def resolve_name(name):
        if not name:
            return None

        parts = name.split(".")

        for end in range(len(parts), 0, -1):
            candidate = ".".join(parts[:end])
            target = module_lookup.get(candidate)

            if target:
                return target

        return None

    if isinstance(node, ast.Import):
        for alias in node.names:
            target = resolve_name(alias.name)

            if target:
                results.add(target)

    elif isinstance(node, ast.ImportFrom):
        if node.level:
            package_parts = list(file_path.relative_to(repo_path).parent.parts)

            remove_count = node.level - 1

            if remove_count:
                if remove_count >= len(package_parts):
                    return results

                package_parts = package_parts[:-remove_count]

            base_parts = package_parts

            if node.module:
                base_parts.extend(node.module.split("."))

            base_name = ".".join(base_parts)

        else:
            base_name = node.module or ""

        target = resolve_name(base_name)

        if target:
            results.add(target)

        for alias in node.names:
            if alias.name == "*":
                continue

            candidate = f"{base_name}.{alias.name}" if base_name else alias.name

            target = resolve_name(candidate)

            if target:
                results.add(target)

    return results


def is_python_internal_import(node, python_module_lookup):
    """Determine whether an unresolved Python import appears repository-local."""

    roots = {name.split(".")[0] for name in python_module_lookup if name}

    if isinstance(node, ast.Import):
        return any(alias.name.split(".")[0] in roots for alias in node.names)

    if isinstance(node, ast.ImportFrom):
        if node.level > 0:
            return True

        if node.module:
            root = node.module.split(".")[0]
            return root in roots

    return False


def resolve_javascript_import(
    repo_path,
    source_file,
    import_name,
    file_to_module,
):
    """Resolve relative JavaScript/TypeScript imports to discovered modules."""

    for candidate in get_javascript_import_candidates(source_file, import_name):
        if candidate in file_to_module:
            return file_to_module[candidate]

    return None


def get_javascript_import_candidates(source_file, import_name):
    """Return filesystem candidates for a relative JS/TS import.

    TypeScript projects using Node-style ESM commonly write `.js` import
    specifiers while the checked-in source file is `.ts` (or `.tsx`).
    Include those source-file equivalents without changing the original
    import specifier.
    """
    if not import_name.startswith("."):
        return []

    base = (source_file.parent / import_name).resolve()
    candidates = [base]

    # Resolve explicit JavaScript ESM specifiers to TypeScript source files.
    # Example: `./client.js` -> `./client.ts`.
    if source_file.suffix.lower() in {".ts", ".tsx", ".mts", ".cts"}:
        suffix_map = {
            ".js": (".ts", ".tsx", ".d.ts"),
            ".jsx": (".tsx", ".ts"),
            ".mjs": (".mts", ".ts"),
            ".cjs": (".cts", ".ts"),
        }
        for replacement_suffix in suffix_map.get(base.suffix.lower(), ()):
            candidates.append(base.with_suffix(replacement_suffix))

    for extension in JS_EXTENSIONS:
        candidates.append(Path(str(base) + extension))

    for extension in JS_EXTENSIONS:
        candidates.append(base / ("index" + extension))

    # Preserve order while removing duplicate paths.
    unique_candidates = []
    seen = set()

    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate not in seen:
            seen.add(candidate)
            unique_candidates.append(candidate)

    return unique_candidates


def is_gitignored_file(repo_path, target_path):
    """Check applicable .gitignore files for a missing target path.

    This is a deliberately limited Git-ignore matcher, not a complete
    implementation of Git's pattern semantics. It supports ordinary names,
    relative path patterns, `*`/`?` globs, and directory-only patterns.
    Nested .gitignore files are evaluated relative to their own directory.
    """
    import fnmatch

    repo_path = repo_path.resolve()
    target_path = target_path.resolve()

    try:
        target_relative_to_repo = target_path.relative_to(repo_path)
    except ValueError:
        return False

    # Check each .gitignore from the repository root down to the target's
    # parent. A nested .gitignore only governs paths beneath its directory.
    directories = [repo_path]
    current = repo_path
    for part in target_relative_to_repo.parts[:-1]:
        current = current / part
        directories.append(current)

    for ignore_directory in directories:
        gitignore_path = ignore_directory / ".gitignore"
        if not gitignore_path.is_file():
            continue

        try:
            patterns = gitignore_path.read_text(
                encoding="utf-8",
                errors="replace",
            ).splitlines()
        except OSError:
            continue

        try:
            relative_to_ignore = target_path.relative_to(ignore_directory)
        except ValueError:
            continue

        relative_parts = relative_to_ignore.parts
        relative_posix = relative_to_ignore.as_posix()

        for raw_pattern in patterns:
            pattern = raw_pattern.strip()
            if not pattern or pattern.startswith("#"):
                continue
            if pattern.startswith("!"):
                # Negation requires tracking prior matching rules; leave it
                # unsupported rather than incorrectly claiming an exclusion.
                continue

            directory_only = pattern.endswith("/")
            pattern = pattern.lstrip("/").rstrip("/")
            if not pattern:
                continue

            if "/" in pattern:
                if fnmatch.fnmatchcase(relative_posix, pattern):
                    return True
                if directory_only:
                    # A directory pattern may match any ancestor directory.
                    for index in range(1, len(relative_parts)):
                        ancestor = "/".join(relative_parts[:index])
                        if fnmatch.fnmatchcase(ancestor, pattern):
                            return True
            else:
                # A pattern without a slash matches names at any depth below
                # this .gitignore. Directory-only patterns match directories,
                # not the final file name.
                parts_to_check = (
                    relative_parts[:-1] if directory_only else relative_parts
                )
                if any(fnmatch.fnmatchcase(part, pattern) for part in parts_to_check):
                    return True

    return False


def classify_java_unresolved_import(
    imported_name,
    test_java_package_names,
):
    """Classify Java imports whose target is outside production discovery."""
    for package_name in test_java_package_names:
        if imported_name == package_name or imported_name.startswith(
            package_name + "."
        ):
            return "test_scope_excluded"

    return "genuine_unresolved_internal_candidate"


def classify_javascript_unresolved_import(
    repo_path,
    source_file,
    import_name,
    file_to_module,
):
    """
    Classify unresolved relative JS/TS imports using filesystem evidence.
    """
    candidates = get_javascript_import_candidates(source_file, import_name)

    # A real file exists, but it was not included in the source-module graph.
    existing_candidates = [path for path in candidates if path.is_file()]

    for candidate in existing_candidates:
        if candidate.suffix.lower() == ".json":
            return "resource_file_not_in_source_graph"

    for candidate in existing_candidates:
        if candidate not in file_to_module:
            return "source_file_not_in_module_graph"

    # Detect generated/ignored config files when a matching template exists.
    for candidate in candidates:
        if candidate.exists():
            continue

        if not is_gitignored_file(repo_path, candidate):
            continue

        template_candidate = candidate.with_name(
            candidate.stem + ".template" + candidate.suffix
        )

        if template_candidate.is_file():
            return "generated_config_ignored"

    # A missing target beneath a directory explicitly excluded by an
    # applicable .gitignore is treated as generated/source-excluded only when
    # the ignored directory is named `generated` or `.kiota`.
    for candidate in candidates:
        for parent in candidate.parents:
            if parent == repo_path:
                break
            if parent.name.lower() in {"generated", ".kiota"} and is_gitignored_file(
                repo_path, parent / "__generated_placeholder__"
            ):
                return "generated_source_excluded"

    return "genuine_unresolved_relative_import_candidate"


def build_dependency_dataset(repo_path):

    repo_path = Path(repo_path).resolve()

    if not repo_path.is_dir():
        raise FileNotFoundError(f"Repository not found: {repo_path}")

    records = discover_source_files(
        str(repo_path),
        include_tests=False,
    )

    source_files = []
    file_to_module = {}

    java_package_to_module = {}
    python_module_lookup = {}

    unreadable_files = 0

    # --------------------------------------------------
    # FIRST PASS: Discover production modules
    # --------------------------------------------------

    for record in records:
        language = record.get("language")

        if language not in SUPPORTED_LANGUAGES:
            continue

        if record.get("source_type") != "production_candidate":
            continue

        file_path = (repo_path / record["file_path"]).resolve()

        content = read_source(file_path)

        if content is None:
            unreadable_files += 1
            continue

        identity = get_module_identity(
            repo_path,
            file_path,
            language,
            content,
        )

        if identity is None:
            continue

        source_files.append(
            {
                "path": file_path,
                "language": language,
                "module_id": identity["module_id"],
                "content": content,
            }
        )

        file_to_module[file_path] = identity["module_id"]

        if language == "java":
            match = JAVA_PACKAGE.search(content)

            if match:
                java_package_to_module[match.group(1)] = identity["module_id"]

        elif language == "python":
            module_name = get_python_module_name(
                repo_path,
                file_path,
            )

            python_module_lookup[module_name] = identity["module_id"]

    # --------------------------------------------------
    # DISCOVER TEST-SCOPE JAVA PACKAGES FOR DIAGNOSTICS
    # --------------------------------------------------

    test_java_package_names = set()

    # Production graph remains production-only. This lightweight scan is
    # used only to recognize imports whose target package exists in test code.
    for java_file in repo_path.rglob("*.java"):
        relative_parts = {
            part.lower() for part in java_file.relative_to(repo_path).parts
        }

        if not ({"test", "tests"} & relative_parts):
            continue

        content = read_source(java_file)

        if content is None:
            continue

        match = JAVA_PACKAGE.search(content)

        if match:
            test_java_package_names.add(match.group(1))

    # --------------------------------------------------
    # INFER INTERNAL JAVA NAMESPACE
    # --------------------------------------------------

    java_internal_namespaces = get_java_internal_namespaces(
        repo_path.name,
        list(java_package_to_module.keys()),
    )

    # --------------------------------------------------
    # AUDIT COUNTERS
    # --------------------------------------------------

    dependencies = defaultdict(int)

    import_references = 0
    unresolved_imports = 0

    java_import_statements = 0
    java_internal_resolved_imports = 0
    java_external_imports = 0
    java_unresolved_internal_imports = 0

    python_internal_resolved_imports = 0
    python_external_imports = 0
    python_unresolved_internal_imports = 0
    python_parse_errors = 0

    javascript_internal_resolved_imports = 0
    javascript_external_imports = 0
    javascript_unresolved_internal_imports = 0

    unresolved_import_records = []

    # --------------------------------------------------
    # SECOND PASS: Dependency extraction
    # --------------------------------------------------

    for record in source_files:
        file_path = record["path"]
        language = record["language"]
        source_module = record["module_id"]
        content = record["content"]

        # Keep each resolved module reference.
        targets = []

        # ==============================================
        # JAVA
        # ==============================================

        if language == "java":
            java_content = strip_java_comments(content)

            for match in JAVA_IMPORT.finditer(java_content):
                imported_name = match.group(1)

                java_import_statements += 1

                if not is_java_import_used(imported_name, java_content, match):
                    continue

                target_module = resolve_java_import(
                    imported_name,
                    java_package_to_module,
                )

                if target_module:
                    targets.append(target_module)

                    java_internal_resolved_imports += 1

                elif is_within_java_namespace(
                    imported_name,
                    java_internal_namespaces,
                ):
                    java_unresolved_internal_imports += 1
                    unresolved_imports += 1

                    unresolved_import_records.append(
                        {
                            "repository": repo_path.name,
                            "language": "java",
                            "source_module_id": source_module,
                            "source_file": str(file_path.relative_to(repo_path)),
                            "import_name": imported_name,
                            "reason": "internal_namespace_no_matching_package",
                            "classification": classify_java_unresolved_import(
                                imported_name,
                                test_java_package_names,
                            ),
                        }
                    )

                else:
                    java_external_imports += 1

        # ==============================================
        # PYTHON
        # ==============================================

        elif language == "python":
            try:
                tree = ast.parse(content)

            except SyntaxError:
                python_parse_errors += 1
                continue

            for node in ast.walk(tree):
                if not isinstance(
                    node,
                    (ast.Import, ast.ImportFrom),
                ):
                    continue

                resolved = resolve_python_import(
                    repo_path,
                    file_path,
                    node,
                    python_module_lookup,
                )

                if resolved:
                    for target_module in resolved:
                        targets.append(target_module)

                    python_internal_resolved_imports += len(resolved)

                elif is_python_internal_import(
                    node,
                    python_module_lookup,
                ):
                    python_unresolved_internal_imports += 1
                    unresolved_imports += 1

                else:
                    python_external_imports += 1

        # ==============================================
        # JAVASCRIPT / TYPESCRIPT
        # ==============================================

        elif language in {"javascript", "typescript"}:
            for pattern in JS_IMPORT_PATTERNS:
                for match in pattern.finditer(content):
                    import_name = match.group(1)

                    target_module = resolve_javascript_import(
                        repo_path,
                        file_path,
                        import_name,
                        file_to_module,
                    )

                    if target_module:
                        targets.append(target_module)

                        javascript_internal_resolved_imports += 1

                    elif import_name.startswith("."):
                        javascript_unresolved_internal_imports += 1
                        unresolved_imports += 1

                        unresolved_import_records.append(
                            {
                                "repository": repo_path.name,
                                "language": language,
                                "source_module_id": source_module,
                                "source_file": str(file_path.relative_to(repo_path)),
                                "import_name": import_name,
                                "reason": "relative_import_target_not_found",
                                "classification": classify_javascript_unresolved_import(
                                    repo_path,
                                    file_path,
                                    import_name,
                                    file_to_module,
                                ),
                            }
                        )

                    else:
                        javascript_external_imports += 1

        # ==============================================
        # BUILD DEPENDENCY EDGES
        # ==============================================

        for target_module in targets:
            import_references += 1

            # Ignore self-dependencies in the graph.
            if target_module == source_module:
                continue

            dependencies[(source_module, target_module)] += 1

    # --------------------------------------------------
    # GENERATE DEPENDENCY EDGE DATASET
    # --------------------------------------------------

    edges = [
        {
            "repository": repo_path.name,
            "source_module_id": source,
            "target_module_id": target,
            "import_count": count,
        }
        for (source, target), count in sorted(dependencies.items())
    ]

    # --------------------------------------------------
    # UNRESOLVED IMPORT CLASSIFICATION COUNTS
    # --------------------------------------------------

    classification_counts = defaultdict(int)

    for unresolved_record in unresolved_import_records:
        classification_counts[unresolved_record["classification"]] += 1

    # --------------------------------------------------
    # AUDIT REPORT
    # --------------------------------------------------

    audit = {
        "repository": repo_path.name,
        "production_source_files": len(source_files),
        "modules_identified": len(set(file_to_module.values())),
        "dependency_edges": len(edges),
        "import_references": import_references,
        # This retains the original count of imports not resolved into
        # the production module graph, including test/resource/generated cases.
        "unresolved_imports": unresolved_imports,
        "test_scope_excluded_imports": classification_counts["test_scope_excluded"],
        "resource_file_not_in_source_graph_imports": classification_counts[
            "resource_file_not_in_source_graph"
        ],
        "generated_config_ignored_imports": classification_counts[
            "generated_config_ignored"
        ],
        "generated_source_excluded_imports": classification_counts[
            "generated_source_excluded"
        ],
        "source_file_not_in_module_graph_imports": classification_counts[
            "source_file_not_in_module_graph"
        ],
        "genuine_unresolved_candidate_imports": (
            classification_counts["genuine_unresolved_internal_candidate"]
            + classification_counts["genuine_unresolved_relative_import_candidate"]
        ),
        "unreadable_files": unreadable_files,
        # Java audit
        "java_internal_namespace": ";".join(java_internal_namespaces),
        "java_import_statements": java_import_statements,
        "java_internal_resolved_imports": java_internal_resolved_imports,
        "java_external_imports": java_external_imports,
        "java_unresolved_internal_imports": java_unresolved_internal_imports,
        # Python audit
        "python_internal_resolved_imports": python_internal_resolved_imports,
        "python_external_imports": python_external_imports,
        "python_unresolved_internal_imports": python_unresolved_internal_imports,
        "python_parse_errors": python_parse_errors,
        # JavaScript / TypeScript audit
        "javascript_internal_resolved_imports": javascript_internal_resolved_imports,
        "javascript_external_imports": javascript_external_imports,
        "javascript_unresolved_internal_imports": javascript_unresolved_internal_imports,
    }

    return edges, audit, unresolved_import_records


def main():

    parser = argparse.ArgumentParser(
        description="Multi-language dependency analyzer V2"
    )

    parser.add_argument("repo_path")

    parser.add_argument(
        "--output-dir",
        default="data/dependencies_v2",
    )

    args = parser.parse_args()

    repo_path = Path(args.repo_path).resolve()

    edges, audit, unresolved_import_records = build_dependency_dataset(repo_path)

    output_dir = Path(args.output_dir)

    if not output_dir.is_absolute():
        output_dir = Path.cwd() / output_dir

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    # --------------------------------------------------
    # WRITE DEPENDENCY CSV
    # --------------------------------------------------

    output_file = output_dir / f"{repo_path.name}_dependencies_v2.csv"

    fields = [
        "repository",
        "source_module_id",
        "target_module_id",
        "import_count",
    ]

    with output_file.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fields,
        )

        writer.writeheader()
        writer.writerows(edges)

    # WRITE AUDIT CSV

    audit_file = output_dir / f"{repo_path.name}_dependency_audit_v2.csv"

    with audit_file.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=list(audit.keys()),
        )

        writer.writeheader()
        writer.writerow(audit)

    # --------------------------------------------------
    # WRITE UNRESOLVED IMPORT DIAGNOSTICS
    # --------------------------------------------------

    unresolved_file = output_dir / f"{repo_path.name}_unresolved_imports_v2.csv"

    unresolved_fields = [
        "repository",
        "language",
        "source_module_id",
        "source_file",
        "import_name",
        "reason",
        "classification",
    ]

    with unresolved_file.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=unresolved_fields,
        )

        writer.writeheader()
        writer.writerows(unresolved_import_records)

    print(f"Unresolved imports: {unresolved_file}")

    # PRINT RESULTS

    print("\n=== Dependency Analysis V2 ===")

    for key, value in audit.items():
        print(f"{key}: {value}")

    print(f"\nDependency output: {output_file}")
    print(f"Audit output: {audit_file}")


if __name__ == "__main__":
    main()
