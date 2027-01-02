from typing import Any

from agents.repository_agent.services.neo4j_service import (
    get_driver,
    NEO4J_DATABASE,
)


COMPARISON_METRICS = [
    "source_file_count",
    "lines_of_code",
    "unreadable_files",
    "fan_in",
    "fan_out",
    "weighted_fan_in",
    "weighted_fan_out",
    "afferent_coupling",
    "efferent_coupling",
    "total_coupling",
    "instability",
    "dependency_graph_density",
    "in_cycle",
]


def get_repository_analysis_history(repository_id: str) -> dict[str, Any]:
    """Return all saved analysis runs for a repository."""

    if not repository_id or any(
        char not in "0123456789abcdef-" for char in repository_id.lower()
    ):
        raise ValueError("Invalid repository ID.")

    query = """
    MATCH (r:Repository {id: $repository_id})
        -[:HAS_ANALYSIS]->(a:AnalysisRun)

    OPTIONAL MATCH (a)-[:HAS_PACKAGE_SNAPSHOT]->(s:PackageMetricSnapshot)

    WITH
        a,
        count(DISTINCT s) AS package_snapshot_count

    RETURN
        a.id AS run_id,
        a.status AS status,
        toString(a.started_at) AS started_at,
        toString(a.completed_at) AS completed_at,
        a.language AS language,
        a.technology AS technology,
        a.summary AS summary,
        package_snapshot_count

    ORDER BY completed_at DESC
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        records = session.run(
            query,
            repository_id=repository_id,
        )

        runs = [dict(record) for record in records]

    return {
        "repository_id": repository_id,
        "total_runs": len(runs),
        "runs": runs,
    }


def compare_package_snapshots(
    repository_id: str,
    previous_run_id: str,
    current_run_id: str,
) -> dict[str, Any]:
    """
    Compare package-level architecture metrics between two analysis runs.

    This function is read-only. It retrieves historical snapshots from
    Neo4j and calculates metric differences without modifying graph data.
    """

    if not repository_id or not previous_run_id or not current_run_id:
        raise ValueError("Repository ID and both analysis run IDs are required.")

    if previous_run_id == current_run_id:
        raise ValueError("Previous and current analysis runs must be different.")

    query = """
    MATCH (r:Repository {id: $repository_id})
    MATCH (r)-[:HAS_ANALYSIS]->(previous:AnalysisRun {id: $previous_run_id})
    MATCH (r)-[:HAS_ANALYSIS]->(current:AnalysisRun {id: $current_run_id})

    CALL (previous) {
        WITH previous
        OPTIONAL MATCH (previous)-[:HAS_PACKAGE_SNAPSHOT]->(s:PackageMetricSnapshot)
                       -[:OF_PACKAGE]->(p:Package)
        RETURN collect(
            CASE WHEN s IS NOT NULL THEN {
                package_id: p.id,
                module_id: p.module_id,
                module_path: p.module_path,
                source_file_count: s.source_file_count,
                lines_of_code: s.lines_of_code,
                unreadable_files: s.unreadable_files,
                fan_in: s.fan_in,
                fan_out: s.fan_out,
                weighted_fan_in: s.weighted_fan_in,
                weighted_fan_out: s.weighted_fan_out,
                afferent_coupling: s.afferent_coupling,
                efferent_coupling: s.efferent_coupling,
                total_coupling: s.total_coupling,
                instability: s.instability,
                dependency_graph_density: s.dependency_graph_density,
                in_cycle: s.in_cycle
            } END
        ) AS previous_snapshots
    }

    CALL (current) {
        WITH current
        OPTIONAL MATCH (current)-[:HAS_PACKAGE_SNAPSHOT]->(s:PackageMetricSnapshot)
                       -[:OF_PACKAGE]->(p:Package)
        RETURN collect(
            CASE WHEN s IS NOT NULL THEN {
                package_id: p.id,
                module_id: p.module_id,
                module_path: p.module_path,
                source_file_count: s.source_file_count,
                lines_of_code: s.lines_of_code,
                unreadable_files: s.unreadable_files,
                fan_in: s.fan_in,
                fan_out: s.fan_out,
                weighted_fan_in: s.weighted_fan_in,
                weighted_fan_out: s.weighted_fan_out,
                afferent_coupling: s.afferent_coupling,
                efferent_coupling: s.efferent_coupling,
                total_coupling: s.total_coupling,
                instability: s.instability,
                dependency_graph_density: s.dependency_graph_density,
                in_cycle: s.in_cycle
            } END
        ) AS current_snapshots
    }

    RETURN
        previous.id AS previous_run_id,
        current.id AS current_run_id,
        previous.status AS previous_status,
        current.status AS current_status,
        previous_snapshots,
        current_snapshots
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        record = session.run(
            query,
            repository_id=repository_id,
            previous_run_id=previous_run_id,
            current_run_id=current_run_id,
        ).single()

    if record is None:
        raise ValueError(
            "Repository or one of the requested analysis runs was not found, "
            "or the runs do not belong to the specified repository."
        )

    previous_snapshots = [
        dict(snapshot)
        for snapshot in record["previous_snapshots"]
        if snapshot is not None
    ]

    current_snapshots = [
        dict(snapshot)
        for snapshot in record["current_snapshots"]
        if snapshot is not None
    ]

    previous_by_package = {
        snapshot["package_id"]: snapshot for snapshot in previous_snapshots
    }

    current_by_package = {
        snapshot["package_id"]: snapshot for snapshot in current_snapshots
    }

    previous_package_ids = set(previous_by_package)
    current_package_ids = set(current_by_package)

    matched_package_ids = previous_package_ids & current_package_ids

    added_package_ids = current_package_ids - previous_package_ids
    removed_package_ids = previous_package_ids - current_package_ids

    package_comparisons = []

    for package_id in sorted(matched_package_ids):
        previous = previous_by_package[package_id]
        current = current_by_package[package_id]

        metric_changes = {}

        for metric in COMPARISON_METRICS:
            previous_value = previous.get(metric)
            current_value = current.get(metric)

            if previous_value is None or current_value is None:
                continue

            if metric == "in_cycle":
                changed = bool(previous_value) != bool(current_value)
                delta = None
            else:
                delta = current_value - previous_value
                changed = delta != 0

            metric_changes[metric] = {
                "previous": previous_value,
                "current": current_value,
                "delta": delta,
                "changed": changed,
            }

        changed_metrics = [
            metric for metric, values in metric_changes.items() if values["changed"]
        ]

        package_comparisons.append(
            {
                "package_id": package_id,
                "module_id": current.get("module_id"),
                "module_path": current.get("module_path"),
                "metric_changes": metric_changes,
                "has_metric_changes": bool(changed_metrics),
                "changed_metrics": changed_metrics,
            }
        )

    return {
        "repository_id": repository_id,
        "previous_run_id": record["previous_run_id"],
        "current_run_id": record["current_run_id"],
        "previous_status": record["previous_status"],
        "current_status": record["current_status"],
        "summary": {
            "previous_package_count": len(previous_by_package),
            "current_package_count": len(current_by_package),
            "matched_package_count": len(matched_package_ids),
            "added_package_count": len(added_package_ids),
            "removed_package_count": len(removed_package_ids),
            "packages_with_metric_changes": sum(
                item["has_metric_changes"] for item in package_comparisons
            ),
        },
        "added_package_ids": sorted(added_package_ids),
        "removed_package_ids": sorted(removed_package_ids),
        "package_comparisons": package_comparisons,
        "interpretation": (
            "Metric differences are structural change indicators. "
            "They do not independently establish architecture drift "
            "or confirmed architecture violations."
        ),
    }
