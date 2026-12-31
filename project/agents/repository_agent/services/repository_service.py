from uuid import uuid4
from urllib.parse import urlparse

from agents.repository_agent.schemas.repository_schema import (
    RepositoryCreateRequest,
    RepositoryRegistrationResponse,
)

from agents.repository_agent.services.uskg_graph_builder import (
    create_repository_node,
    list_repository_nodes,
    get_repository_node,
    update_repository_node_status,
    update_repository_node_analysis_metadata,
)

from agents.repository_agent.acquisition.repository_loader import (
    clone_repository,
)


PROVIDER_HOSTS = {
    "GitHub": {"github.com"},
    "GitLab": {"gitlab.com"},
    "Bitbucket": {"bitbucket.org"},
    "Azure DevOps": {"dev.azure.com"},
}


def list_repositories() -> list[RepositoryRegistrationResponse]:
    """Retrieve registered repositories from Neo4j."""

    repositories = list_repository_nodes()

    return [RepositoryRegistrationResponse(**repository) for repository in repositories]


def get_registered_repository(
    repository_id: str,
) -> RepositoryRegistrationResponse:
    """Retrieve one registered repository from Neo4j."""

    repository = get_repository_node(repository_id)

    if repository is None:
        raise LookupError("Registered repository not found.")

    return RepositoryRegistrationResponse(**repository)


def register_repository(
    request: RepositoryCreateRequest,
) -> RepositoryRegistrationResponse:
    """Register a repository in Neo4j."""

    parsed = urlparse(request.url)
    host = (parsed.hostname or "").lower().rstrip(".")

    if host not in PROVIDER_HOSTS.get(request.provider, set()):
        raise ValueError("Repository URL does not match the selected provider.")

    # Check duplicate repository URL and branch.
    existing_repositories = list_repository_nodes()

    duplicate = any(
        item["url"].rstrip("/").lower() == request.url.rstrip("/").lower()
        and item["branch"] == request.branch
        for item in existing_repositories
    )

    if duplicate:
        raise ValueError("This repository and branch are already registered.")

    repository_data = {
        "id": str(uuid4()),
        "name": request.name,
        "url": request.url,
        "provider": request.provider,
        "branch": request.branch,
        "status": "Registered",
    }

    create_repository_node(repository_data)

    saved_repository = get_repository_node(repository_data["id"])

    if saved_repository is None:
        raise RuntimeError("Repository was not found after Neo4j persistence.")

    return RepositoryRegistrationResponse(**saved_repository)


def clone_registered_repository(repository_id: str) -> dict:
    """Clone a registered repository and update its Neo4j status."""

    repository = get_repository_node(repository_id)

    if repository is None:
        raise LookupError("Registered repository not found.")

    current_status = repository["status"]

    if current_status in {
        "Cloned",
        "Analyzing",
        "Analysis Complete",
    }:
        raise ValueError(
            f"Repository cannot be cloned again while status is {current_status}."
        )

    if current_status == "Cloning":
        raise ValueError("Repository is already being cloned.")

    update_repository_status(repository_id, "Cloning")

    try:
        result = clone_repository(
            repository["url"],
            repository_id,
            repository["branch"],
        )

    except Exception:
        update_repository_status(repository_id, "Failed")
        raise

    update_repository_status(repository_id, "Cloned")

    return result


def update_repository_status(
    repository_id: str,
    new_status: str,
) -> None:
    """Update repository status in Neo4j."""

    allowed_statuses = {
        "Registered",
        "Cloning",
        "Cloned",
        "Analyzing",
        "Analysis Complete",
        "Failed",
    }

    if new_status not in allowed_statuses:
        raise ValueError("Invalid repository status.")

    updated = update_repository_node_status(
        repository_id,
        new_status,
    )

    if not updated:
        raise LookupError("Registered repository not found.")


def update_repository_analysis_metadata(
    repository_id: str,
    language: str | None,
    technology: str | None,
) -> None:
    """Persist detected language and technology and mark analysis complete."""

    updated = update_repository_node_analysis_metadata(
        repository_id=repository_id,
        language=language,
        technology=technology,
    )

    if not updated:
        raise LookupError("Registered repository not found.")
