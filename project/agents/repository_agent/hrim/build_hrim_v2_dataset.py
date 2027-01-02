import json
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[3]

STRUCTURAL_DIR = ROOT / "data/structural_v2_scope_combined"
PROCESSED_DIR = ROOT / "data/processed"
SEMANTIC_DIR = PROCESSED_DIR / "semantic_v2"

OUTPUT_DIR = PROCESSED_DIR / "hrim_v2"

REPOSITORIES = {
    "R01": {
        "structural": "R01_spring_petclinic_structure_v2.csv",
        "semantic": "R01_spring_petclinic",
    },
    "R12": {
        "structural": "R12_django_structure_v2.csv",
        "semantic": "R12_django",
    },
    "R14": {
        "structural": "R14_mern_social_structure_v2.csv",
        "semantic": "R14_mern_social",
    },
}

KEYS = ["repository", "module_id"]

DEPENDENCY_FILE = PROCESSED_DIR / "dependency_graph_features_scope_update.csv"

EVOLUTION_FILE = PROCESSED_DIR / "evolution_features_scope_update.csv"

EMBEDDING_DIM = 768


def load_structural():
    frames = []

    for repo, config in REPOSITORIES.items():
        path = STRUCTURAL_DIR / config["structural"]
        frames.append(pd.read_csv(path))

    data = pd.concat(frames, ignore_index=True)

    return data


def validate_keys(data, name):
    if data[KEYS].isnull().any().any():
        raise ValueError(f"{name}: missing module identity.")

    if data.duplicated(KEYS).any():
        raise ValueError(f"{name}: duplicate module identity.")

    return set(map(tuple, data[KEYS].to_numpy()))


def merge_modality(base, other, name, columns):
    validate_keys(other, name)

    if set(map(tuple, base[KEYS].to_numpy())) != set(
        map(tuple, other[KEYS].to_numpy())
    ):
        raise ValueError(f"{name}: module alignment mismatch.")

    selected = other[KEYS + columns]

    return base.merge(
        selected,
        on=KEYS,
        how="left",
        validate="one_to_one",
    )


def load_semantic_features():
    frames = []

    for repo, config in REPOSITORIES.items():
        folder = SEMANTIC_DIR / config["semantic"]

        metadata = pd.read_csv(folder / "module_metadata.csv")
        embeddings = np.load(folder / "module_embeddings.npy")

        if embeddings.ndim != 2 or embeddings.shape[1] != EMBEDDING_DIM:
            raise ValueError(f"{repo}: invalid embedding shape.")

        if not np.isfinite(embeddings).all():
            raise ValueError(f"{repo}: non-finite embedding values.")

        available = metadata["semantic_available"].astype(bool)

        indices = pd.to_numeric(
            metadata["semantic_embedding_index"],
            errors="coerce",
        )

        valid_indices = indices[available]

        if valid_indices.isna().any():
            raise ValueError(f"{repo}: available module has no index.")

        valid_indices = valid_indices.astype(int)

        if valid_indices.duplicated().any():
            raise ValueError(f"{repo}: duplicate embedding indexes.")

        if ((valid_indices < 0) | (valid_indices >= len(embeddings))).any():
            raise ValueError(f"{repo}: embedding index out of range.")

        if len(valid_indices) != len(embeddings):
            raise ValueError(
                f"{repo}: embedding count does not match available modules."
            )

        semantic_columns = [f"semantic_{i:03d}" for i in range(EMBEDDING_DIM)]

        vectors = np.full(
            (len(metadata), EMBEDDING_DIM),
            np.nan,
            dtype=np.float32,
        )

        for position, embedding_index in enumerate(indices):
            if available.iloc[position]:
                vectors[position] = embeddings[int(embedding_index)]

        vector_df = pd.DataFrame(
            vectors,
            columns=semantic_columns,
        )

        metadata = pd.concat(
            [metadata.reset_index(drop=True), vector_df],
            axis=1,
        )

        frames.append(metadata)

    return pd.concat(frames, ignore_index=True)


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("Loading structural features...")
    structural = load_structural()
    validate_keys(structural, "Structural")

    print("Loading dependency features...")
    dependency = pd.read_csv(DEPENDENCY_FILE)

    dependency_columns = [
        column
        for column in dependency.columns
        if column not in KEYS + ["module_path", "language"]
    ]

    print("Loading evolution features...")
    evolution = pd.read_csv(EVOLUTION_FILE)

    evolution_columns = [
        column
        for column in evolution.columns
        if column not in KEYS + ["module_path", "language"]
    ]

    print("Loading semantic features...")
    semantic = load_semantic_features()

    semantic_columns = [
        column
        for column in semantic.columns
        if column not in KEYS + ["module_path", "language"]
    ]

    print("Merging modalities...")

    merged = merge_modality(
        structural,
        dependency,
        "Dependency",
        dependency_columns,
    )

    merged = merge_modality(
        merged,
        evolution,
        "Evolution",
        evolution_columns,
    )

    merged = merge_modality(
        merged,
        semantic,
        "Semantic",
        semantic_columns,
    )

    if len(merged) != 219:
        raise ValueError(f"Expected 219 modules, received {len(merged)}.")

    if merged.duplicated(KEYS).any():
        raise ValueError("Duplicate modules detected after merging.")

    semantic_dimensions = [f"semantic_{i:03d}" for i in range(EMBEDDING_DIM)]

    semantic_available = merged["semantic_available"].astype(bool)

    if merged.loc[semantic_available, semantic_dimensions].isna().any().any():
        raise ValueError("Available semantic vectors contain missing values.")

    if merged.loc[~semantic_available, semantic_dimensions].notna().any().any():
        raise ValueError("Unavailable semantic modules contain embedding values.")

    output_file = OUTPUT_DIR / "hrim_v2_multimodal_features.csv"
    merged.to_csv(output_file, index=False)

    report = {
        "dataset": "HRIM V2 Multimodal Feature Dataset",
        "repositories": sorted(merged["repository"].unique().tolist()),
        "total_modules": int(len(merged)),
        "total_features": int(len(merged.columns)),
        "semantic_dimensions": EMBEDDING_DIM,
        "semantic_available_modules": int(semantic_available.sum()),
        "semantic_unavailable_modules": int((~semantic_available).sum()),
        "duplicate_module_keys": int(merged.duplicated(KEYS).sum()),
        "missing_module_keys": int(merged[KEYS].isnull().any(axis=1).sum()),
        "labels_included": False,
        "semantic_missing_values_preserved": True,
    }

    with open(
        OUTPUT_DIR / "hrim_v2_dataset_validation.json",
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(report, file, indent=4)

    schema = {
        "identity_columns": KEYS,
        "semantic_columns": semantic_dimensions,
        "semantic_embedding_dimension": EMBEDDING_DIM,
        "semantic_model": "microsoft/graphcodebert-base",
        "semantic_unavailable_representation": "NaN",
        "target_label_included": False,
    }

    with open(
        OUTPUT_DIR / "semantic_feature_schema.json",
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(schema, file, indent=4)

    print("\nHRIM V2 DATASET CREATED")
    print("-----------------------")
    print(f"Modules: {len(merged)}")
    print(f"Features: {len(merged.columns)}")
    print(f"Semantic available: {semantic_available.sum()}")
    print(f"Semantic unavailable: {(~semantic_available).sum()}")
    print(f"Output: {output_file}")


if __name__ == "__main__":
    main()
