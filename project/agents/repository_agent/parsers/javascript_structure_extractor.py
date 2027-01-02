from pathlib import Path

from tree_sitter import Parser
from tree_sitter_language_pack import get_language


def _text(source: bytes, node) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    yield node
    for child in node.named_children:
        yield from _walk(child)


def _child_by_type(node, node_type):
    if node is None:
        return None

    for child in node.named_children:
        if child.type == node_type:
            return child

    return None


def _imports(source: bytes, root) -> list:
    imports = []

    for node in _walk(root):
        if node.type != "import_statement":
            continue

        import_text = _text(source, node)
        source_node = None

        for child in node.named_children:
            if child.type == "string":
                source_node = child
                break

        imports.append(
            {
                "source": _text(source, source_node).strip("'\"")
                if source_node
                else None,
                "statement": import_text,
                "line": node.start_point.row + 1,
            }
        )

    return imports


def _modifiers(source: bytes, node) -> list:
    modifiers = []

    for child in node.children:
        if child.type in {
            "static",
            "async",
            "get",
            "set",
        }:
            modifiers.append(_text(source, child))

    return modifiers


def _parameters(source: bytes, node) -> list:
    if node is None:
        return []

    parameters = []

    for child in node.named_children:
        if child.type in {
            "identifier",
            "assignment_pattern",
            "rest_pattern",
            "object_pattern",
            "array_pattern",
        }:
            parameters.append(
                {
                    "name": _text(source, child),
                    "type": None,
                }
            )

    return parameters


def _extract_fields(source: bytes, class_body) -> list:
    fields = []

    if class_body is None:
        return fields

    for member in class_body.named_children:
        if member.type not in {
            "field_definition",
            "public_field_definition",
        }:
            continue

        name_node = None

        for child in member.named_children:
            if child.type in {
                "property_identifier",
                "private_property_identifier",
                "identifier",
            }:
                name_node = child
                break

        fields.append(
            {
                "name": _text(source, name_node) if name_node else None,
                "type": None,
                "modifiers": _modifiers(source, member),
                "line": member.start_point.row + 1,
                "source": _text(source, member),
            }
        )

    return fields


def _extract_methods(source: bytes, class_body) -> tuple:
    methods = []
    constructors = []

    if class_body is None:
        return methods, constructors

    for member in class_body.named_children:
        if member.type != "method_definition":
            continue

        name_node = member.child_by_field_name("name")
        parameters_node = member.child_by_field_name("parameters")

        method_name = _text(source, name_node)
        method_parameters = _parameters(source, parameters_node)

        method = {
            "name": method_name,
            "parameters": method_parameters,
            "return_type": None,
            "modifiers": _modifiers(source, member),
            "annotations": [],
            "line": member.start_point.row + 1,
            "source": _text(source, member),
        }

        if method_name == "constructor":
            constructors.append(method)
        else:
            methods.append(method)

    return methods, constructors


def _extract_declaration(
    source: bytes,
    node,
    parent_name: str = None,
) -> list:
    declarations = []

    name_node = node.child_by_field_name("name")
    if name_node is None:
        return declarations

    class_name = _text(source, name_node)

    qualified_name = f"{parent_name}.{class_name}" if parent_name else class_name

    class_body = node.child_by_field_name("body")
    heritage = _child_by_type(node, "class_heritage")

    extends = []
    if heritage:
        for child in heritage.named_children:
            if child.type in {
                "identifier",
                "member_expression",
                "call_expression",
            }:
                extends.append(_text(source, child))

    fields = _extract_fields(source, class_body)
    methods, constructors = _extract_methods(source, class_body)

    declaration = {
        "name": class_name,
        "qualified_name": qualified_name,
        "parent_class": parent_name,
        "kind": "class",
        "language": "javascript",
        "annotations": [],
        "modifiers": _modifiers(source, node),
        "extends": extends,
        "implements": [],
        "fields": fields,
        "constructors": constructors,
        "methods": methods,
        "dependency_candidates": [],
        "line_start": node.start_point.row + 1,
        "line_end": node.end_point.row + 1,
        "source": _text(source, node),
    }

    declarations.append(declaration)

    # Extract nested class declarations.
    if class_body:
        for member in class_body.named_children:
            if member.type == "class_declaration":
                declarations.extend(
                    _extract_declaration(
                        source,
                        member,
                        qualified_name,
                    )
                )

    return declarations


def extract_javascript_structure(file_path: str) -> dict:
    path = Path(file_path)

    result = {
        "file_path": str(path),
        "language": "javascript",
        "status": "parsed",
        "declarations": [],
        "imports": [],
        "syntax_errors": 0,
    }

    try:
        source = path.read_bytes()
        parser = Parser()
        parser.language = get_language("javascript")
        tree = parser.parse(source)
        root = tree.root_node

        result["imports"] = _imports(source, root)

        declarations = []

        for node in root.named_children:
            if node.type == "class_declaration":
                declarations.extend(_extract_declaration(source, node))

        result["declarations"] = declarations

        result["syntax_errors"] = sum(
            1 for node in _walk(root) if node.type == "ERROR" or node.is_missing
        )

        if result["syntax_errors"] > 0:
            result["status"] = "parsed_with_errors"

    except (OSError, ValueError, RuntimeError) as error:
        result["status"] = "failed"
        result["error"] = str(error)

    return result
