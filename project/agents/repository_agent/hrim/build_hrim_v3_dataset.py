import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
PROCESSED = ROOT / "data/processed"
KEYS = ["repository", "module_id"]
EMBEDDING_DIM = 768

V2_FILE = PROCESSED / "hrim_v2/hrim_v2_multimodal_features.csv"

STRUCTURAL_FILE = ROOT / "data/structural_v3_r13/R13_pandas_structure_v2.csv"
DEPENDENCY_FILE = PROCESSED / "dependency_graph_features_v3_r13.csv"
EVOLUTION_FILE = PROCESSED / "evolution_v3_r13/evolution_features_scope_update.csv"

SEMANTIC_DIR = PROCESSED / "semantic_v3_r13/R13_pandas"

OUTPUT_DIR = PROCESSED / "hrim_v3"


def validate_keys(df, name):
    if df[KEYS].isna().any().any():
        raise ValueError(f"{name}: missing module identity")

    if df.duplicated(KEYS).any():
        raise ValueError(f"{name}: duplicate module identity")

    return set(map(tuple, df[KEYS].to_numpy()))


def merge_modality(base, other, name, columns):
    base_keys = validate_keys(base, "Base")
    other_keys = validate_keys(other, name)

    if base_keys != other_keys:
        raise ValueError(f"{name}: module alignment mismatch")

    return base.merge(
        other[KEYS + columns],
        on=KEYS,
        how="left",
        validate="one_to_one",
    )


def load_r13_semantic():
    metadata = pd.read_csv(SEMANTIC_DIR / "module_metadata.csv")
    embeddings = np.load(SEMANTIC_DIR / "module_embeddings.npy")

    if embeddings.shape != (51, EMBEDDING_DIM):
        if embeddings.ndim != 2 or embeddings.shape[1] != EMBEDDING_DIM:
            raise ValueError(f"Invalid semantic embedding shape: {embeddings.shape}")

    available_text = metadata["semantic_available"].astype(str).str.lower()
    if not available_text.isin(["true", "false", "1", "0"]).all():
        raise ValueError("Unexpected semantic_available values")

    available = available_text.isin(["true", "1"])

    indices = pd.to_numeric(
        metadata["semantic_embedding_index"], errors="coerce"
    )

    valid_indices = indices[available]

    if valid_indices.isna().any():
        raise ValueError("Available semantic module has no embedding index")

    valid_indices = valid_indices.astype(int)

    if valid_indices.duplicated().any():
        raise ValueError("Duplicate semantic embedding indexes")

    if ((valid_indices < 0) | (valid_indices >= len(embeddings))).any():
        raise ValueError("Semantic embedding index out of range")

    if len(valid_indices) != len(embeddings):
        raise ValueError("Embedding count does not match available modules")

    if not np.isfinite(embeddings).all():
        raise ValueError("Non-finite semantic embedding values")

    columns = [f"semantic_{i:03d}" for i in range(EMBEDDING_DIM)]

    vectors = np.full(
        (len(metadata), EMBEDDING_DIM),
        np.nan,
        dtype=np.float32,
    )

    for position in range(len(metadata)):
        if available.iloc[position]:
            vectors[position] = embeddings[int(indices.iloc[position])]

    vector_df = pd.DataFrame(vectors, columns=columns)

    metadata = pd.concat(
        [metadata.reset_index(drop=True), vector_df],
        axis=1,
    )

    metadata["semantic_available"] = available.to_numpy()

    return metadata


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("Loading existing HRIM V2...")
    v2 = pd.read_csv(V2_FILE)

    validate_keys(v2, "V2")
    expected_columns = v2.columns.tolist()

    print("Loading R13 structural features...")
    structural = pd.read_csv(STRUCTURAL_FILE)
    validate_keys(structural, "R13 structural")

    print("Loading R13 dependency graph features...")
    dependency = pd.read_csv(DEPENDENCY_FILE)

    dependency_columns = [
        c for c in dependency.columns
        if c not in KEYS + ["module_path", "language"]
    ]

    print("Loading R13 evolution features...")
    evolution = pd.read_csv(EVOLUTION_FILE)

    evolution_columns = [
        c for c in evolution.columns
        if c not in KEYS + ["module_path", "language"]
    ]

    print("Loading R13 semantic features...")
    semantic = load_r13_semantic()

    semantic_columns = [
        c for c in semantic.columns
        if c not in KEYS + ["module_path", "language"]
    ]

    print("Merging R13 modalities...")
    r13 = merge_modality(
        structural, dependency, "R13 dependency", dependency_columns
    )
    r13 = merge_modality(
        r13, evolution, "R13 evolution", evolution_columns
    )
    r13 = merge_modality(
        r13, semantic, "R13 semantic", semantic_columns
    )

    if set(r13.columns) != set(expected_columns):
        missing = set(expected_columns) - set(r13.columns)
        extra = set(r13.columns) - set(expected_columns)
        raise ValueError(
            f"V2/R13 schema mismatch. Missing={sorted(missing)}, "
            f"Extra={sorted(extra)}"
        )

    r13 = r13[expected_columns]

    overlap = set(map(tuple, v2[KEYS].to_numpy())) & set(
        map(tuple, r13[KEYS].to_numpy())
    )

    if overlap:
        raise ValueError(f"V2/R13 identity overlap: {len(overlap)}")

    combined = pd.concat([v2, r13], ignore_index=True)

    if len(combined) != len(v2) + len(r13):
        raise ValueError("Unexpected combined row count")

    validate_keys(combined, "Combined V3")

    semantic_columns = [f"semantic_{i:03d}" for i in range(EMBEDDING_DIM)]
    available = combined["semantic_available"].astype(bool)

    if combined.loc[available, semantic_columns].isna().any().any():
        raise ValueError("Available semantic vectors contain missing values")

    if combined.loc[~available, semantic_columns].notna().any().any():
        raise ValueError("Unavailable semantic modules contain embeddings")

    output_file = OUTPUT_DIR / "hrim_v3_multimodal_features.csv"
    combined.to_csv(output_file, index=False)

    report = {
        "dataset": "HRIM V3 Multimodal Feature Dataset",
        "source_v2_modules": int(len(v2)),
        "added_r13_modules": int(len(r13)),
        "total_modules": int(len(combined)),
        "total_features": int(len(combined.columns)),
        "repositories": sorted(combined["repository"].unique().tolist()),
        "semantic_dimensions": EMBEDDING_DIM,
        "semantic_available_modules": int(available.sum()),
        "semantic_unavailable_modules": int((~available).sum()),
        "duplicate_module_keys": int(combined.duplicated(KEYS).sum()),
        "labels_included": False,
        "v2_source_preserved": True,
        "r13_modalities_aligned": True,
    }

    with open(
        OUTPUT_DIR / "hrim_v3_dataset_validation.json",
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(report, f, indent=4)

    print("\n========== HRIM V3 CREATED ==========")
    for key, value in report.items():
        print(f"{key}: {value}")
    print(f"Output: {output_file}")


if __name__ == "__main__":
    main()
