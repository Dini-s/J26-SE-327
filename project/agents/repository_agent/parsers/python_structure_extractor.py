from pathlib import Path

from tree_sitter import Parser
from tree_sitter_language_pack import get_language


def _text(source: bytes, node) -> str:
    if node is None:
        return ""

    return source[node.start_byte : node.end_byte].decode(
        "utf-8",
        errors="replace",
    )


def _walk(node):
    yield node

    for child in node.named_children:
        yield from _walk(child)


def _unwrap_definition(node):
    """Unwrap decorated Python class or function definitions."""
    if node.type == "decorated_definition":
        for child in node.named_children:
            if child.type in {"class_definition", "function_definition"}:
                return child

    return node


def _annotations(node, source: bytes) -> list:
    """Extract Python decorators."""
    if node.type == "decorated_definition":
        return [
            _text(source, child)
            for child in node.named_children
            if child.type == "decorator"
        ]

    return []


def _parameters(node, source: bytes) -> list:
    parameters = []

    if node is None:
        return parameters

    for child in node.named_children:
        if child.type in {"identifier", "typed_parameter"}:
            parameters.append(
                {
                    "name": _text(source, child.child_by_field_name("name"))
                    if child.type == "typed_parameter"
                    else _text(source, child),
                    "type": _text(source, child.child_by_field_name("type"))
                    if child.type == "typed_parameter"
                    else None,
                    "annotations": [],
                    "source": _text(source, child),
                }
            )

        elif child.type in {
            "default_parameter",
            "typed_default_parameter",
            "list_splat_pattern",
            "dictionary_splat_pattern",
        }:
            name_node = child.child_by_field_name("name") or child.child_by_field_name(
                "left"
            )

            type_node = child.child_by_field_name("type")

            parameters.append(
                {
                    "name": _text(source, name_node) or None,
                    "type": _text(source, type_node) or None,
                    "annotations": [],
                    "source": _text(source, child),
                }
            )

    return parameters


def _assignment_fields(node, source: bytes, instance=False) -> list:
    """Extract class attributes or self attributes."""
    fields = []

    for current in _walk(node):
        if current.type not in {"assignment", "annotated_assignment"}:
            continue

        left = current.child_by_field_name("left")
        right = current.child_by_field_name("right")
        type_node = current.child_by_field_name("type")

        if left is None:
            continue

        if instance:
            if left.type != "attribute":
                continue

            object_node = left.child_by_field_name("object")
            attribute_node = left.child_by_field_name("attribute")

            if _text(source, object_node) != "self":
                continue

            name = _text(source, attribute_node)

        else:
            if left.type != "identifier":
                continue

            name = _text(source, left)

        fields.append(
            {
                "name": name,
                "type": _text(source, type_node) or None,
                "annotations": [],
                "modifiers": ["instance"] if instance else ["class"],
                "start_line": current.start_point.row + 1,
                "end_line": current.end_point.row + 1,
                "source": _text(source, current),
            }
        )

    return fields


def _extract_dependency_evidence(fields, constructors, methods):
    """Extract Python class-level dependency candidates."""

    evidence = {}

    for field in fields:
        dependency_type = field.get("type")

        if dependency_type:
            evidence.setdefault(dependency_type, []).append(
                {
                    "evidence_type": "field_type",
                    "member": field.get("name"),
                }
            )

    for constructor in constructors:
        for parameter in constructor["parameters"]:
            dependency_type = parameter.get("type")

            if dependency_type and parameter.get("name") not in {"self", "cls"}:
                evidence.setdefault(dependency_type, []).append(
                    {
                        "evidence_type": "constructor_parameter",
                        "member": constructor.get("name"),
                        "parameter": parameter.get("name"),
                    }
                )

    return [
        {
            "target_type": target,
            "evidence": items,
        }
        for target, items in evidence.items()
    ]


def _extract_declaration(node, source: bytes, parent_class=None):
    name_node = node.child_by_field_name("name")
    body_node = node.child_by_field_name("body")
    name = _text(source, name_node) or None

    qualified_name = f"{parent_class}.{name}" if parent_class and name else name

    superclass_node = node.child_by_field_name("superclasses")

    extends = []

    if superclass_node is not None:
        extends = [_text(source, child) for child in superclass_node.named_children]

    declaration = {
        "name": name,
        "qualified_name": qualified_name,
        "kind": "class",
        "parent_class": parent_class,
        "annotations": [],
        "modifiers": [],
        "extends": extends,
        "implements": [],
        "fields": [],
        "constructors": [],
        "methods": [],
        "dependency_candidates": [],
        "start_line": node.start_point.row + 1,
        "end_line": node.end_point.row + 1,
        "source": _text(source, node),
    }

    nested_declarations = []

    if body_node is None:
        return declaration, nested_declarations

    for child in body_node.named_children:
        definition = _unwrap_definition(child)

        if definition.type == "class_definition":
            nested, descendants = _extract_declaration(
                definition,
                source,
                parent_class=qualified_name,
            )

            nested["annotations"] = _annotations(child, source)
            nested_declarations.append(nested)
            nested_declarations.extend(descendants)

        elif definition.type == "function_definition":
            method_name = _text(
                source,
                definition.child_by_field_name("name"),
            )

            parameters_node = definition.child_by_field_name("parameters")
            return_type = definition.child_by_field_name("return_type")
            method_body = definition.child_by_field_name("body")

            method = {
                "name": method_name,
                "return_type": _text(source, return_type) or None,
                "parameters": _parameters(parameters_node, source),
                "annotations": _annotations(child, source),
                "modifiers": [],
                "start_line": child.start_point.row + 1,
                "end_line": child.end_point.row + 1,
                "source": _text(source, child),
            }

            if method_name == "__init__":
                declaration["constructors"].append(method)

                if method_body is not None:
                    declaration["fields"].extend(
                        _assignment_fields(
                            method_body,
                            source,
                            instance=True,
                        )
                    )
            else:
                declaration["methods"].append(method)

        elif definition.type in {"assignment", "annotated_assignment"}:
            declaration["fields"].extend(_assignment_fields(definition, source))

        declaration["dependency_candidates"] = _extract_dependency_evidence(
            declaration["fields"],
            declaration["constructors"],
            declaration["methods"],
        )

    return declaration, nested_declarations


def extract_python_structure(file_path: str) -> dict:
    """Parse Python source and extract class-level structure."""
    path = Path(file_path)
    source = path.read_bytes()

    parser = Parser(get_language("python"))
    tree = parser.parse(source)

    declarations = []
    imports = []

    for node in tree.root_node.named_children:
        if node.type in {
            "import_statement",
            "import_from_statement",
        }:
            imports.append(
                {
                    "import": _text(source, node),
                    "start_line": node.start_point.row + 1,
                    "end_line": node.end_point.row + 1,
                }
            )

        definition = _unwrap_definition(node)

        if definition.type == "class_definition":
            declaration, nested = _extract_declaration(
                definition,
                source,
            )

            declaration["annotations"] = _annotations(node, source)

            declarations.append(declaration)
            declarations.extend(nested)

    return {
        "file_path": str(path),
        "language": "python",
        "status": "parsed",
        "package": None,
        "declarations": declarations,
        "imports": imports,
        "syntax_errors": tree.root_node.has_error,
    }
