import argparse
import csv
import json
import os
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

from agents.repository_agent.parsers.source_discovery import (
    discover_source_files,
    to_windows_long_path,
)

from agents.repository_agent.parsers.module_identity import (
    get_module_identity,
)


MODEL_NAME = "microsoft/graphcodebert-base"
MAX_LENGTH = 512
STRIDE = 64
EMBEDDING_DIM = 768

LANGUAGES = {"java", "python", "javascript", "typescript"}


def mean_pool_chunks(source, tokenizer, model, device):
    """Generate a normalized 768-dimensional source embedding."""

    tokens = tokenizer.tokenize(source)

    if not tokens:
        raise ValueError("Source contains no tokens.")

    token_ids = tokenizer.convert_tokens_to_ids(tokens)

    cls_id = tokenizer.cls_token_id
    sep_id = tokenizer.sep_token_id
    pad_id = tokenizer.pad_token_id

    if None in (cls_id, sep_id, pad_id):
        raise ValueError("Tokenizer special-token IDs are unavailable.")

    chunk_length = MAX_LENGTH - 2
    step = chunk_length - STRIDE

    if step <= 0:
        raise ValueError("Invalid chunk overlap.")

    chunk_vectors = []

    model.eval()

    with torch.inference_mode():
        for start in range(0, len(token_ids), step):
            content_ids = token_ids[start : start + chunk_length]

            if not content_ids:
                break

            sequence = [cls_id] + content_ids + [sep_id]

            actual_length = len(sequence)
            padding_length = MAX_LENGTH - actual_length

            padded_ids = sequence + [pad_id] * padding_length

            attention_values = [1] * actual_length + [0] * padding_length

            special_values = [1] + [0] * len(content_ids) + [1] + [1] * padding_length

            input_ids = torch.tensor(
                [padded_ids],
                dtype=torch.long,
                device=device,
            )

            attention_mask = torch.tensor(
                [attention_values],
                dtype=torch.long,
                device=device,
            )

            special_mask = torch.tensor(
                [special_values],
                dtype=torch.long,
                device=device,
            )

            outputs = model(
                input_ids=input_ids,
                attention_mask=attention_mask,
            )

            content_mask = (
                (attention_mask * (1 - special_mask))
                .unsqueeze(-1)
                .to(outputs.last_hidden_state.dtype)
            )

            counts = content_mask.sum(dim=1).clamp(min=1)

            vector = (outputs.last_hidden_state * content_mask).sum(dim=1) / counts

            chunk_vectors.append(vector.squeeze(0).cpu())

            del (
                outputs,
                input_ids,
                attention_mask,
                special_mask,
                content_mask,
                counts,
                vector,
            )

            if start + chunk_length >= len(token_ids):
                break

    if not chunk_vectors:
        raise ValueError("No chunk embeddings generated.")

    embedding = torch.stack(chunk_vectors).mean(dim=0).numpy()

    norm = np.linalg.norm(embedding)

    if norm > 0:
        embedding = embedding / norm

    if embedding.shape != (EMBEDDING_DIM,):
        raise ValueError(f"Invalid embedding shape: {embedding.shape}")

    if not np.isfinite(embedding).all():
        raise ValueError("Embedding contains non-finite values.")

    return embedding.astype(np.float32), len(token_ids), len(chunk_vectors)


def save_checkpoint(
    checkpoint_path,
    embeddings,
    metadata,
    empty_files,
    failed_files,
    completed_paths,
):
    """Atomically save resumable extraction progress."""

    temp_path = checkpoint_path.with_name(checkpoint_path.name + ".tmp")

    with temp_path.open("wb") as file:
        np.savez_compressed(
            file,
            embeddings=(
                np.stack(embeddings)
                if embeddings
                else np.empty((0, EMBEDDING_DIM), dtype=np.float32)
            ),
            metadata_json=json.dumps(metadata),
            empty_files_json=json.dumps(empty_files),
            failed_files_json=json.dumps(failed_files),
            completed_paths_json=json.dumps(sorted(completed_paths)),
        )

    os.replace(temp_path, checkpoint_path)


def load_checkpoint(checkpoint_path):

    if not checkpoint_path.exists():
        return [], [], [], [], set()

    with np.load(checkpoint_path, allow_pickle=False) as data:
        embeddings = [vector.copy() for vector in data["embeddings"]]

        metadata = json.loads(str(data["metadata_json"].item()))

        empty_files = json.loads(str(data["empty_files_json"].item()))

        failed_files = json.loads(str(data["failed_files_json"].item()))

        completed_paths = set(json.loads(str(data["completed_paths_json"].item())))

    return (
        embeddings,
        metadata,
        empty_files,
        failed_files,
        completed_paths,
    )


def write_csv(path, rows, fields):

    with path.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fields,
            extrasaction="ignore",
        )

        writer.writeheader()
        writer.writerows(rows)


def process_repository(repo_path, repo_id, output_root):

    repo_path = Path(repo_path).resolve()
    output_dir = Path(output_root).resolve() / repo_id

    if not repo_path.is_dir():
        raise SystemExit(f"Repository not found: {repo_path}")

    output_dir.mkdir(parents=True, exist_ok=True)

    checkpoint_path = output_dir / "extraction_checkpoint.npz"

    final_file = output_dir / "file_embeddings.npy"

    if final_file.exists() and not checkpoint_path.exists():
        raise SystemExit(
            f"Existing output found at {output_dir}. Refusing to overwrite it."
        )

    print(f"\nRepository: {repo_id}")

    records = discover_source_files(
        repository_path=str(repo_path),
        include_tests=False,
    )

    # Preserve empty files for module identity discovery.
    production_records = [
        record
        for record in records
        if record["source_type"] == "production_candidate"
        and record["language"] in LANGUAGES
    ]

    modules = {}

    files_to_process = []
    discovered_empty_files = []

    for record in production_records:
        relative_path = record["file_path"]
        file_path = repo_path / relative_path

        try:
            content = file_path.read_text(
                encoding="utf-8",
                errors="replace",
            )

        except OSError as exc:
            print(f"[READ WARNING] {relative_path}: {exc}")
            continue

        identity = get_module_identity(
            repo_path,
            file_path,
            record["language"],
            content,
        )

        if identity is None:
            continue

        module_id = identity["module_id"]

        if module_id not in modules:
            modules[module_id] = {
                "repository": repo_id,
                "module_id": module_id,
                "module_path": identity["module_path"],
                "language": identity["language"],
                "discovered_file_count": 0,
                "embedded_file_count": 0,
                "empty_file_count": 0,
                "failed_file_count": 0,
            }

        modules[module_id]["discovered_file_count"] += 1

        if not content.strip():
            modules[module_id]["empty_file_count"] += 1

            discovered_empty_files.append(
                {
                    "file_path": relative_path,
                    "module_id": module_id,
                }
            )

            continue

        files_to_process.append(
            {
                "file_path": file_path,
                "relative_path": relative_path,
                "content": content,
                "identity": identity,
            }
        )

    embeddings, metadata, empty_files, failed_files, completed = load_checkpoint(
        checkpoint_path
    )

    # Merge discovered empty files with checkpoint records.
    empty_file_map = {item["file_path"]: item for item in empty_files}

    for item in discovered_empty_files:
        empty_file_map[item["file_path"]] = item

    empty_files = list(empty_file_map.values())

    # Restore successful module counts from the checkpoint.
    for item in metadata:
        modules[item["module_id"]]["embedded_file_count"] += 1

    for item in failed_files:
        if item["module_id"] in modules:
            modules[item["module_id"]]["failed_file_count"] += 1

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    print("Production source files:", len(production_records))
    print("Modules discovered:", len(modules))
    print("Non-empty files:", len(files_to_process))
    print("Already completed:", len(completed))
    print("Device:", device)

    print("Loading GraphCodeBERT...")

    tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)

    model = AutoModel.from_pretrained(MODEL_NAME).to(device)

    model.eval()

    start_time = time.time()

    pending = [
        item for item in files_to_process if item["relative_path"] not in completed
    ]

    for index, item in enumerate(pending, start=1):
        relative_path = item["relative_path"]
        identity = item["identity"]

        try:
            with open(
                to_windows_long_path(item["file_path"]),
                "r",
                encoding="utf-8",
                errors="replace",
            ) as file:
                source = file.read()

            if not source.strip():
                empty_files.append(
                    {
                        "file_path": relative_path,
                        "module_id": identity["module_id"],
                    }
                )

                modules[identity["module_id"]]["empty_file_count"] += 1

                completed.add(relative_path)

                continue

            vector, token_count, chunk_count = mean_pool_chunks(
                source,
                tokenizer,
                model,
                device,
            )

            embedding_index = len(embeddings)

            embeddings.append(vector)

            metadata.append(
                {
                    "embedding_index": embedding_index,
                    "repository": repo_id,
                    "file_path": relative_path,
                    "language": identity["language"],
                    "module_id": identity["module_id"],
                    "module_path": identity["module_path"],
                    "token_count": token_count,
                    "chunk_count": chunk_count,
                    "model_name": MODEL_NAME,
                }
            )

            modules[identity["module_id"]]["embedded_file_count"] += 1

            completed.add(relative_path)

            print(f"[{index}/{len(pending)}] Embedded: {relative_path}")

        except Exception as exc:
            failed_files.append(
                {
                    "file_path": relative_path,
                    "module_id": identity["module_id"],
                    "error": str(exc),
                }
            )

            modules[identity["module_id"]]["failed_file_count"] += 1

            print(f"[FAILED] {relative_path}: {exc}")

        # Save progress after every five attempted files.
        if index % 5 == 0:
            save_checkpoint(
                checkpoint_path,
                embeddings,
                metadata,
                empty_files,
                failed_files,
                completed,
            )

    save_checkpoint(
        checkpoint_path,
        embeddings,
        metadata,
        empty_files,
        failed_files,
        completed,
    )

    # Aggregate file embeddings by the exact Structural V2 module ID.
    module_vectors = defaultdict(list)

    for vector, item in zip(embeddings, metadata):
        module_vectors[item["module_id"]].append(vector)

    module_embeddings = []
    module_metadata = []

    for module_id in sorted(modules):
        module = modules[module_id]
        vectors = module_vectors.get(module_id, [])

        semantic_available = bool(vectors)

        embedding_index = ""

        if semantic_available:
            aggregated = np.mean(
                np.stack(vectors),
                axis=0,
            )

            norm = np.linalg.norm(aggregated)

            if norm > 0:
                aggregated = aggregated / norm

            embedding_index = len(module_embeddings)

            module_embeddings.append(aggregated.astype(np.float32))

        module_metadata.append(
            {
                **module,
                "semantic_available": semantic_available,
                "semantic_embedding_index": embedding_index,
                "semantic_file_coverage": (
                    len(vectors) / module["discovered_file_count"]
                    if module["discovered_file_count"]
                    else 0
                ),
                "model_name": MODEL_NAME,
            }
        )

    # Save final file embeddings.
    file_array = (
        np.stack(embeddings)
        if embeddings
        else np.empty((0, EMBEDDING_DIM), dtype=np.float32)
    )

    np.save(final_file, file_array)

    write_csv(
        output_dir / "file_metadata.csv",
        metadata,
        [
            "embedding_index",
            "repository",
            "file_path",
            "language",
            "module_id",
            "module_path",
            "token_count",
            "chunk_count",
            "model_name",
        ],
    )

    # Save module embeddings only for modules with usable embeddings.
    module_array = (
        np.stack(module_embeddings)
        if module_embeddings
        else np.empty((0, EMBEDDING_DIM), dtype=np.float32)
    )

    np.save(
        output_dir / "module_embeddings.npy",
        module_array,
    )

    write_csv(
        output_dir / "module_metadata.csv",
        module_metadata,
        list(module_metadata[0].keys()),
    )

    write_csv(
        output_dir / "empty_files.csv",
        empty_files,
        ["file_path", "module_id"],
    )

    write_csv(
        output_dir / "failed_files.csv",
        failed_files,
        ["file_path", "module_id", "error"],
    )

    language_coverage = defaultdict(
        lambda: {
            "modules": 0,
            "embedded_modules": 0,
            "files": 0,
            "embedded_files": 0,
            "empty_files": 0,
            "failed_files": 0,
        }
    )

    for module in module_metadata:
        language = module["language"]
        report = language_coverage[language]

        report["modules"] += 1

        report["embedded_modules"] += int(module["semantic_available"])

        report["files"] += module["discovered_file_count"]
        report["embedded_files"] += module["embedded_file_count"]
        report["empty_files"] += module["empty_file_count"]
        report["failed_files"] += module["failed_file_count"]

    report = {
        "repository": repo_id,
        "model_name": MODEL_NAME,
        "embedding_dimension": EMBEDDING_DIM,
        "device": str(device),
        "production_files": len(production_records),
        "modules": len(modules),
        "files_embedded": len(embeddings),
        "modules_with_embeddings": len(module_embeddings),
        "empty_files": len(empty_files),
        "failed_files": len(failed_files),
        "language_coverage": dict(language_coverage),
        "elapsed_seconds": round(time.time() - start_time, 2),
    }

    with (output_dir / "coverage_report.json").open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(report, file, indent=4)

    print("\n--- SEMANTIC V2 SUMMARY ---")
    print(json.dumps(report, indent=2))

    print("\nOutput:", output_dir)


def main():

    parser = argparse.ArgumentParser(
        description="Multilingual GraphCodeBERT Semantic Encoder V2"
    )

    parser.add_argument("--repo", required=True)
    parser.add_argument("--repo-id", required=True)

    parser.add_argument(
        "--output-root",
        default="data/processed/semantic_v2",
    )

    args = parser.parse_args()

    process_repository(
        args.repo,
        args.repo_id,
        args.output_root,
    )


if __name__ == "__main__":
    main()
