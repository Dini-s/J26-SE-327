from collections import defaultdict


def _simple_type_name(type_name: str) -> str:
    """Extract a simple class name from a qualified type name."""
    if not type_name:
        return ""

    return type_name.strip().split(".")[-1]


def resolve_repository_dependencies(parsed_files: list) -> dict:
    """
    Resolve dependency candidates against declarations
    extracted from the complete repository.
    """

    declarations = []
    type_index = defaultdict(list)

    # Collect all declarations first.
    for file_result in parsed_files:
        if file_result.get("status") not in {
            "parsed",
            "parsed_with_errors",
        }:
            continue

        for declaration in file_result.get("declarations", []):
            item = {
                **declaration,
                "file_path": file_result.get("file_path"),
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

    # Resolve candidates after indexing all declarations.
    for declaration in declarations:
        source_name = declaration.get("qualified_name")

        for candidate in declaration.get("dependency_candidates", []):
            target_type = candidate.get("target_type")

            if not target_type:
                continue

            matches = type_index.get(target_type, [])

            if not matches:
                matches = type_index.get(_simple_type_name(target_type), [])

            # Avoid duplicate matches to the same declaration.
            unique_matches = {match.get("qualified_name"): match for match in matches}

            unique_matches = list(unique_matches.values())

            if len(unique_matches) == 1:
                target = unique_matches[0]

                dependencies.append(
                    {
                        "source": source_name,
                        "target": target.get("qualified_name"),
                        "target_type": target_type,
                        "status": "confirmed",
                        "evidence": candidate.get("evidence", []),
                        "source_file": declaration.get("file_path"),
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
                        "evidence": candidate.get("evidence", []),
                        "candidate_targets": [
                            match.get("qualified_name") for match in unique_matches
                        ],
                    }
                )

            else:
                dependencies.append(
                    {
                        "source": source_name,
                        "target": None,
                        "target_type": target_type,
                        "status": "unresolved",
                        "evidence": candidate.get("evidence", []),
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
        "dependencies": dependencies,
    }
