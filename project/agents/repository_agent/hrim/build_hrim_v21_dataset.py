import json
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[3]
PROCESSED = ROOT / "data/processed"

STRUCTURAL_DIR = ROOT / "data/structural_v2_scope_combined"
DEPENDENCY_FILE = PROCESSED / "dependency_graph_features_scope_update.csv"
EVOLUTION_FILE = PROCESSED / "evolution_features_scope_update_v2.csv"
SEMANTIC_DIR = PROCESSED / "semantic_v2"

OUTPUT_DIR = PROCESSED / "hrim_v21"

KEYS = ["repository", "module_id"]
EMBEDDING_DIM = 768

REPOSITORIES = {
    "R01_spring_petclinic": {
        "structural": "R01_spring_petclinic_structure_v2.csv",
        "semantic": "R01_spring_petclinic",
    },
    "R12_django": {
        "structural": "R12_django_structure_v2.csv",
        "semantic": "R12_django",
    },
    "R14_mern_social": {
        "structural": "R14_mern_social_structure_v2.csv",
        "semantic": "R14_mern_social",
    },
}


def validate_keys(df, name):
    missing = set(KEYS) - set(df.columns)
    if missing:
        raise ValueError(f"{name}: missing columns {sorted(missing)}")

    if df[KEYS].isna().any().any():
        raise ValueError(f"{name}: missing module identity")

    if df.duplicated(KEYS).any():
        raise ValueError(f"{name}: duplicate module identities")

    return set(map(tuple, df[KEYS].to_numpy()))


def parse_boolean(series, name):
    values = series.astype(str).str.strip().str.lower()
    mapping = {
        "true": True,
        "false": False,
        "1": True,
        "0": False,
    }

    invalid = sorted(set(values) - set(mapping))
    if invalid:
        raise ValueError(f"{name}: invalid Boolean values {invalid}")

    return values.map(mapping).astype(bool)


def merge_modality(base, other, name, columns):
    base_keys = validate_keys(base, "Base")
    other_keys = validate_keys(other, name)

    if base_keys != other_keys:
        missing = base_keys - other_keys
        extra = other_keys - base_keys
        raise ValueError(
            f"{name}: identity mismatch. "
            f"Missing={len(missing)}, Extra={len(extra)}"
        )

    return base.merge(
        other[KEYS + columns],
        on=KEYS,
        how="left",
        validate="one_to_one",
    )


def load_structural():
    frames = []

    for repo, config in REPOSITORIES.items():
        path = STRUCTURAL_DIR / config["structural"]
        df = pd.read_csv(path)

        if set(df["repository"]) != {repo}:
            raise ValueError(f"{repo}: unexpected structural repository ID")

        frames.append(df)

    result = pd.concat(frames, ignore_index=True)
    validate_keys(result, "Structural")

    return result


def load_semantic():
    frames = []
    semantic_columns = [
        f"semantic_{i:03d}" for i in range(EMBEDDING_DIM)
    ]

    for repo, config in REPOSITORIES.items():
        folder = SEMANTIC_DIR / config["semantic"]

        metadata = pd.read_csv(folder / "module_metadata.csv")
        embeddings = np.load(folder / "module_embeddings.npy")

        validate_keys(metadata, f"{repo} semantic")

        if set(metadata["repository"]) != {repo}:
            raise ValueError(f"{repo}: incorrect semantic repository ID")

        if embeddings.ndim != 2 or embeddings.shape[1] != EMBEDDING_DIM:
            raise ValueError(f"{repo}: invalid embedding shape {embeddings.shape}")

        if not np.isfinite(embeddings).all():
            raise ValueError(f"{repo}: non-finite embedding values")

        available = parse_boolean(
            metadata["semantic_available"],
            f"{repo} semantic_available",
        )

        indices = pd.to_numeric(
            metadata["semantic_embedding_index"],
            errors="coerce",
        )

        valid_indices = indices[available]

        if valid_indices.isna().any():
            raise ValueError(f"{repo}: available module missing embedding index")

        valid_indices = valid_indices.astype(int)

        if valid_indices.duplicated().any():
            raise ValueError(f"{repo}: duplicate embedding indexes")

        if ((valid_indices < 0) | (valid_indices >= len(embeddings))).any():
            raise ValueError(f"{repo}: embedding index out of range")

        if len(valid_indices) != len(embeddings):
            raise ValueError(f"{repo}: embedding count mismatch")

        vectors = np.full(
            (len(metadata), EMBEDDING_DIM),
            np.nan,
            dtype=np.float32,
        )

        for position in range(len(metadata)):
            if available.iloc[position]:
                vectors[position] = embeddings[int(indices.iloc[position])]

        vector_df = pd.DataFrame(vectors, columns=semantic_columns)

        metadata = pd.concat(
            [metadata.reset_index(drop=True), vector_df],
            axis=1,
        )

        metadata["semantic_available"] = available.to_numpy()

        frames.append(metadata)

    result = pd.concat(frames, ignore_index=True)
    validate_keys(result, "Combined semantic")

    return result


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("Loading structural features...")
    structural = load_structural()

    print("Loading dependency features...")
    dependency = pd.read_csv(DEPENDENCY_FILE)
    validate_keys(dependency, "Dependency")

    print("Loading corrected evolution features...")
    evolution = pd.read_csv(EVOLUTION_FILE)
    validate_keys(evolution, "Evolution")

    print("Loading semantic V2 features...")
    semantic = load_semantic()

    dependency_columns = [
        c for c in dependency.columns
        if c not in KEYS + ["module_path", "language"]
    ]

    evolution_columns = [
        c for c in evolution.columns
        if c not in KEYS + ["module_path", "language"]
    ]

    semantic_columns = [
        c for c in semantic.columns
        if c not in KEYS + ["module_path", "language"]
    ]

    merged = merge_modality(
        structural, dependency, "Dependency", dependency_columns
    )

    merged = merge_modality(
        merged, evolution, "Evolution", evolution_columns
    )

    merged = merge_modality(
        merged, semantic, "Semantic", semantic_columns
    )

    if len(merged) != 219:
        raise ValueError(f"Expected 219 modules, found {len(merged)}")

    validate_keys(merged, "Final HRIM V2.1")

    # Validate semantic availability and vector completeness.
    semantic_dims = [
        f"semantic_{i:03d}" for i in range(EMBEDDING_DIM)
    ]

    available = parse_boolean(
        merged["semantic_available"],
        "Final semantic_available",
    )

    if merged.loc[available, semantic_dims].isna().any().any():
        raise ValueError("Available semantic vectors contain missing values")

    if merged.loc[~available, semantic_dims].notna().any().any():
        raise ValueError("Unavailable modules contain semantic vectors")

    if not np.isfinite(
        merged.loc[available, semantic_dims].to_numpy(dtype=np.float32)
    ).all():
        raise ValueError("Non-finite semantic vectors in final dataset")

    merged["semantic_available"] = available

    # Save the new dataset separately.
    output_file = OUTPUT_DIR / "hrim_v21_multimodal_features.csv"
    merged.to_csv(output_file, index=False)

    report = {
        "dataset": "HRIM V2.1 Validated Multimodal Feature Dataset",
        "repositories": sorted(merged["repository"].unique().tolist()),
        "total_modules": int(len(merged)),
        "total_features": int(len(merged.columns)),
        "structural_source": "structural_v2_scope_combined",
        "dependency_source": DEPENDENCY_FILE.name,
        "evolution_source": EVOLUTION_FILE.name,
        "semantic_source": "semantic_v2",
        "semantic_model": "microsoft/graphcodebert-base",
        "semantic_dimensions": EMBEDDING_DIM,
        "semantic_available_modules": int(available.sum()),
        "semantic_unavailable_modules": int((~available).sum()),
        "duplicate_module_keys": int(merged.duplicated(KEYS).sum()),
        "labels_included": False,
        "original_hrim_v2_preserved": True,
        "original_hrim_v3_preserved": True,
        "modality_alignment_validated": True,
    }

    with open(
        OUTPUT_DIR / "hrim_v21_validation_report.json",
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(report, f, indent=4)

    schema = {
        "identity_columns": KEYS,
        "semantic_columns": semantic_dims,
        "semantic_embedding_dimension": EMBEDDING_DIM,
        "semantic_model": "microsoft/graphcodebert-base",
        "semantic_unavailable_representation": "NaN",
        "evolution_source": EVOLUTION_FILE.name,
        "target_label_included": False,
    }

    with open(
        OUTPUT_DIR / "hrim_v21_feature_schema.json",
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(schema, f, indent=4)

    print("\n========== HRIM V2.1 CREATED ==========")
    for key, value in report.items():
        print(f"{key}: {value}")

    print(f"\nOutput: {output_file}")


if __name__ == "__main__":
    main()
