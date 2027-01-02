import argparse
from pathlib import Path

import networkx as nx
import pandas as pd


def calculate_graph_features(
    structural_path: Path,
    edge_path: Path,
    repository: str,
) -> pd.DataFrame:
    """Calculate dependency graph features for every structural module."""

    structural = pd.read_csv(structural_path)
    edges = pd.read_csv(edge_path)

    # Validate structural input
    required_structural = {"module_id"}
    missing = required_structural - set(structural.columns)

    if missing:
        raise ValueError(f"{structural_path}: missing columns {sorted(missing)}")

    # Validate dependency input
    required_edges = {"source_module_id", "target_module_id"}
    missing = required_edges - set(edges.columns)

    if missing:
        raise ValueError(f"{edge_path}: missing columns {sorted(missing)}")

    # Prepare structural module IDs
    structural["module_id"] = structural["module_id"].astype("string").str.strip()

    if structural["module_id"].isna().any() or structural["module_id"].eq("").any():
        raise ValueError(f"{structural_path}: invalid module IDs")

    if structural["module_id"].duplicated().any():
        raise ValueError(f"{structural_path}: duplicate module IDs")

    module_ids = structural["module_id"].tolist()

    # Prepare dependency edges
    edges = edges[["source_module_id", "target_module_id"]].copy()

    for column in ["source_module_id", "target_module_id"]:
        edges[column] = edges[column].astype("string").str.strip()

    invalid = (
        edges["source_module_id"].isna()
        | edges["target_module_id"].isna()
        | edges["source_module_id"].eq("")
        | edges["target_module_id"].eq("")
    )

    if invalid.any():
        raise ValueError(f"{edge_path}: {int(invalid.sum())} invalid dependency edges")

    # Validate that all dependency endpoints exist structurally
    structural_ids = set(module_ids)

    endpoints = set(edges["source_module_id"]) | set(edges["target_module_id"])

    unmatched = endpoints - structural_ids

    if unmatched:
        raise ValueError(
            f"{repository}: {len(unmatched)} unmatched dependency endpoints: "
            f"{sorted(unmatched)[:10]}"
        )

    # Do not silently discard duplicate dependency relationships
    duplicate_count = int(edges.duplicated().sum())

    if duplicate_count:
        raise ValueError(
            f"{edge_path}: found {duplicate_count} duplicate dependency edges"
        )

    # Build graph using ALL structural modules
    graph = nx.DiGraph()
    graph.add_nodes_from(module_ids)

    graph.add_edges_from(edges.itertuples(index=False, name=None))

    # Calculate graph metrics
    in_degree = dict(graph.in_degree())
    out_degree = dict(graph.out_degree())

    pagerank = nx.pagerank(graph)

    betweenness = nx.betweenness_centrality(
        graph,
        normalized=True,
    )

    # Deterministic weakly connected component IDs
    components = sorted(
        nx.weakly_connected_components(graph),
        key=lambda component: min(component),
    )

    component_ids = {}

    for component_id, component in enumerate(components):
        for module_id in component:
            component_ids[module_id] = component_id

    # Preserve structural module information
    result = structural[["module_id", "module_path", "language"]].copy()

    result.insert(0, "repository", repository)

    result["graph_in_degree"] = result["module_id"].map(in_degree)
    result["graph_out_degree"] = result["module_id"].map(out_degree)

    result["graph_total_degree"] = (
        result["graph_in_degree"] + result["graph_out_degree"]
    )

    result["graph_pagerank"] = result["module_id"].map(pagerank)

    result["graph_betweenness"] = result["module_id"].map(betweenness)

    result["graph_component_id"] = result["module_id"].map(component_ids)

    isolated_count = sum(1 for module in graph.nodes() if graph.degree(module) == 0)

    print(
        f"{repository}: "
        f"nodes={graph.number_of_nodes()}, "
        f"edges={graph.number_of_edges()}, "
        f"isolated_modules={isolated_count}, "
        f"components={len(components)}, "
        f"duplicate_edges={duplicate_count}"
    )

    return result


def main():
    parser = argparse.ArgumentParser(
        description="Generate V2 module-level dependency graph features."
    )

    parser.add_argument(
        "--structural-dir",
        default="data/structural_v2",
    )

    parser.add_argument(
        "--dependencies-dir",
        default="data/dependencies_v2",
    )

    parser.add_argument(
        "--output",
        default="data/processed/dependency_graph_features_v2.csv",
    )

    args = parser.parse_args()

    structural_dir = Path(args.structural_dir)
    dependencies_dir = Path(args.dependencies_dir)
    output_path = Path(args.output)

    if not structural_dir.exists():
        raise SystemExit(f"Structural directory not found: {structural_dir}")

    if not dependencies_dir.exists():
        raise SystemExit(f"Dependency directory not found: {dependencies_dir}")

    structural_files = sorted(structural_dir.glob("*_structure_v2.csv"))

    if not structural_files:
        raise SystemExit(f"No structural V2 CSV files found in {structural_dir}")

    frames = []

    for structural_path in structural_files:
        repository = structural_path.name.removesuffix("_structure_v2.csv")

        edge_path = dependencies_dir / (f"{repository}_dependencies_v2.csv")

        if not edge_path.exists():
            raise FileNotFoundError(
                f"Missing dependency file for {repository}: {edge_path}"
            )

        features = calculate_graph_features(
            structural_path,
            edge_path,
            repository,
        )

        frames.append(features)

    result = pd.concat(frames, ignore_index=True)

    if result.duplicated(["repository", "module_id"]).any():
        raise ValueError("Duplicate repository/module keys in final graph features.")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    result.to_csv(output_path, index=False)

    print("\n========== V2 GRAPH FEATURE SUMMARY ==========")
    print(f"Total module records: {len(result)}")
    print(f"Repositories: {result['repository'].nunique()}")
    print(f"Isolated modules: {int((result['graph_total_degree'] == 0).sum())}")
    print(f"Saved features: {output_path}")


if __name__ == "__main__":
    main()
