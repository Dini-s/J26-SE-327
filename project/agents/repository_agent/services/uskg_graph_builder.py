import json
from typing import Any
from pathlib import Path
from agents.repository_agent.services.neo4j_service import (
    get_driver,
    NEO4J_DATABASE,
)
from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
    to_windows_long_path,
)
from agents.repository_agent.parsers.module_identity import get_module_identity


def create_uskg_constraints() -> None:
    """Create uniqueness constraints for the initial USKG node types."""

    constraints = [
        """
        CREATE CONSTRAINT repository_id_unique IF NOT EXISTS
        FOR (r:Repository)
        REQUIRE r.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT package_id_unique IF NOT EXISTS
        FOR (p:Package)
        REQUIRE p.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT codefile_id_unique IF NOT EXISTS
        FOR (f:CodeFile)
        REQUIRE f.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT analysis_run_id_unique IF NOT EXISTS
        FOR (a:AnalysisRun)
        REQUIRE a.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT package_metric_snapshot_id_unique IF NOT EXISTS
        FOR (s:PackageMetricSnapshot)
        REQUIRE s.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT hrim_prediction_id_unique IF NOT EXISTS
        FOR (p:HRIMPrediction)
        REQUIRE p.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT class_id_unique IF NOT EXISTS
        FOR (c:Class)
        REQUIRE c.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT interface_id_unique IF NOT EXISTS
        FOR (i:Interface)
        REQUIRE i.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT field_id_unique IF NOT EXISTS
        FOR (f:Field)
        REQUIRE f.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT method_id_unique IF NOT EXISTS
        FOR (m:Method)
        REQUIRE m.id IS UNIQUE
        """,
    ]

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        for query in constraints:
            session.run(query).consume()


def create_repository_node(repository: dict[str, Any]) -> dict[str, str]:
    """Create or update a repository node in the USKG."""

    query = """
    MERGE (r:Repository {id: $repository_id})

    SET r.created_at = coalesce(r.created_at, datetime()),
        r.name = $name,
        r.url = $url,
        r.provider = $provider,
        r.branch = $branch,
        r.status = $status,
        r.updated_at = datetime()

    RETURN r.id AS repository_id
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            repository_id=repository["id"],
            name=repository["name"],
            url=repository["url"],
            provider=repository["provider"],
            branch=repository["branch"],
            status=repository.get("status", "Registered"),
        ).single()

    if result is None:
        raise RuntimeError("Failed to persist repository in Neo4j.")

    return {
        "repository_id": result["repository_id"],
        "status": "stored",
    }


def list_repository_nodes() -> list[dict[str, Any]]:
    """Retrieve all registered repositories from Neo4j."""

    query = """
    MATCH (r:Repository)
    OPTIONAL MATCH (r)-[:HAS_ANALYSIS]->(a:AnalysisRun)
    WITH r, a
    ORDER BY a.completed_at DESC
    WITH r, collect(a)[0] AS latest_analysis
    RETURN r.id AS id,
           r.name AS name,
           r.url AS url,
           r.provider AS provider,
           r.branch AS branch,
           r.status AS status,
           coalesce(r.language, latest_analysis.language) AS language,
           coalesce(r.technology, latest_analysis.technology) AS technology,
           r.created_at AS created_at
    ORDER BY r.created_at DESC
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        records = session.run(query).data()

    repositories = []

    for record in records:
        created_at = record.get("created_at")

        repositories.append(
            {
                **record,
                "created_at": (created_at.iso_format() if created_at else None),
            }
        )

    return repositories


def get_repository_node(repository_id: str) -> dict[str, Any] | None:
    """Retrieve one repository from Neo4j."""

    query = """
    MATCH (r:Repository {id: $repository_id})
    OPTIONAL MATCH (r)-[:HAS_ANALYSIS]->(a:AnalysisRun)
    WITH r, a
    ORDER BY a.completed_at DESC
    WITH r, collect(a)[0] AS latest_analysis
    RETURN r.id AS id,
           r.name AS name,
           r.url AS url,
           r.provider AS provider,
           r.branch AS branch,
           r.status AS status,
           coalesce(r.language, latest_analysis.language) AS language,
           coalesce(r.technology, latest_analysis.technology) AS technology,
           r.created_at AS created_at
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        record = session.run(
            query,
            repository_id=repository_id,
        ).single()

    if record is None:
        return None

    repository = dict(record)
    created_at = repository.get("created_at")

    repository["created_at"] = created_at.iso_format() if created_at else None

    return repository


def update_repository_node_status(
    repository_id: str,
    new_status: str,
) -> bool:
    """Update a repository's status in Neo4j."""

    query = """
    MATCH (r:Repository {id: $repository_id})
    SET r.status = $new_status,
        r.updated_at = datetime()
    RETURN r.id AS repository_id
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            repository_id=repository_id,
            new_status=new_status,
        ).single()

    return result is not None


def update_repository_node_analysis_metadata(
    repository_id: str,
    language: str | None,
    technology: str | None,
) -> bool:
    """Persist the latest detected language and technology on a Repository node."""

    query = """
    MATCH (r:Repository {id: $repository_id})
    SET r.language = coalesce($language, r.language),
        r.technology = coalesce($technology, r.technology),
        r.status = 'Analysis Complete',
        r.updated_at = datetime()
    RETURN r.id AS repository_id
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            repository_id=repository_id,
            language=language,
            technology=technology,
        ).single()

    return result is not None


def create_repository_and_packages(
    repository_id: str,
    repository_name: str,
    repository_url: str,
    structure_rows: list[dict[str, Any]],
) -> dict[str, int]:
    """Create or update Repository and Package nodes."""

    repository_query = """
    MERGE (r:Repository {id: $repository_id})
    SET r.name = $repository_name,
        r.url = $repository_url,
        r.updated_at = datetime()
    RETURN r.id AS repository_id
    """

    package_query = """
    MATCH (r:Repository {id: $repository_id})
    UNWIND $packages AS package
    MERGE (p:Package {id: package.id})
    SET p.module_id = package.module_id,
        p.module_path = package.module_path,
        p.language = package.language,
        p.source_file_count = package.source_file_count,
        p.lines_of_code = package.lines_of_code,
        p.updated_at = datetime()
    MERGE (r)-[:CONTAINS]->(p)
    RETURN count(p) AS package_count
    """

    packages = []

    for row in structure_rows:
        module_id = row["module_id"]

        packages.append(
            {
                "id": f"{repository_id}::{module_id}",
                "module_id": module_id,
                "module_path": row["module_path"],
                "language": row["language"],
                "source_file_count": int(row["source_file_count"]),
                "lines_of_code": int(row["lines_of_code"]),
            }
        )

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        session.run(
            repository_query,
            repository_id=repository_id,
            repository_name=repository_name,
            repository_url=repository_url,
        ).consume()

        result = session.run(
            package_query,
            repository_id=repository_id,
            packages=packages,
        ).single()

    return {
        "repositories": 1,
        "packages": result["package_count"],
    }


def create_code_files(
    repository_id: str,
    repository_path: str,
) -> dict[str, int]:
    """Create CodeFile nodes and connect them to their Package nodes."""

    repo_root = Path(repository_path)

    source_records = discover_source_files(
        str(repo_root),
        include_tests=False,
    )

    files = []
    skipped_files = 0

    for record in source_records:
        if record["source_type"] != "production_candidate":
            continue

        relative_path = record["file_path"]
        language = record["language"]
        absolute_path = repo_root / relative_path

        try:
            with open(
                to_windows_long_path(absolute_path),
                "r",
                encoding="utf-8",
                errors="replace",
            ) as source_file:
                content = source_file.read()

        except OSError:
            skipped_files += 1
            continue

        identity = get_module_identity(
            repo_root,
            absolute_path,
            language,
            content,
        )

        module_id = identity["module_id"]

        files.append(
            {
                "id": f"{repository_id}::{relative_path}",
                "file_path": relative_path,
                "file_name": absolute_path.name,
                "language": language,
                "module_id": module_id,
                "package_id": f"{repository_id}::{module_id}",
                "lines_of_code": int(record["loc"]),
                "file_size_bytes": int(record["file_size_bytes"]),
            }
        )

    query = """
    UNWIND $files AS file
    MATCH (p:Package {id: file.package_id})
    MERGE (f:CodeFile {id: file.id})
    SET f.file_path = file.file_path,
        f.file_name = file.file_name,
        f.language = file.language,
        f.module_id = file.module_id,
        f.lines_of_code = file.lines_of_code,
        f.file_size_bytes = file.file_size_bytes,
        f.updated_at = datetime()
    MERGE (p)-[:CONTAINS]->(f)
    RETURN count(f) AS code_file_count
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            files=files,
        ).single()

    created_count = result["code_file_count"] if result else 0

    return {
        "code_files": created_count,
        "skipped_files": skipped_files,
        "unmatched_files": len(files) - created_count,
    }


def create_dependency_relationships(
    repository_id: str,
    dependency_rows: list[dict[str, Any]],
) -> dict[str, int]:
    """Create DEPENDS_ON relationships between Package nodes."""

    dependencies = []

    for row in dependency_rows:
        source_module_id = row["source_module_id"]
        target_module_id = row["target_module_id"]

        dependencies.append(
            {
                "source_package_id": f"{repository_id}::{source_module_id}",
                "target_package_id": f"{repository_id}::{target_module_id}",
                "import_count": int(row["import_count"]),
            }
        )

    query = """
    UNWIND $dependencies AS dependency

    MATCH (source:Package {id: dependency.source_package_id})
    MATCH (target:Package {id: dependency.target_package_id})

    MERGE (source)-[rel:DEPENDS_ON]->(target)

    SET rel.import_count = dependency.import_count,
        rel.updated_at = datetime()

    RETURN count(rel) AS relationship_count
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            dependencies=dependencies,
        ).single()

    relationship_count = result["relationship_count"] if result else 0

    return {
        "relationships": relationship_count,
        "unmatched_dependencies": len(dependencies) - relationship_count,
    }


def update_package_architecture_metrics(
    repository_id: str,
    metric_rows: list[dict[str, Any]],
) -> dict[str, int]:
    """Update existing Package nodes with architecture metrics."""

    metrics = []

    for row in metric_rows:
        module_id = row["module_id"]

        metrics.append(
            {
                "package_id": f"{repository_id}::{module_id}",
                "fan_in": int(row["fan_in"]),
                "fan_out": int(row["fan_out"]),
                "weighted_fan_in": int(row["weighted_fan_in"]),
                "weighted_fan_out": int(row["weighted_fan_out"]),
                "afferent_coupling": int(row["afferent_coupling"]),
                "efferent_coupling": int(row["efferent_coupling"]),
                "total_coupling": int(row["total_coupling"]),
                "instability": float(row["instability"]),
                "dependency_graph_density": float(row["dependency_graph_density"]),
                "in_cycle": bool(int(row["in_cycle"])),
                "unreadable_files": int(row["unreadable_files"]),
            }
        )

    query = """
    UNWIND $metrics AS metric

    MATCH (p:Package {id: metric.package_id})

    SET p.fan_in = metric.fan_in,
        p.fan_out = metric.fan_out,
        p.weighted_fan_in = metric.weighted_fan_in,
        p.weighted_fan_out = metric.weighted_fan_out,
        p.afferent_coupling = metric.afferent_coupling,
        p.efferent_coupling = metric.efferent_coupling,
        p.total_coupling = metric.total_coupling,
        p.instability = metric.instability,
        p.dependency_graph_density = metric.dependency_graph_density,
        p.in_cycle = metric.in_cycle,
        p.unreadable_files = metric.unreadable_files,
        p.metrics_updated_at = datetime()

    RETURN count(p) AS updated_packages
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            metrics=metrics,
        ).single()

    updated_count = result["updated_packages"] if result else 0

    return {
        "updated_packages": updated_count,
        "unmatched_packages": len(metrics) - updated_count,
    }


def create_analysis_run(
    repository_id: str,
    analysis_result: dict[str, Any],
) -> dict[str, Any]:
    """Store one analysis execution and link it to its repository."""

    query = """
    MATCH (r:Repository {id: $repository_id})

    MERGE (a:AnalysisRun {id: $run_id})

    SET a.status = $status,
        a.started_at = datetime($started_at),
        a.completed_at = datetime($completed_at),
        a.language = $language,
        a.technology = $technology,
        a.summary = $summary,
        a.created_at = datetime()

    MERGE (r)-[:HAS_ANALYSIS]->(a)

    RETURN a.id AS run_id
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            repository_id=repository_id,
            run_id=analysis_result["run_id"],
            status=analysis_result["status"],
            started_at=analysis_result["started_at"],
            completed_at=analysis_result["completed_at"],
            language=analysis_result["language"],
            technology=analysis_result["technology"],
            summary=json.dumps(analysis_result["summary"]),
        ).single()

    if result is None:
        raise LookupError("Repository not found in USKG.")

    return {
        "run_id": result["run_id"],
        "status": "stored",
    }


def persist_class_structure(
    repository_id: str,
    run_id: str,
    class_structure: dict[str, Any],
    class_dependencies: dict[str, Any],
) -> dict[str, int]:
    """Persist class-level structure and confirmed internal dependencies."""

    driver = get_driver()

    counts = {
        "declarations": 0,
        "fields": 0,
        "methods": 0,
        "dependencies": 0,
    }

    with driver.session(database=NEO4J_DATABASE) as session:
        for file_data in class_structure.get("files", []):
            file_path = file_data.get("file_path")

            if not file_path:
                continue

            code_file_id = f"{repository_id}::{file_path}"

            for declaration in file_data.get("declarations", []):
                qualified_name = declaration.get("qualified_name")

                if not qualified_name:
                    continue

                kind = declaration.get("kind", "").lower()

                if kind not in {"class", "interface"}:
                    continue

                label = "Interface" if kind == "interface" else "Class"
                declaration_id = f"{repository_id}::{qualified_name}"

                declaration_query = f"""
                MATCH (f:CodeFile {{id: $code_file_id}})
                MATCH (a:AnalysisRun {{id: $run_id}})

                MERGE (d:{label} {{id: $declaration_id}})

                SET d.name = $name,
                    d.qualified_name = $qualified_name,
                    d.package = $package,
                    d.language = $language,
                    d.modifiers = $modifiers,
                    d.annotations = $annotations,
                    d.extends = $extends,
                    d.implements = $implements,
                    d.start_line = $start_line,
                    d.end_line = $end_line

                MERGE (f)-[:DECLARES]->(d)
                MERGE (d)-[:OBSERVED_IN]->(a)

                RETURN d.id AS id
                """

                result = session.run(
                    declaration_query,
                    code_file_id=code_file_id,
                    run_id=run_id,
                    declaration_id=declaration_id,
                    name=declaration.get("name"),
                    qualified_name=qualified_name,
                    package=declaration.get("package"),
                    language=file_data.get("language"),
                    modifiers=declaration.get("modifiers", []),
                    annotations=declaration.get("annotations", []),
                    extends=declaration.get("extends", []),
                    implements=declaration.get("implements", []),
                    start_line=declaration.get("start_line"),
                    end_line=declaration.get("end_line"),
                ).single()

                if result is None:
                    continue

                counts["declarations"] += 1

                # Persist fields.
                for field in declaration.get("fields", []):
                    field_name = field.get("name")

                    if not field_name:
                        continue

                    field_id = f"{declaration_id}::field::{field_name}"

                    session.run(
                        f"""
                        MATCH (d:{label} {{id: $declaration_id}})
                        MATCH (a:AnalysisRun {{id: $run_id}})

                        MERGE (f:Field {{id: $field_id}})

                        SET f.name = $name,
                            f.type = $field_type,
                            f.modifiers = $modifiers,
                            f.annotations = $annotations,
                            f.start_line = $start_line,
                            f.end_line = $end_line

                        MERGE (d)-[:HAS_FIELD]->(f)
                        MERGE (f)-[:OBSERVED_IN]->(a)
                        """,
                        declaration_id=declaration_id,
                        run_id=run_id,
                        field_id=field_id,
                        name=field_name,
                        field_type=field.get("type"),
                        modifiers=field.get("modifiers", []),
                        annotations=field.get("annotations", []),
                        start_line=field.get("start_line"),
                        end_line=field.get("end_line"),
                    )

                    counts["fields"] += 1

                # Persist methods and constructors.
                members = [
                    (method, "method") for method in declaration.get("methods", [])
                ] + [
                    (constructor, "constructor")
                    for constructor in declaration.get("constructors", [])
                ]

                for method, member_kind in members:
                    method_name = method.get("name")

                    if not method_name:
                        continue

                    parameters = method.get("parameters", [])

                    signature = (
                        method_name
                        + "("
                        + ",".join(
                            parameter.get("type", "unknown") for parameter in parameters
                        )
                        + ")"
                    )

                    method_id = f"{declaration_id}::method::{member_kind}::{signature}"

                    session.run(
                        f"""
                        MATCH (d:{label} {{id: $declaration_id}})
                        MATCH (a:AnalysisRun {{id: $run_id}})

                        MERGE (m:Method {{id: $method_id}})

                        SET m.name = $name,
                            m.signature = $signature,
                            m.kind = $member_kind,
                            m.return_type = $return_type,
                            m.parameters = $method_parameters,
                            m.modifiers = $modifiers,
                            m.annotations = $annotations,
                            m.start_line = $start_line,
                            m.end_line = $end_line

                        MERGE (d)-[:HAS_METHOD]->(m)
                        MERGE (m)-[:OBSERVED_IN]->(a)
                        """,
                        declaration_id=declaration_id,
                        run_id=run_id,
                        method_id=method_id,
                        name=method_name,
                        signature=signature,
                        member_kind=member_kind,
                        return_type=method.get("return_type"),
                        method_parameters=json.dumps(parameters),
                        modifiers=method.get("modifiers", []),
                        annotations=method.get("annotations", []),
                        start_line=method.get("start_line"),
                        end_line=method.get("end_line"),
                    )

                    counts["methods"] += 1

        # Persist only confirmed internal class-level dependencies.
        for dependency in class_dependencies.get("dependencies", []):
            if (
                dependency.get("status") != "confirmed"
                or dependency.get("dependency_scope") != "internal"
            ):
                continue

            source = dependency.get("source")
            target = dependency.get("target")

            if not source or not target:
                continue

            result = session.run(
                """
                MATCH (source)
                WHERE (source:Class OR source:Interface)
                  AND source.id = $source_id

                MATCH (target)
                WHERE (target:Class OR target:Interface)
                  AND target.id = $target_id

                MERGE (source)-[r:DEPENDS_ON]->(target)

                SET r.evidence = $evidence,
                    r.evidence_count = $evidence_count,
                    r.dependency_scope = 'internal'

                RETURN source.id AS source_id
                """,
                source_id=f"{repository_id}::{source}",
                target_id=f"{repository_id}::{target}",
                evidence=json.dumps(dependency.get("evidence", [])),
                evidence_count=len(dependency.get("evidence", [])),
            ).single()

            if result is not None:
                counts["dependencies"] += 1

    return counts


def create_package_metric_snapshots(
    repository_id: str,
    run_id: str,
    metric_rows: list[dict[str, Any]],
) -> dict[str, int]:
    """Store historical architecture metrics for each package and analysis run."""

    snapshots = []

    for row in metric_rows:
        module_id = row["module_id"]
        package_id = f"{repository_id}::{module_id}"

        snapshots.append(
            {
                "id": f"{run_id}::{package_id}",
                "package_id": package_id,
                "module_id": module_id,
                "language": row["language"],
                "module_path": row["module_path"],
                "source_file_count": int(row["source_file_count"]),
                "lines_of_code": int(row["lines_of_code"]),
                "unreadable_files": int(row["unreadable_files"]),
                "fan_in": int(row["fan_in"]),
                "fan_out": int(row["fan_out"]),
                "weighted_fan_in": int(row["weighted_fan_in"]),
                "weighted_fan_out": int(row["weighted_fan_out"]),
                "afferent_coupling": int(row["afferent_coupling"]),
                "efferent_coupling": int(row["efferent_coupling"]),
                "total_coupling": int(row["total_coupling"]),
                "instability": float(row["instability"]),
                "dependency_graph_density": float(row["dependency_graph_density"]),
                "in_cycle": bool(int(row["in_cycle"])),
            }
        )

    query = """
    MATCH (a:AnalysisRun {id: $run_id})
    UNWIND $snapshots AS snapshot

    MATCH (p:Package {id: snapshot.package_id})

    MERGE (s:PackageMetricSnapshot {id: snapshot.id})

    SET s.module_id = snapshot.module_id,
        s.language = snapshot.language,
        s.module_path = snapshot.module_path,
        s.source_file_count = snapshot.source_file_count,
        s.lines_of_code = snapshot.lines_of_code,
        s.unreadable_files = snapshot.unreadable_files,
        s.fan_in = snapshot.fan_in,
        s.fan_out = snapshot.fan_out,
        s.weighted_fan_in = snapshot.weighted_fan_in,
        s.weighted_fan_out = snapshot.weighted_fan_out,
        s.afferent_coupling = snapshot.afferent_coupling,
        s.efferent_coupling = snapshot.efferent_coupling,
        s.total_coupling = snapshot.total_coupling,
        s.instability = snapshot.instability,
        s.dependency_graph_density = snapshot.dependency_graph_density,
        s.in_cycle = snapshot.in_cycle

    MERGE (a)-[:HAS_PACKAGE_SNAPSHOT]->(s)
    MERGE (s)-[:OF_PACKAGE]->(p)

    RETURN count(s) AS snapshot_count
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            run_id=run_id,
            snapshots=snapshots,
        ).single()

    created_count = result["snapshot_count"] if result else 0

    return {
        "snapshots": created_count,
        "unmatched_packages": len(snapshots) - created_count,
    }


def create_hrim_prediction_nodes(
    repository_id: str,
    run_id: str,
    predictions: list[dict[str, Any]],
    model_type: str,
    feature_dimensions: int | None = None,
    temporal_alignment_verified: bool = False,
) -> dict[str, int]:
    """Persist package-level HRIM proxy predictions in the USKG."""

    prediction_rows = []

    for prediction in predictions:
        package_path = prediction["package_path"]
        module_id = f"java::{package_path}"
        package_id = f"{repository_id}::{module_id}"

        prediction_id = f"{run_id}::{model_type}::{package_id}"

        prediction_rows.append(
            {
                "id": prediction_id,
                "package_id": package_id,
                "repository_id": repository_id,
                "run_id": run_id,
                "package_path": package_path,
                "proxy_probability": float(prediction["proxy_probability"]),
                "predicted_proxy_label": int(prediction["predicted_proxy_label"]),
                "target": prediction["target"],
                "model_type": model_type,
                "feature_dimensions": (
                    prediction.get("feature_dimensions") or feature_dimensions
                ),
                "temporal_alignment_verified": (
                    prediction.get("temporal_alignment_verified")
                    if prediction.get("temporal_alignment_verified") is not None
                    else temporal_alignment_verified
                ),
                "interpretation": prediction.get("interpretation", ""),
            }
        )

    query = """
    MATCH (a:AnalysisRun {id: $run_id})
    UNWIND $predictions AS prediction

    MATCH (p:Package {id: prediction.package_id})

    MERGE (hp:HRIMPrediction {id: prediction.id})

    SET hp.repository_id = prediction.repository_id,
        hp.run_id = prediction.run_id,
        hp.package_path = prediction.package_path,
        hp.proxy_probability = prediction.proxy_probability,
        hp.predicted_proxy_label = prediction.predicted_proxy_label,
        hp.target = prediction.target,
        hp.model_type = prediction.model_type,
        hp.feature_dimensions = prediction.feature_dimensions,
        hp.temporal_alignment_verified =
            prediction.temporal_alignment_verified,
        hp.interpretation = prediction.interpretation,
        hp.created_at = datetime()

    MERGE (a)-[:HAS_PREDICTION]->(hp)
    MERGE (hp)-[:PREDICTS]->(p)

    RETURN count(hp) AS prediction_count
    """

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        result = session.run(
            query,
            run_id=run_id,
            predictions=prediction_rows,
        ).single()

    stored_count = result["prediction_count"] if result else 0

    return {
        "predictions": stored_count,
        "unmatched_packages": len(prediction_rows) - stored_count,
    }
