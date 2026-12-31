"""Retrieve repository evolution data from the USKG graph."""

from agents.repository_agent.services.neo4j_service import (
    get_driver,
    NEO4J_DATABASE,
)


def _validate_repository_id(repository_id: str) -> str:
    if not repository_id or any(
        c not in "0123456789abcdef-" for c in repository_id.lower()
    ):
        raise ValueError("Invalid repository ID.")

    return repository_id


def _get_latest_evolution_run(session, repository_id: str):
    query = """
    MATCH (r:Repository {id: $repository_id})
          -[:HAS_ANALYSIS]->(a:AnalysisRun)
          -[:HAS_EVOLUTION_SUMMARY]->(e:EvolutionSummary)

    RETURN a.id AS run_id
    ORDER BY a.completed_at DESC
    LIMIT 1
    """

    result = session.run(
        query,
        repository_id=repository_id,
    ).single()

    return result["run_id"] if result else None


def get_evolution_summary(repository_id: str) -> dict:
    """Retrieve the latest repository-wide evolution summary from Neo4j."""

    repository_id = _validate_repository_id(repository_id)
    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        run_id = _get_latest_evolution_run(session, repository_id)

        if run_id is None:
            raise FileNotFoundError(
                "No persisted evolution summary found. Run repository analysis first."
            )

        query = """
        MATCH (a:AnalysisRun {id: $run_id})
              -[:HAS_EVOLUTION_SUMMARY]->(e:EvolutionSummary)

        RETURN properties(e) AS summary
        """

        record = session.run(query, run_id=run_id).single()

    if record is None:
        raise FileNotFoundError("Evolution summary not found in USKG.")

    summary = dict(record["summary"])
    summary["run_id"] = run_id
    summary["status"] = "available"

    return summary


def get_file_evolution(repository_id: str, limit: int = 500) -> dict:
    """Retrieve file-level evolution records from the latest Neo4j snapshot."""

    repository_id = _validate_repository_id(repository_id)

    if limit < 1 or limit > 5000:
        raise ValueError("limit must be between 1 and 5000.")

    driver = get_driver()

    with driver.session(database=NEO4J_DATABASE) as session:
        run_id = _get_latest_evolution_run(session, repository_id)

        if run_id is None:
            raise FileNotFoundError(
                "No persisted file evolution found. Run repository analysis first."
            )

        count_query = """
        MATCH (a:AnalysisRun {id: $run_id})
              -[:HAS_FILE_EVOLUTION]->(f:FileEvolution)

        RETURN count(f) AS total_files
        """

        total_record = session.run(
            count_query,
            run_id=run_id,
        ).single()

        files_query = """
        MATCH (a:AnalysisRun {id: $run_id})
              -[:HAS_FILE_EVOLUTION]->(f:FileEvolution)

        RETURN properties(f) AS file
        ORDER BY f.total_churn DESC, f.file_path ASC
        LIMIT $limit
        """

        file_records = session.run(
            files_query,
            run_id=run_id,
            limit=limit,
        )

        files = [dict(record["file"]) for record in file_records]

    total_files = total_record["total_files"] if total_record else 0

    return {
        "repository_id": repository_id,
        "run_id": run_id,
        "total_files": total_files,
        "returned_files": len(files),
        "limit": limit,
        "files": files,
        "status": "available",
    }
