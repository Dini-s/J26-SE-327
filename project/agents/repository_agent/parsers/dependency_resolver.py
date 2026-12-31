import re
from collections import defaultdict


def _simple_type_name(type_name: str) -> str:
    """Extract a simple class name from a qualified type name."""
    if not type_name:
        return ""

    return type_name.strip().split(".")[-1]


JAVA_LANG_TYPES = {
    "Class",
    "ClassLoader",
    "String",
    "Object",
    "Integer",
    "Long",
    "Double",
    "Float",
    "Boolean",
    "Character",
    "Byte",
    "Short",
    "Void",
    "Enum",
    "Throwable",
    "Exception",
    "RuntimeException",
    "Thread",
    "System",
    "Math",
    "StringBuilder",
    "StringBuffer",
}


def _is_implicit_java_lang_type(type_name: str, language: str) -> bool:
    """Identify common implicitly imported java.lang types."""
    return language == "java" and _simple_type_name(type_name) in JAVA_LANG_TYPES


def _extract_explicit_imports(imports: list) -> dict:
    """Extract explicitly imported type names and their qualified paths."""
    imported_types = {}

    for item in imports:
        raw_import = item.get("import", "")

        if not raw_import:
            continue

        statement = raw_import.strip()

        statement = re.sub(r"^import\s+", "", statement)
        statement = statement.removesuffix(";").strip()

        if statement.startswith("static "):
            statement = statement[len("static ") :].strip()

        # Ignore wildcard imports because they do not identify
        # the exact origin of an unresolved type.
        if statement.endswith(".*"):
            continue

        # Handle Java and common Python-style aliases.
        statement = statement.split(" as ")[0].strip()

        simple_name = _simple_type_name(statement)

        if simple_name:
            imported_types[simple_name] = statement

    return imported_types


def resolve_repository_dependencies(parsed_files: list) -> dict:
    """
    Resolve dependency candidates against repository declarations.

    Unresolved candidates with explicit imports are classified
    as external. Candidates without sufficient evidence remain
    unclassified.
    """

    declarations = []
    type_index = defaultdict(list)
    file_imports = {}

    # Collect declarations and import information.
    for file_result in parsed_files:
        if file_result.get("status") not in {
            "parsed",
            "parsed_with_errors",
        }:
            continue

        file_path = file_result.get("file_path")

        file_imports[file_path] = _extract_explicit_imports(
            file_result.get("imports", [])
        )

        for declaration in file_result.get("declarations", []):
            item = {
                **declaration,
                "file_path": file_path,
                "language": file_result.get("language"),
                "package": file_result.get("package"),
            }

            declarations.append(item)

            qualified_name = item.get("qualified_name")
            name = item.get("name")

            if qualified_name:
                type_index[qualified_name].append(item)

            if name:
                type_index[name].append(item)

    dependencies = []

    # Resolve candidates against all repository declarations.
    for declaration in declarations:
        source_name = declaration.get("qualified_name")
        source_file = declaration.get("file_path")

        imported_types = file_imports.get(source_file, {})

        for candidate in declaration.get("dependency_candidates", []):
            target_type = candidate.get("target_type")

            if not target_type:
                continue

            matches = type_index.get(target_type, [])

            if not matches:
                matches = type_index.get(_simple_type_name(target_type), [])

            # Deduplicate declarations.
            unique_matches = {match.get("qualified_name"): match for match in matches}

            unique_matches = list(unique_matches.values())

            evidence = candidate.get("evidence", [])

            if len(unique_matches) == 1:
                target = unique_matches[0]

                dependencies.append(
                    {
                        "source": source_name,
                        "target": target.get("qualified_name"),
                        "target_type": target_type,
                        "status": "confirmed",
                        "dependency_scope": "internal",
                        "evidence": evidence,
                        "source_file": source_file,
                        "target_file": target.get("file_path"),
                    }
                )

            elif len(unique_matches) > 1:
                dependencies.append(
                    {
                        "source": source_name,
                        "target": None,
                        "target_type": target_type,
                        "status": "ambiguous",
                        "dependency_scope": "internal",
                        "evidence": evidence,
                        "candidate_targets": [
                            match.get("qualified_name") for match in unique_matches
                        ],
                    }
                )

            else:
                simple_name = _simple_type_name(target_type)
                imported_from = imported_types.get(simple_name)

                if imported_from:
                    scope = "external"

                elif _is_implicit_java_lang_type(
                    target_type,
                    declaration.get("language"),
                ):
                    scope = "external"
                    imported_from = f"java.lang.{simple_name}"

                else:
                    scope = "unclassified"

                status = "unresolved"

                dependencies.append(
                    {
                        "source": source_name,
                        "target": None,
                        "target_type": target_type,
                        "status": status,
                        "dependency_scope": scope,
                        "imported_from": imported_from,
                        "evidence": evidence,
                        "source_file": source_file,
                    }
                )

    return {
        "total_declarations": len(declarations),
        "total_dependency_candidates": len(dependencies),
        "confirmed_dependencies": sum(d["status"] == "confirmed" for d in dependencies),
        "unresolved_dependencies": sum(
            d["status"] == "unresolved" for d in dependencies
        ),
        "ambiguous_dependencies": sum(d["status"] == "ambiguous" for d in dependencies),
        "internal_dependencies": sum(
            d["dependency_scope"] == "internal" for d in dependencies
        ),
        "external_dependencies": sum(
            d["dependency_scope"] == "external" for d in dependencies
        ),
        "unclassified_dependencies": sum(
            d["dependency_scope"] == "unclassified" for d in dependencies
        ),
        "dependencies": dependencies,
    }
