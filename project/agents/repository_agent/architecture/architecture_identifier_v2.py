import argparse
import csv
import json
import os
import re
from collections import defaultdict
from pathlib import Path

EXCLUDED_DIRS = {
    ".git",
    ".idea",
    ".vscode",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "vendor",
    "build",
    "dist",
    "target",
    "coverage",
    "tests",
    "test",
    "docs",
    "doc",
    ".next",
    ".nuxt",
}
SOURCE_EXTENSIONS = {
    ".java",
    ".py",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
}
MANIFEST_NAMES = {
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "Dockerfile",
    "go.mod",
}
TEMPLATE_EXTENSIONS = {
    ".html",
    ".htm",
    ".jsp",
    ".ftl",
    ".mustache",
    ".jinja",
    ".jinja2",
    ".twig",
    ".ejs",
    ".hbs",
}


def read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_csv(path):
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def discover_repository_files(root):
    source_files, manifests, template_files = [], [], []
    for current, directories, filenames in os.walk(root):
        directories[:] = [
            name
            for name in directories
            if name.lower() not in EXCLUDED_DIRS and not name.startswith(".")
        ]
        current_path = Path(current)
        for filename in filenames:
            path = current_path / filename
            suffix = path.suffix.lower()
            if suffix in SOURCE_EXTENSIONS:
                source_files.append(path)
            if filename.lower() in MANIFEST_NAMES:
                manifests.append(path)
            if suffix in TEMPLATE_EXTENSIONS:
                template_files.append(path)
    return sorted(source_files), sorted(manifests), sorted(template_files)


def load_manifest_evidence(manifests, root):
    dependencies, frameworks, build_tools = set(), set(), set()
    compose_services, nested_manifest_directories, manifest_paths = set(), set(), []

    for path in manifests:
        name = path.name.lower()
        manifest_paths.append(path.relative_to(root).as_posix())

        if name == "package.json":
            try:
                data = json.loads(read_text(path))
                deps = {
                    **data.get("dependencies", {}),
                    **data.get("devDependencies", {}),
                }
                dependencies.update(deps.keys())
                for framework in (
                    "react",
                    "express",
                    "next",
                    "vue",
                    "angular",
                    "nestjs",
                    "socket.io",
                ):
                    if framework in deps:
                        frameworks.add(framework)
                for tool in ("webpack", "vite", "grunt"):
                    if tool in deps:
                        build_tools.add(tool)
            except (json.JSONDecodeError, OSError, TypeError):
                pass

        elif name == "requirements.txt":
            for line in read_text(path).splitlines():
                value = line.strip().lower()
                if value and not value.startswith(("#", "-")):
                    dependency = re.split(r"[<=>~!\[]", value)[0].strip()
                    if dependency:
                        dependencies.add(dependency)
                        if dependency in {"django", "fastapi", "flask"}:
                            frameworks.add(dependency)

        elif name == "pyproject.toml":
            content = read_text(path).lower()
            for framework in ("django", "fastapi", "flask"):
                if re.search(rf"\b{re.escape(framework)}\b", content):
                    frameworks.add(framework)
                    dependencies.add(framework)
            if "entry-points" in content or "entry_points" in content:
                dependencies.add("python-entry-points")
            if "setuptools" in content:
                build_tools.add("setuptools")

        elif name == "setup.py":
            content = read_text(path).lower()
            if "django" in content:
                frameworks.add("django")
                dependencies.add("django")
            if "setuptools" in content:
                build_tools.add("setuptools")

        elif name == "pom.xml":
            build_tools.add("maven")
            content = read_text(path).lower()
            for framework in (
                "spring-boot",
                "spring-webmvc",
                "spring-cloud",
                "spring-kafka",
            ):
                if framework in content:
                    frameworks.add(framework)
                    dependencies.add(framework)

        elif name.startswith("build.gradle"):
            build_tools.add("gradle")
            content = read_text(path).lower()
            for framework in ("spring-boot", "spring-cloud", "spring-kafka"):
                if framework in content:
                    frameworks.add(framework)
                    dependencies.add(framework)

        elif name == "go.mod":
            content = read_text(path).lower()
            for term in ("grpc", "kafka", "rabbitmq"):
                if term in content:
                    dependencies.add(term)

        elif name in {
            "docker-compose.yml",
            "docker-compose.yaml",
            "compose.yml",
            "compose.yaml",
        }:
            in_services = False
            service_indent = None
            for line in read_text(path).splitlines():
                if re.match(r"^\s*services\s*:", line):
                    in_services = True
                    service_indent = len(line) - len(line.lstrip()) + 2
                    continue
                if in_services:
                    match = re.match(r"^(\s+)([A-Za-z0-9_.-]+)\s*:\s*(?:#.*)?$", line)
                    if match and len(match.group(1)) == service_indent:
                        compose_services.add(match.group(2))
                    elif line.strip() and not line.lstrip().startswith("#"):
                        indent = len(line) - len(line.lstrip())
                        if service_indent is not None and indent < service_indent:
                            in_services = False

        if path.parent != root:
            nested_manifest_directories.add(path.parent.relative_to(root).as_posix())

    return {
        "dependencies": dependencies,
        "frameworks": frameworks,
        "build_tools": build_tools,
        "compose_services": compose_services,
        "nested_manifest_directories": nested_manifest_directories,
        "manifest_paths": manifest_paths,
    }


def get_directory_names(root, source_files):
    names = set()
    for path in source_files:
        try:
            names.update(part.lower() for part in path.relative_to(root).parts[:-1])
        except ValueError:
            continue
    return names


def get_top_level_modules(root, source_files):
    modules = set()
    for path in source_files:
        try:
            relative = path.relative_to(root)
            if len(relative.parts) > 1:
                modules.add(relative.parts[0].lower())
        except ValueError:
            continue
    return modules


def inspect_source_evidence(source_files):
    patterns = {
        "event_publish_subscribe": re.compile(
            r"\b(publish|subscribe|emit|onMessage|sendMessage|dispatchEvent|EventEmitter)\b",
            re.IGNORECASE,
        ),
        "plugin_registration": re.compile(
            r"\b(registerPlugin|register_extension|pluginRegistry|plugin_manager|extensionPoint|registerHook)\b",
            re.IGNORECASE,
        ),
        "dependency_injection": re.compile(
            r"@Autowired|@Inject|Depends\s*\(|container\.bind",
            re.IGNORECASE,
        ),
        "domain_application": re.compile(
            r"\b(use_cases?|application|domain|ports|adapters)\b",
            re.IGNORECASE,
        ),
        "controller_routes": re.compile(
            r"@Controller|@RestController|router\.(get|post|put|delete)|app\.(get|post|put|delete)",
            re.IGNORECASE,
        ),
        "java_controllers": re.compile(r"@(Controller|RestController)\b"),
        "java_entities": re.compile(r"@Entity\b"),
        "java_services": re.compile(r"@Service\b"),
        "java_repositories": re.compile(r"@Repository\b"),
        "django_models": re.compile(
            r"\bclass\s+\w+\s*\([^)]*\bmodels\.Model\b[^)]*\)\s*:",
            re.MULTILINE,
        ),
        "django_view_functions": re.compile(
            r"\bdef\s+\w+\s*\(\s*request\b",
            re.MULTILINE,
        ),
        "django_class_views": re.compile(
            r"\bclass\s+\w+\s*\([^)]*(?:View|APIView|TemplateView|ListView|DetailView|FormView)[^)]*\)\s*:",
            re.MULTILINE,
        ),
        "django_url_routing": re.compile(r"\b(?:path|re_path)\s*\(", re.MULTILINE),
    }
    found = defaultdict(list)
    for path in source_files:
        content = read_text(path)
        if content:
            for key, pattern in patterns.items():
                if pattern.search(content):
                    found[key].append(path.as_posix())
    return found


def load_v2_graph(root, repository_name):
    project_root = Path(__file__).resolve().parents[3]
    structural_path = (
        project_root / "data" / "structural_v2" / f"{repository_name}_structure_v2.csv"
    )
    dependency_path = (
        project_root
        / "data"
        / "dependencies_v2"
        / f"{repository_name}_dependencies_v2.csv"
    )
    structural_rows, dependency_rows = (
        read_csv(structural_path),
        read_csv(dependency_path),
    )

    modules = {
        row.get("module_id", "").strip()
        for row in structural_rows
        if row.get("module_id", "").strip()
    }
    edges = set()
    for row in dependency_rows:
        source = row.get("source_module_id", "").strip()
        target = row.get("target_module_id", "").strip()
        if source in modules and target in modules and source != target:
            edges.add((source, target))
    return modules, edges


def calculate_evidence_score(evidence):
    """Heuristic evidence strength, not a calibrated probability."""
    return round(min(0.95, 0.35 + 0.10 * len(set(evidence))), 2)


def classify_level(score):
    if score >= 0.75:
        return "high"
    if score >= 0.55:
        return "medium"
    return "low"


def identify_architecture(
    root, source_files, manifests, template_files, modules, edges
):
    directory_names = get_directory_names(root, source_files)
    top_modules = get_top_level_modules(root, source_files)
    manifest_data = load_manifest_evidence(manifests, root)
    source_evidence = inspect_source_evidence(source_files)
    dependencies = manifest_data["dependencies"]
    frameworks = manifest_data["frameworks"]
    compose_services = manifest_data["compose_services"]

    has_models = bool(directory_names.intersection({"models", "model"}))
    has_controllers = bool(directory_names.intersection({"controllers", "controller"}))
    has_views = bool(directory_names.intersection({"views", "view"}))

    results = {}

    def add(pattern, evidence):
        unique = list(dict.fromkeys(evidence))
        if unique:
            score = calculate_evidence_score(unique)
            results[pattern] = {
                "name": pattern,
                "evidence_score": score,
                "evidence_level": classify_level(score),
                "evidence": unique,
            }

    # 1. Layered architecture
    presentation = {
        "presentation",
        "ui",
        "views",
        "view",
        "controllers",
        "controller",
        "routes",
        "route",
        "web",
    }
    business = {
        "services",
        "service",
        "business",
        "application",
        "usecases",
        "use_cases",
    }
    data_access = {
        "repositories",
        "repository",
        "dao",
        "persistence",
        "models",
        "model",
        "database",
        "data",
    }
    layer_groups = sum(
        [
            bool(directory_names.intersection(presentation)),
            bool(directory_names.intersection(business)),
            bool(directory_names.intersection(data_access)),
        ]
    )
    layered_evidence = []
    if directory_names.intersection(presentation):
        layered_evidence.append("Presentation-related directories found.")
    if directory_names.intersection(business):
        layered_evidence.append("Business/application directories found.")
    if directory_names.intersection(data_access):
        layered_evidence.append("Data-access directories found.")
    if layer_groups >= 3:
        add("layered", layered_evidence)

    # 2. MVC / MTV
    mvc_evidence = []
    java_controllers = source_evidence.get("java_controllers", [])
    java_entities = source_evidence.get("java_entities", [])

    if java_controllers:
        mvc_evidence.append(
            f"{len(java_controllers)} Java source files contain @Controller or @RestController."
        )
    if java_entities:
        mvc_evidence.append(f"{len(java_entities)} Java source files contain @Entity.")
    if template_files and java_controllers:
        mvc_evidence.append(
            "Java controller and server-rendered template evidence supports MVC."
        )

    if "django" in frameworks:
        django_models = source_evidence.get("django_models", [])
        django_views = source_evidence.get(
            "django_view_functions", []
        ) + source_evidence.get("django_class_views", [])
        django_routes = source_evidence.get("django_url_routing", [])

        if django_models:
            mvc_evidence.append(
                f"Django model classes found in {len(django_models)} source files."
            )
        elif has_models:
            mvc_evidence.append("Django model-related source directories found.")

        if django_views:
            mvc_evidence.append(
                f"Django view functions/classes found in {len(set(django_views))} source files."
            )
        elif has_views:
            mvc_evidence.append("Django view-related source directories found.")

        if template_files:
            mvc_evidence.append(
                f"Django framework with {len(template_files)} production template files."
            )
        if django_routes:
            mvc_evidence.append(
                f"Django URL routing constructs found in {len(django_routes)} source files."
            )

        role_count = sum(
            [
                bool(django_models or has_models),
                bool(django_views or has_views),
                bool(template_files),
            ]
        )
        if role_count < 2:
            mvc_evidence = [
                item for item in mvc_evidence if not item.startswith("Django ")
            ]

    if "express" in frameworks and has_models and has_controllers:
        mvc_evidence.append(
            "Express application with model and controller directories."
        )

    if len(mvc_evidence) >= 2:
        add("mvc_mtv", mvc_evidence)

    # 3. Microservices
    microservice_evidence = []
    if len(compose_services) >= 2:
        microservice_evidence.append(
            f"Compose configuration declares {len(compose_services)} services."
        )
    if len(manifest_data["nested_manifest_directories"]) >= 2:
        microservice_evidence.append("Multiple nested application manifests found.")
    if "spring-cloud" in frameworks:
        microservice_evidence.append("Spring Cloud dependency detected.")
    service_directory = bool(
        directory_names.intersection({"services", "microservices", "service"})
    )
    if service_directory and len(top_modules) >= 2:
        microservice_evidence.append(
            "Service-oriented directory structure with multiple modules."
        )
    if len(microservice_evidence) >= 2:
        add("microservices", microservice_evidence)

    # 4. Modular monolith (candidate, not proof)

    # 4. Modular Monolith
    #
    # Conservative detection:
    # Do not infer a monolith merely from module count or
    # the absence of Docker Compose microservices.
    #
    # Explicit deployment-boundary evidence is required.

    modular_evidence = []

    nested_manifests = manifest_data["nested_manifest_directories"]

    if len(top_modules) >= 3 and len(modules) >= 4:
        modular_evidence.append("Multiple internal source modules identified.")

    if len(nested_manifests) >= 2:
        modular_evidence.append(
            "Multiple independently configured application "
            "manifests found; this does not support a single "
            "monolithic deployment."
        )

    # Do not classify Modular Monolith without independent
    # evidence of a single deployable application boundary.
    #
    # Current static evidence does not establish that boundary.
    single_deployment_confirmed = False

    if single_deployment_confirmed and modular_evidence:
        add("modular_monolith", modular_evidence)

    # 5. Clean / Hexagonal
    clean_evidence = []
    clean_terms = {
        "domain",
        "application",
        "use_cases",
        "usecases",
        "ports",
        "adapters",
        "infrastructure",
    }
    matching_clean_terms = directory_names.intersection(clean_terms)
    if len(matching_clean_terms) >= 2:
        clean_evidence.append(
            "Architecture-oriented directories: "
            + ", ".join(sorted(matching_clean_terms))
        )
    if source_evidence.get("dependency_injection"):
        clean_evidence.append("Dependency-injection constructs found in source code.")
    if source_evidence.get("domain_application"):
        clean_evidence.append(
            "Domain/application/port/adapter terminology found in source code."
        )
    if len(clean_evidence) >= 2:
        add("clean_hexagonal", clean_evidence)

    # 6. Client-server
    client_server_evidence = []
    client_dirs = directory_names.intersection({"client", "frontend", "web", "ui"})
    server_dirs = directory_names.intersection({"server", "backend", "api"})
    if client_dirs and server_dirs:
        client_server_evidence.append(
            "Separate client-side and server-side directories found."
        )
    if "express" in frameworks and "react" in frameworks:
        client_server_evidence.append("React and Express frameworks detected.")
    if "next" in frameworks:
        client_server_evidence.append(
            "Next.js full-stack framework detected; client-server structure is possible."
        )
    if frameworks.intersection({"django", "fastapi", "flask"}):
        client_server_evidence.append("Python web framework detected.")
    if client_server_evidence:
        add("client_server", client_server_evidence)

    # 7. Event-driven
    event_evidence = []
    event_dependencies = {
        "kafka",
        "spring-kafka",
        "rabbitmq",
        "pika",
        "celery",
        "kombu",
        "redis",
        "nats",
        "socket.io",
        "amqplib",
        "bullmq",
    }
    matched_event_dependencies = dependencies.intersection(event_dependencies)
    if matched_event_dependencies:
        event_evidence.append(
            "Event/messaging dependencies: "
            + ", ".join(sorted(matched_event_dependencies))
        )
    if source_evidence.get("event_publish_subscribe"):
        event_evidence.append(
            "Publish/subscribe or event-handling source constructs found."
        )
    if event_evidence:
        add("event_driven", event_evidence)

    # 8. Plugin-based
    plugin_evidence = []
    if directory_names.intersection({"plugins", "extensions", "addons"}):
        plugin_evidence.append("Plugin/extension/add-on directories found.")
    if "python-entry-points" in dependencies:
        plugin_evidence.append("Python package entry-point mechanism detected.")
    if source_evidence.get("plugin_registration"):
        plugin_evidence.append(
            "Plugin registration or extension-hook constructs found."
        )
    if plugin_evidence:
        add("plugin_based", plugin_evidence)

    ranked = sorted(
        results.values(), key=lambda item: item["evidence_score"], reverse=True
    )
    primary = None
    if ranked:
        if len(ranked) == 1:
            primary = ranked[0]["name"]
        elif ranked[0]["evidence_score"] >= 0.65 and (
            ranked[0]["evidence_score"] - ranked[1]["evidence_score"] >= 0.20
        ):
            primary = ranked[0]["name"]

    return {
        "architecture_styles": ranked,
        "primary_architecture": primary or "undetermined",
        "graph_summary": {
            "structural_module_count": len(modules),
            "dependency_edge_count": len(edges),
        },
        "manifest_summary": {
            "frameworks": sorted(frameworks),
            "dependencies": sorted(dependencies),
            "build_tools": sorted(manifest_data["build_tools"]),
            "compose_services": sorted(compose_services),
        },
        "detection_note": (
            "Rule-based static architecture identification. Scores are heuristic evidence "
            "strengths, not calibrated probabilities. Detected patterns require review "
            "against repository design documentation."
        ),
    }


def save_results(repository_name, result, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{repository_name}_architecture_identification_v2.json"
    csv_path = output_dir / f"{repository_name}_architecture_identification_v2.csv"

    with json_path.open("w", encoding="utf-8") as file:
        json.dump(result, file, indent=4, ensure_ascii=False)

    fields = [
        "repository",
        "architecture",
        "evidence_score",
        "evidence_level",
        "evidence",
        "primary_architecture",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for item in result["architecture_styles"]:
            writer.writerow(
                {
                    "repository": repository_name,
                    "architecture": item["name"],
                    "evidence_score": item["evidence_score"],
                    "evidence_level": item["evidence_level"],
                    "evidence": json.dumps(item["evidence"]),
                    "primary_architecture": result["primary_architecture"],
                }
            )
    return json_path, csv_path


def main():
    parser = argparse.ArgumentParser(
        description="Evidence-based multi-label Architecture Identifier V2"
    )
    parser.add_argument("repo_path")
    parser.add_argument("--output-dir", default="data/architecture_v2")
    args = parser.parse_args()

    root = Path(args.repo_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository not found: {root}")

    source_files, manifests, template_files = discover_repository_files(root)
    modules, edges = load_v2_graph(root, root.name)
    result = identify_architecture(
        root, source_files, manifests, template_files, modules, edges
    )

    output_dir = Path(args.output_dir)
    if not output_dir.is_absolute():
        output_dir = Path.cwd() / output_dir
    json_path, csv_path = save_results(root.name, result, output_dir)

    print("\n=== Architecture Identifier V2 ===")
    print(f"Repository: {root.name}")
    print(f"Source files inspected: {len(source_files)}")
    print(f"Manifest files inspected: {len(manifests)}")
    print(f"Template files inspected: {len(template_files)}")
    print(f"Structural modules: {len(modules)}")
    print(f"Dependency edges: {len(edges)}")
    print("\nDetected architecture styles:")
    if not result["architecture_styles"]:
        print("No architecture pattern identified with available evidence.")
    for item in result["architecture_styles"]:
        print(
            f"- {item['name']} | evidence score={item['evidence_score']} "
            f"| level={item['evidence_level']}"
        )
    print(f"\nPrimary architecture: {result['primary_architecture']}")
    print(f"JSON output: {json_path}")
    print(f"CSV output: {csv_path}")
    print("\nNote: Scores are heuristic evidence strengths, not probabilities.")


if __name__ == "__main__":
    main()
