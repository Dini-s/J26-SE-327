from fastapi import APIRouter, HTTPException
from agents.repository_agent.services.neo4j_service import verify_connection
from neo4j.exceptions import Neo4jError


router = APIRouter()


@router.get("/health")
def neo4j_health_check():
    """Check connectivity to the ASPIRE Neo4j database."""
    try:
        result = verify_connection()
        return {
            "status": "connected",
            "database": result["database"],
            "message": "Neo4j connection successful",
        }
    except (RuntimeError, Neo4jError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Neo4j database is unavailable",
        ) from exc
