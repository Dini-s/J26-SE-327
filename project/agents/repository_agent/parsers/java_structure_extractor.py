import re
from tree_sitter import Parser
from tree_sitter_language_pack import get_language


def _text(source: bytes, node) -> str:
    """Return the source text represented by a syntax node."""
    if node is None:
        return ""

    return source[node.start_byte : node.end_byte].decode(
        "utf-8",
        errors="replace",
    )


def _walk(node):
    """Walk all syntax-tree descendants."""
    yield node

    for child in node.named_children:
        yield from _walk(child)


def _named_child(node, field_name):
    """Safely retrieve a named Tree-sitter field."""
    return node.child_by_field_name(field_name)


def _modifiers(node, source: bytes) -> dict:
    """Extract annotations and access/modifier keywords."""
    modifiers_node = next(
        (child for child in node.named_children if child.type == "modifiers"),
        None,
    )

    annotations = []
    keywords = []

    if modifiers_node is not None:
        for child in modifiers_node.named_children:
            if child.type in {"annotation", "marker_annotation"}:
                name_node = child.child_by_field_name("name")
                annotations.append(
                    _text(source, name_node) if name_node else _text(source, child)
                )
            else:
                keywords.append(_text(source, child))

    return {
        "annotations": annotations,
        "modifiers": keywords,
    }


def _parameters(parameters_node, source: bytes) -> list:
    """Extract constructor or method parameters."""
    parameters = []

    if parameters_node is None:
        return parameters

    for child in parameters_node.named_children:
        if child.type not in {
            "formal_parameter",
            "spread_parameter",
            "receiver_parameter",
        }:
            continue

        type_node = child.child_by_field_name("type")
        name_node = child.child_by_field_name("name")

        parameters.append(
            {
                "name": _text(source, name_node) or None,
                "type": _text(source, type_node) or None,
                "annotations": _modifiers(child, source)["annotations"],
                "source": _text(source, child),
            }
        )

    return parameters


def _field_declarations(node, source: bytes) -> list:
    """Extract all variables declared in a field declaration."""
    field_type = _text(source, node.child_by_field_name("type"))
    metadata = _modifiers(node, source)

    fields = []

    for child in node.named_children:
        if child.type != "variable_declarator":
            continue

        name_node = child.child_by_field_name("name")

        fields.append(
            {
                "name": _text(source, name_node) or None,
                "type": field_type or None,
                "annotations": metadata["annotations"],
                "modifiers": metadata["modifiers"],
                "start_line": child.start_point.row + 1,
                "end_line": child.end_point.row + 1,
                "source": _text(source, child),
            }
        )

    return fields


def _extract_type_references(type_name: str) -> list:
    """Extract application type names from Java generic type expressions."""

    if not type_name:
        return []

    ignored_types = {
        "String",
        "Integer",
        "Long",
        "Double",
        "Float",
        "Boolean",
        "Character",
        "Byte",
        "Short",
        "Void",
        "List",
        "Set",
        "Map",
        "Collection",
        "Iterable",
        "Optional",
        "ArrayList",
        "HashMap",
        "HashSet",
        "LinkedList",
        "Queue",
        "Deque",
        "Stream",
        "Object",
    }

    candidates = re.findall(
        r"\b[A-Z][A-Za-z0-9_]*\b",
        type_name,
    )

    return list(
        dict.fromkeys(
            candidate for candidate in candidates if candidate not in ignored_types
        )
    )


def _extract_dependency_evidence(fields, constructors, methods):
    """Extract class-level dependency candidates from member types."""

    evidence = {}

    def add_evidence(dependency_type, evidence_type, member, parameter=None):
        if not dependency_type:
            return

        for target_type in _extract_type_references(dependency_type):
            item = {
                "evidence_type": evidence_type,
                "member": member,
                "raw_type": dependency_type,
            }

            if parameter:
                item["parameter"] = parameter

            evidence.setdefault(target_type, []).append(item)

    # Field types
    for field in fields:
        add_evidence(
            field.get("type"),
            "field_type",
            field.get("name"),
        )

    # Constructor parameter types
    for constructor in constructors:
        for parameter in constructor.get("parameters", []):
            add_evidence(
                parameter.get("type"),
                "constructor_parameter",
                constructor.get("name"),
                parameter.get("name"),
            )

    # Method parameter and return types
    for method in methods:
        for parameter in method.get("parameters", []):
            add_evidence(
                parameter.get("type"),
                "method_parameter",
                method.get("name"),
                parameter.get("name"),
            )

        add_evidence(
            method.get("return_type"),
            "method_return_type",
            method.get("name"),
        )

    return [
        {
            "target_type": target,
            "evidence": items,
        }
        for target, items in evidence.items()
    ]


def _extract_declaration(
    node,
    source: bytes,
    parent_class=None,
    package_name=None,
):
    """Extract one Java declaration and its direct members."""
    name_node = node.child_by_field_name("name")
    body_node = node.child_by_field_name("body")

    name = _text(source, name_node) or None
    kind_map = {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "record_declaration": "record",
    }

    metadata = _modifiers(node, source)

    superclass_node = node.child_by_field_name("superclass")
    interfaces_node = node.child_by_field_name("interfaces")

    extends = []
    implements = []

    if superclass_node is not None:
        extends = [_text(source, child) for child in superclass_node.named_children]

    if interfaces_node is not None:
        type_list = interfaces_node.child_by_field_name("type_list")

        if type_list is not None:
            implements = [_text(source, child) for child in type_list.named_children]

    declaration = {
        "name": name,
        "qualified_name": (
            f"{parent_class}.{name}"
            if parent_class and name
            else f"{package_name}.{name}"
            if package_name and name
            else name
        ),
        "kind": kind_map[node.type],
        "parent_class": parent_class,
        "annotations": metadata["annotations"],
        "modifiers": metadata["modifiers"],
        "extends": extends,
        "implements": implements,
        "fields": [],
        "constructors": [],
        "methods": [],
        "start_line": node.start_point.row + 1,
        "end_line": node.end_point.row + 1,
        "source": _text(source, node),
    }

    if body_node is None:
        return declaration, []

    nested_declarations = []

    for child in body_node.named_children:
        if child.type == "field_declaration":
            declaration["fields"].extend(_field_declarations(child, source))

        elif child.type == "constructor_declaration":
            constructor_name = child.child_by_field_name("name")
            parameters_node = child.child_by_field_name("parameters")
            member_metadata = _modifiers(child, source)

            declaration["constructors"].append(
                {
                    "name": _text(source, constructor_name) or None,
                    "parameters": _parameters(parameters_node, source),
                    "annotations": member_metadata["annotations"],
                    "modifiers": member_metadata["modifiers"],
                    "start_line": child.start_point.row + 1,
                    "end_line": child.end_point.row + 1,
                    "source": _text(source, child),
                }
            )

        elif child.type == "method_declaration":
            method_name = child.child_by_field_name("name")
            return_type = child.child_by_field_name("type")
            parameters_node = child.child_by_field_name("parameters")
            member_metadata = _modifiers(child, source)

            declaration["methods"].append(
                {
                    "name": _text(source, method_name) or None,
                    "return_type": _text(source, return_type) or None,
                    "parameters": _parameters(parameters_node, source),
                    "annotations": member_metadata["annotations"],
                    "modifiers": member_metadata["modifiers"],
                    "start_line": child.start_point.row + 1,
                    "end_line": child.end_point.row + 1,
                    "source": _text(source, child),
                }
            )

        elif child.type in {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
        }:
            nested, descendants = _extract_declaration(
                child,
                source,
                parent_class=declaration["qualified_name"],
                package_name=package_name,
            )

            nested_declarations.append(nested)
            nested_declarations.extend(descendants)

    declaration["dependency_candidates"] = _extract_dependency_evidence(
        declaration["fields"],
        declaration["constructors"],
        declaration["methods"],
    )

    return declaration, nested_declarations


def extract_java_structure(file_path: str) -> dict:
    """Parse one Java source file and extract structural information."""
    from pathlib import Path

    path = Path(file_path)
    source = path.read_bytes()

    parser = Parser(get_language("java"))
    tree = parser.parse(source)

    declarations = []
    package_name = None
    imports = []

    for node in tree.root_node.named_children:
        if node.type == "package_declaration":
            package_node = next(
                (
                    child
                    for child in node.named_children
                    if child.type in {"scoped_identifier", "identifier"}
                ),
                None,
            )

            package_name = _text(source, package_node) or None

        elif node.type == "import_declaration":
            imports.append(
                {
                    "import": _text(source, node),
                    "start_line": node.start_point.row + 1,
                    "end_line": node.end_point.row + 1,
                }
            )

        elif node.type in {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
        }:
            declaration, nested = _extract_declaration(
                node,
                source,
                package_name=package_name,
            )

            declarations.append(declaration)
            declarations.extend(nested)

    return {
        "file_path": str(path),
        "language": "java",
        "status": "parsed",
        "package": package_name,
        "declarations": declarations,
        "imports": imports,
        "syntax_errors": tree.root_node.has_error,
    }
