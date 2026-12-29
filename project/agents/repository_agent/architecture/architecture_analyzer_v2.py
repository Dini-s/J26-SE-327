import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import networkx as nx


PROJECT_ROOT = Path(__file__).resolve().parents[3]

STRUCTURAL_DIR = PROJECT_ROOT / "data" / "structural_v2"
DEPENDENCY_DIR = PROJECT_ROOT / "data" / "dependencies_v2"
OUTPUT_DIR = PROJECT_ROOT / "data" / "architecture_v2"


def read_csv(path):
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_repository_data(repo_name):
    structural_file = STRUCTURAL_DIR / f"{repo_name}_structure_v2.csv"

    dependency_file = DEPENDENCY_DIR / f"{repo_name}_dependencies_v2.csv"

    structural_rows = read_csv(structural_file)
    dependency_rows = read_csv(dependency_file)

    return structural_rows, dependency_rows


def build_dependency_graph(repo_name, structural_rows, dependency_rows):

    graph = nx.DiGraph()

    modules = {}

    for row in structural_rows:
        module_id = row["module_id"].strip()

        if not module_id:
            continue

        if module_id in modules:
            raise ValueError(f"Duplicate structural module ID: {module_id}")

        if row.get("repository", "").strip() != repo_name:
            raise ValueError(f"Repository mismatch in structural data: {module_id}")

        modules[module_id] = row

        graph.add_node(
            module_id,
            language=row.get("language", ""),
            module_path=row.get("module_path", ""),
            source_file_count=int(row.get("source_file_count") or 0),
            lines_of_code=int(row.get("lines_of_code") or 0),
            unreadable_files=int(row.get("unreadable_files") or 0),
        )

    edge_weights = defaultdict(int)

    invalid_edges = 0
    blank_edges = 0
    self_edges = 0

    for row in dependency_rows:
        source = row.get("source_module_id", "").strip()
        target = row.get("target_module_id", "").strip()

        if not source or not target:
            blank_edges += 1
            continue

        if source == target:
            self_edges += 1
            continue

        if source not in modules or target not in modules:
            invalid_edges += 1
            continue

        if row.get("repository", "").strip() != repo_name:
            raise ValueError(
                f"Repository mismatch in dependency data: {source} -> {target}"
            )

        try:
            import_count = int(row.get("import_count") or 0)
        except ValueError:
            raise ValueError(f"Invalid import_count: {row.get('import_count')}")

        if import_count < 0:
            raise ValueError(f"Negative import_count: {source} -> {target}")

        edge_weights[(source, target)] += import_count

    for (source, target), weight in edge_weights.items():
        graph.add_edge(source, target, import_count=weight)

    audit = {
        "repository": repo_name,
        "structural_modules": len(modules),
        "dependency_rows": len(dependency_rows),
        "accepted_dependency_edges": graph.number_of_edges(),
        "invalid_dependency_edges": invalid_edges,
        "blank_dependency_rows": blank_edges,
        "self_dependency_rows": self_edges,
    }

    return graph, modules, audit


def calculate_module_metrics(graph, modules):

    metrics = []

    total_modules = graph.number_of_nodes()
    total_edges = graph.number_of_edges()

    graph_density = (
        total_edges / (total_modules * (total_modules - 1))
        if total_modules > 1
        else 0.0
    )

    for module_id in sorted(graph.nodes()):
        node_data = graph.nodes[module_id]

        fan_in = graph.in_degree(module_id)
        fan_out = graph.out_degree(module_id)

        weighted_fan_in = sum(
            data["import_count"] for _, _, data in graph.in_edges(module_id, data=True)
        )

        weighted_fan_out = sum(
            data["import_count"] for _, _, data in graph.out_edges(module_id, data=True)
        )

        afferent_coupling = fan_in
        efferent_coupling = fan_out

        total_coupling = afferent_coupling + efferent_coupling

        instability = efferent_coupling / total_coupling if total_coupling > 0 else 0.0

        metrics.append(
            {
                "repository": next(iter(modules.values()))["repository"],
                "module_id": module_id,
                "language": node_data["language"],
                "module_path": node_data["module_path"],
                "source_file_count": node_data["source_file_count"],
                "lines_of_code": node_data["lines_of_code"],
                "unreadable_files": node_data["unreadable_files"],
                "fan_in": fan_in,
                "fan_out": fan_out,
                "weighted_fan_in": weighted_fan_in,
                "weighted_fan_out": weighted_fan_out,
                "afferent_coupling": afferent_coupling,
                "efferent_coupling": efferent_coupling,
                "total_coupling": total_coupling,
                "instability": round(instability, 4),
                "dependency_graph_density": round(graph_density, 4),
                "in_cycle": 0,
            }
        )

    # Validate complete module coverage.
    metric_ids = [row["module_id"] for row in metrics]
    structural_ids = set(modules.keys())

    if len(metric_ids) != len(set(metric_ids)):
        raise ValueError("Duplicate module IDs in architecture metrics.")

    if set(metric_ids) != structural_ids:
        missing = structural_ids - set(metric_ids)
        extra = set(metric_ids) - structural_ids

        raise ValueError(
            f"Architecture metric coverage mismatch. Missing: {missing}, Extra: {extra}"
        )

    return metrics


def detect_dependency_cycles(graph, repo_name):

    findings = []

    cycle_groups = list(nx.strongly_connected_components(graph))

    cycle_groups = [group for group in cycle_groups if len(group) > 1]

    cycle_groups.sort(key=lambda group: sorted(group))

    cycle_members = set()

    for index, component in enumerate(cycle_groups, start=1):
        members = sorted(component)
        cycle_members.update(members)

        internal_edges = sorted(
            (source, target)
            for source, target in graph.edges()
            if source in component and target in component
        )

        findings.append(
            {
                "repository": repo_name,
                "finding_id": f"CYCLE-{index:03d}",
                "finding_type": "CIRCULAR_DEPENDENCY",
                "severity": "High",
                "status": "Candidate",
                "affected_modules": " | ".join(members),
                "module_count": len(members),
                "internal_dependency_edges": len(internal_edges),
                "evidence": " | ".join(
                    f"{source} -> {target}" for source, target in internal_edges
                ),
                "notes": (
                    "Strongly connected component containing multiple "
                    "modules. Review the dependency paths to confirm "
                    "the architectural cycle."
                ),
            }
        )

    return findings, cycle_members


def save_outputs(repo_name, metrics, findings, audit):

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    metrics_file = OUTPUT_DIR / f"{repo_name}_architecture_metrics_v2.csv"

    findings_file = OUTPUT_DIR / f"{repo_name}_architecture_findings_v2.csv"

    audit_file = OUTPUT_DIR / f"{repo_name}_architecture_audit_v2.json"

    metric_fields = list(metrics[0].keys()) if metrics else []

    finding_fields = [
        "repository",
        "finding_id",
        "finding_type",
        "severity",
        "status",
        "affected_modules",
        "module_count",
        "internal_dependency_edges",
        "evidence",
        "notes",
    ]

    write_csv(metrics_file, metrics, metric_fields)
    write_csv(findings_file, findings, finding_fields)

    with audit_file.open("w", encoding="utf-8") as file:
        json.dump(audit, file, indent=4)

    return metrics_file, findings_file, audit_file


def main():

    parser = argparse.ArgumentParser(description="Architecture Analyzer V2")

    parser.add_argument("repo_path", help="Repository directory path")

    args = parser.parse_args()

    repo_path = Path(args.repo_path)

    if not repo_path.is_absolute():
        repo_path = (Path.cwd() / repo_path).resolve()

    if not repo_path.is_dir():
        raise FileNotFoundError(f"Repository directory not found: {repo_path}")

    repo_name = repo_path.name

    structural_rows, dependency_rows = load_repository_data(repo_name)

    graph, modules, audit = build_dependency_graph(
        repo_name, structural_rows, dependency_rows
    )

    metrics = calculate_module_metrics(graph, modules)

    findings, cycle_members = detect_dependency_cycles(graph, repo_name)

    for row in metrics:
        if row["module_id"] in cycle_members:
            row["in_cycle"] = 1

    audit["circular_dependency_groups"] = len(findings)
    audit["modules_in_cycles"] = len(cycle_members)

    metrics_file, findings_file, audit_file = save_outputs(
        repo_name, metrics, findings, audit
    )

    print("\n=== Architecture Analyzer V2 ===")
    print(f"Repository: {repo_name}")
    print(f"Structural modules: {len(modules)}")
    print(f"Accepted dependency edges: {graph.number_of_edges()}")
    print(f"Circular dependency groups: {len(findings)}")
    print(f"Modules involved in cycles: {len(cycle_members)}")
    print(f"Invalid dependency edges: {audit['invalid_dependency_edges']}")

    print(f"\nMetrics: {metrics_file}")
    print(f"Findings: {findings_file}")
    print(f"Audit: {audit_file}")

    print(
        "\nNote: Coupling metrics describe dependency relationships. "
        "They do not independently prove architecture violations."
    )


if __name__ == "__main__":
    main()
