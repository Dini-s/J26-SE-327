import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
import httpx

from fastapi import APIRouter, HTTPException, status

from agents.repository_agent.schemas.repository_schema import (
    RepositoryCreateRequest,
    RepositoryRegistrationResponse,
)
from agents.repository_agent.services.repository_service import (
    list_repositories,
    register_repository,
    clone_registered_repository,
    update_repository_status,
    update_repository_analysis_metadata,
)
from agents.repository_agent.services.analysis_service import (
    analyze_registered_repository,
)

from agents.repository_agent.services.uskg_graph_builder import (
    create_analysis_run,
    create_package_metric_snapshots,
    create_hrim_prediction_nodes,
    persist_class_structure,
    persist_evolution_data,
    persist_architecture_identification,
    get_architecture_identification,
)

from agents.repository_agent.services.historical_comparison_service import (
    compare_package_snapshots,
    get_repository_analysis_history,
)

from agents.repository_agent.services.evolution_service import (
    get_evolution_summary,
    get_file_evolution,
)
from agents.repository_agent.hrim.inference_service import (
    predict_package_proxy_scores,
)
from agents.repository_agent.hrim.multimodal_inference_service import (
    predict_multimodal_proxy_scores,
)
from agents.repository_agent.services.recommendation_service import (
    get_package_recommendations,
)


router = APIRouter()
# router = APIRouter(prefix="/api/ai", tags=["AI recommendations"])
PROJECT_ROOT = Path(__file__).resolve().parents[3]
SEMANTIC_DIR = PROJECT_ROOT / "data" / "processed" / "semantic"
ANALYSIS_CACHE_DIR = PROJECT_ROOT / "data" / "analysis_cache"


def _cache_path(repository_id: str) -> Path:
    # IDs are validated by the analysis service before any analysis runs.
    if not repository_id or any(
        char not in "0123456789abcdef-" for char in repository_id.lower()
    ):
        raise HTTPException(status_code=400, detail="Invalid repository ID.")
    return ANALYSIS_CACHE_DIR / f"{repository_id}.json"


def _read_analysis_cache(repository_id: str) -> dict | None:
    path = _cache_path(repository_id)
    if not path.is_file():
        return None
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        result = cached.get("result")
        if isinstance(result, dict) and result.get("repository_id") == repository_id:
            result["cache"] = {
                "hit": True,
                "analyzed_at": cached.get("analyzed_at"),
                "source": "backend_json_cache",
            }
            return result
    except (OSError, json.JSONDecodeError, AttributeError):
        # Ignore a malformed cache and rebuild it with a fresh analysis.
        return None
    return None


def _write_analysis_cache(repository_id: str, result: dict) -> str:
    ANALYSIS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    analyzed_at = datetime.now(timezone.utc).isoformat()
    cache_payload = {
        "repository_id": repository_id,
        "analyzed_at": analyzed_at,
        "result": result,
    }
    destination = _cache_path(repository_id)
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(cache_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(destination)
    return analyzed_at


def _normalize_repository_key(value: str) -> str:
    """Normalize a repository name or URL slug for exact matching."""
    slug = value.strip().lower()
    slug = re.sub(r"\.git$", "", slug)
    slug = re.sub(r"[^a-z0-9]", "", slug)
    slug = re.sub(r"^r\d+", "", slug)
    return slug


def _find_semantic_csv(repository: dict) -> Path | None:
    """Find precomputed embeddings only when the repository key matches."""
    url_path = urlparse(repository["url"]).path.rstrip("/")
    url_slug = url_path.split("/")[-1] if url_path else ""

    possible_keys = {
        _normalize_repository_key(repository["name"]),
        _normalize_repository_key(url_slug),
    }
    possible_keys.discard("")

    if not SEMANTIC_DIR.is_dir():
        return None

    for csv_path in SEMANTIC_DIR.glob("*_aligned_semantic_features.csv"):
        dataset_key = csv_path.name.removesuffix("_aligned_semantic_features.csv")
        normalized_dataset_key = _normalize_repository_key(dataset_key)

        if normalized_dataset_key in possible_keys:
            return csv_path

    return None


def _csv_has_data_rows(path: Path, required_columns: set[str] | None = None) -> bool:
    """Return True only when a CSV has a header and at least one data row."""
    if not path.is_file():
        return False

    try:
        with path.open("r", newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)
            headers = set(reader.fieldnames or [])
            if not headers:
                return False
            if required_columns and not required_columns.issubset(headers):
                return False
            return next(reader, None) is not None
    except (OSError, UnicodeDecodeError, csv.Error):
        return False


@router.get("", response_model=list[RepositoryRegistrationResponse])
def get_repositories():
    return list_repositories()


@router.post(
    "",
    response_model=RepositoryRegistrationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_repository(request: RepositoryCreateRequest):
    try:
        return register_repository(request)
    except ValueError as exc:
        message = str(exc)
        status_code = (
            status.HTTP_409_CONFLICT
            if "already registered" in message
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(
            status_code=status_code,
            detail=message,
        ) from exc


@router.post("/{repository_id}/clone")
def clone_repository_endpoint(repository_id: str):
    try:
        return clone_registered_repository(repository_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{repository_id}/evolution/summary")
def get_repository_evolution_summary(repository_id: str):
    """Return repository-wide Git evolution metrics."""
    try:
        if not any(item.id == repository_id for item in list_repositories()):
            raise HTTPException(
                status_code=404, detail="Registered repository not found."
            )
        return get_evolution_summary(repository_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{repository_id}/evolution/files")
def get_repository_file_evolution(repository_id: str, limit: int = 500):
    """Return per-file evolution metrics; limit defaults to 500 rows."""
    try:
        if not any(item.id == repository_id for item in list_repositories()):
            raise HTTPException(
                status_code=404, detail="Registered repository not found."
            )
        return get_file_evolution(repository_id, limit=limit)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{repository_id}/architecture-identification")
def get_repository_architecture_identification(repository_id: str):
    """Retrieve architecture styles and supporting evidence from the latest USKG run."""

    registered_repository = next(
        (item for item in list_repositories() if item.id == repository_id),
        None,
    )

    if registered_repository is None:
        raise HTTPException(
            status_code=404,
            detail="Registered repository not found.",
        )

    try:
        return get_architecture_identification(repository_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{repository_id}/analysis/latest")
def get_latest_repository_analysis(repository_id: str):
    """Retrieve the latest saved analysis without running a new analysis."""

    registered_repository = next(
        (item for item in list_repositories() if item.id == repository_id),
        None,
    )

    if registered_repository is None:
        raise HTTPException(
            status_code=404,
            detail="Registered repository not found.",
        )

    cached_result = _read_analysis_cache(repository_id)

    if cached_result is None:
        raise HTTPException(
            status_code=404,
            detail="No saved analysis found. Run an analysis first.",
        )

    cached_result["cache"]["source"] = "saved_analysis_cache"
    return cached_result


@router.post("/{repository_id}/analyze")
def analyze_repository_endpoint(repository_id: str, force: bool = False):
    """Return cached analysis by default; use ?force=true to rerun analysis."""
    try:
        # Ensure this ID belongs to a registered repository before serving cache.
        registered_repository = next(
            (
                item.model_dump(mode="json")
                for item in list_repositories()
                if item.id == repository_id
            ),
            None,
        )
        if registered_repository is None:
            raise HTTPException(
                status_code=404, detail="Registered repository not found."
            )

        if not force:
            cached_result = _read_analysis_cache(repository_id)
            if cached_result is not None:
                # Backfill repository metadata from older cached analyses too.
                update_repository_analysis_metadata(
                    repository_id=repository_id,
                    language=cached_result.get("language"),
                    technology=cached_result.get("technology"),
                )
                return cached_result

        result = analyze_registered_repository(repository_id)

        repository_path = PROJECT_ROOT / "data" / "user_repositories" / repository_id
        architecture_csv = (
            PROJECT_ROOT / "data" / "architecture" / f"{repository_id}_architecture.csv"
        )
        dependencies_csv = (
            PROJECT_ROOT / "data" / "dependencies" / f"{repository_id}_dependencies.csv"
        )

        # Structural HRIM baseline.
        # This trained model expects the legacy package-level architecture
        # feature schema. V2 module-level metrics are not silently substituted.
        structural_columns = {
            "package_path",
            "java_files",
            "fan_in",
            "fan_out",
            "total_coupling",
            "instability",
        }

        if _csv_has_data_rows(architecture_csv, structural_columns):
            try:
                structural_predictions = predict_package_proxy_scores(
                    repository_id=repository_id,
                    architecture_csv=architecture_csv,
                    repo_path=repository_path,
                )
                result["proxy_predictions"] = structural_predictions
                result["proxy_prediction_status"] = "completed"
                result["proxy_prediction_reason"] = None
            except (ValueError, FileNotFoundError, KeyError) as exc:
                result["proxy_predictions"] = []
                result["proxy_prediction_status"] = "unavailable"
                result["proxy_prediction_reason"] = str(exc)
        else:
            result["proxy_predictions"] = []
            result["proxy_prediction_status"] = "unavailable"
            result["proxy_prediction_reason"] = (
                "The structural baseline requires a non-empty legacy "
                "package-level architecture CSV with the expected feature "
                "columns. The current V2 architecture output is not assumed "
                "to be schema-compatible."
            )

        # Multimodal HRIM: run only when matching precomputed embeddings exist.
        semantic_csv = (
            _find_semantic_csv(registered_repository) if registered_repository else None
        )

        multimodal_required_columns = {
            "package_path",
            "java_files",
            "fan_in",
            "fan_out",
            "total_coupling",
            "instability",
        }

        if semantic_csv is None:
            result["multimodal_proxy_predictions"] = {
                "status": "unavailable",
                "model_type": "exploratory_multimodal_hrim",
                "reason": (
                    "No matching precomputed semantic feature CSV was found. "
                    "Generate and validate GraphCodeBERT embeddings for this "
                    "repository before using multimodal HRIM."
                ),
            }
        elif not _csv_has_data_rows(architecture_csv, multimodal_required_columns):
            result["multimodal_proxy_predictions"] = {
                "status": "unavailable",
                "model_type": "exploratory_multimodal_hrim",
                "reason": (
                    "A non-empty package-level architecture CSV with the "
                    "expected structural columns is required. V2 metrics are "
                    "not automatically compatible with this exploratory model."
                ),
            }
        elif not _csv_has_data_rows(dependencies_csv):
            result["multimodal_proxy_predictions"] = {
                "status": "unavailable",
                "model_type": "exploratory_multimodal_hrim",
                "reason": "The required dependency CSV is missing or has no data rows.",
            }
        else:
            try:
                predictions = predict_multimodal_proxy_scores(
                    repository_id=repository_id,
                    architecture_csv=architecture_csv,
                    dependencies_csv=dependencies_csv,
                    semantic_csv=semantic_csv,
                    repo_path=repository_path,
                )
                result["multimodal_proxy_predictions"] = {
                    "status": "exploratory",
                    "model_type": "exploratory_multimodal_hrim",
                    "feature_dimensions": 787,
                    "temporal_alignment_verified": False,
                    "predictions": predictions,
                    "caveat": (
                        "Predictions use a proxy target and are exploratory. "
                        "Historical feature-to-label alignment has not been "
                        "verified."
                    ),
                }
            except (ValueError, FileNotFoundError, KeyError) as exc:
                result["multimodal_proxy_predictions"] = {
                    "status": "unavailable",
                    "model_type": "exploratory_multimodal_hrim",
                    "reason": str(exc),
                }

        # Persist analysis history in USKG.
        uskg_result = create_analysis_run(repository_id, result)

        # Persist detected architecture styles and their supporting evidence.
        architecture_identification_result = persist_architecture_identification(
            repository_id=repository_id,
            run_id=result["run_id"],
            identification=result.get("architecture_identification", {}),
        )

        evolution_persistence_result = persist_evolution_data(
            repository_id=repository_id,
            run_id=result["run_id"],
            evolution_summary=result.get("evolution_summary", {}),
            file_evolution=result.get("file_evolution", []),
        )

        class_graph_result = persist_class_structure(
            repository_id=repository_id,
            run_id=result["run_id"],
            class_structure=result.get("class_structure_analysis", {}),
            class_dependencies=result.get("class_dependency_analysis", {}),
        )

        snapshot_result = create_package_metric_snapshots(
            repository_id=repository_id,
            run_id=result["run_id"],
            metric_rows=result["architecture_v2"]["metrics"],
        )

        # Persist structural HRIM predictions.
        structural_prediction_result = create_hrim_prediction_nodes(
            repository_id=repository_id,
            run_id=result["run_id"],
            predictions=result.get("proxy_predictions", []),
            model_type="structural_baseline_hrim",
        )

        # Persist multimodal HRIM predictions when available.
        multimodal_result = result.get("multimodal_proxy_predictions", {})

        multimodal_prediction_result = {
            "predictions": 0,
            "unmatched_packages": 0,
        }

        if multimodal_result.get("status") == "exploratory":
            multimodal_prediction_result = create_hrim_prediction_nodes(
                repository_id=repository_id,
                run_id=result["run_id"],
                predictions=multimodal_result.get("predictions", []),
                model_type=multimodal_result.get(
                    "model_type",
                    "exploratory_multimodal_hrim",
                ),
                feature_dimensions=multimodal_result.get("feature_dimensions"),
                temporal_alignment_verified=multimodal_result.get(
                    "temporal_alignment_verified",
                    False,
                ),
            )

        result["uskg_persistence"] = {
            "analysis_run": uskg_result,
            "package_snapshots": snapshot_result,
            "class_graph": class_graph_result,
            "structural_predictions": structural_prediction_result,
            "multimodal_predictions": multimodal_prediction_result,
            "evolution": evolution_persistence_result,
            "architecture_identification": architecture_identification_result,
        }

        # Persist detected metadata on the Repository node so the list endpoint
        # can return it without loading each repository's analysis cache.
        update_repository_analysis_metadata(
            repository_id=repository_id,
            language=result.get("language"),
            technology=result.get("technology"),
        )
        analyzed_at = _write_analysis_cache(repository_id, result)

        result["cache"] = {
            "hit": False,
            "analyzed_at": analyzed_at,
            "source": "fresh_analysis",
        }
        return result

    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{repository_id}/packages/{package_path:path}/recommendations")
def get_repository_package_recommendations(
    repository_id: str,
    package_path: str,
):
    try:
        return get_package_recommendations(
            repository_id=repository_id,
            package_path=package_path,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc


@router.get("/{repository_id}/analysis/history")
def get_repository_analysis_history_endpoint(repository_id: str):
    try:
        if not any(item.id == repository_id for item in list_repositories()):
            raise HTTPException(
                status_code=404,
                detail="Registered repository not found.",
            )

        return get_repository_analysis_history(repository_id)

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{repository_id}/compare")
def compare_repository_analysis_runs(
    repository_id: str,
    previous_run_id: str,
    current_run_id: str,
):
    try:
        return compare_package_snapshots(
            repository_id=repository_id,
            previous_run_id=previous_run_id,
            current_run_id=current_run_id,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except RuntimeError as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc


"""
@router.post("/{repository_id}/llama-recommendations")
async def create_package_llama_recommendations(
    repository_id: str,
    package_path: str,
):
    # Retrieve package-level prediction and SHAP evidence.
    try:
        evidence = get_package_recommendations(
            repository_id=repository_id,
            package_path=package_path,
        )

        if evidence.get("status") == "not_found":
            raise HTTPException(
                status_code=404,
                detail=evidence.get(
                    "message", "No SHAP evidence found for this package."
                ),
            )

        # Generate natural-language recommendations from that evidence.
        return await generate_recommendations(evidence)

    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail="The local Llama service could not be reached.",
        ) from exc
"""
