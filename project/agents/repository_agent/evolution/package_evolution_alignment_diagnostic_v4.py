"""
Package Evolution Alignment Diagnostic V4

Purpose:
    Compare historical package-level evolution records against
    Structural V2 module paths using exact and directional
    hierarchical matching.

Matching rules:
    1. Exact:
       evolution_package == structural_module_path

    2. Evolution is parent:
       structural_module_path starts with evolution_package + "."

    3. Evolution is child:
       evolution_package starts with structural_module_path + "."

Important:
    - Matching is case-sensitive.
    - No automatic metric aggregation or transfer is performed.
    - Default-package records are handled separately.
    - Multiple candidates are retained for diagnostic review.

Inputs:
    data/evolution/validation/{repo}_historical_v3.csv
    data/structural_v2/{repo}_structure_v2.csv

Outputs:
    data/evolution/validation/alignment_v4/
        {repo}_alignment_v4.csv
        alignment_v4_summary.csv
        alignment_v4_all_repositories.csv
"""

from pathlib import Path
import argparse
import sys

import pandas as pd


# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[3]

REPOSITORIES = [
    "R06_hadoop",
    "R07_junit",
    "R08_apache_maven",
    "R09_kafca",
    "R10_teammates",
    "R11_key_cloak",
]

EVOLUTION_DIR = PROJECT_ROOT / "data" / "evolution" / "validation"
STRUCTURAL_DIR = PROJECT_ROOT / "data" / "structural_v2"

OUTPUT_DIR = EVOLUTION_DIR / "alignment_v4"

EVOLUTION_SUFFIX = "_historical_v3.csv"
STRUCTURAL_SUFFIX = "_structure_v2.csv"


# ---------------------------------------------------------
# HELPER FUNCTIONS
# ---------------------------------------------------------


def read_csv_safely(path: Path) -> pd.DataFrame:
    """Read CSV while handling common encoding differences."""

    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    try:
        return pd.read_csv(path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        return pd.read_csv(path, encoding="latin-1")


def validate_columns(df: pd.DataFrame, required_columns: list, filename: str) -> None:
    """Check whether all required columns are available."""

    missing = [column for column in required_columns if column not in df.columns]

    if missing:
        raise ValueError(f"{filename} is missing required columns: {missing}")


def clean_path(value) -> str:
    """
    Clean whitespace without changing package case.

    Do not lowercase paths because Java package names can
    contain case-sensitive distinctions.
    """

    if pd.isna(value):
        return ""

    return str(value).strip().strip(".")


def is_default_package(package_path: str) -> bool:
    """Identify default-package records."""

    return package_path in {
        "",
        "(default-package)",
        "default-package",
    }


def classify_relationship(package_path: str, module_path: str) -> str:
    """Classify one package/module path relationship."""

    if package_path == module_path:
        return "exact"

    if module_path.startswith(package_path + "."):
        return "evolution_is_parent"

    if package_path.startswith(module_path + "."):
        return "evolution_is_child"

    return "unrelated"


def join_candidates(candidates: list) -> str:
    """Convert candidate paths into a semicolon-separated string."""

    return ";".join(sorted(set(candidates)))


# ---------------------------------------------------------
# ALIGNMENT ANALYSIS
# ---------------------------------------------------------


def analyze_repository(
    repository: str,
    evolution_file: Path,
    structural_file: Path,
) -> tuple[pd.DataFrame, dict]:

    print("\n" + "=" * 75)
    print(f"REPOSITORY: {repository}")
    print("=" * 75)

    evolution_df = read_csv_safely(evolution_file)
    structural_df = read_csv_safely(structural_file)

    validate_columns(evolution_df, ["package_path"], evolution_file.name)

    validate_columns(structural_df, ["module_path"], structural_file.name)

    # Preserve the original evolution records and metrics.
    evolution_df = evolution_df.copy()
    structural_df = structural_df.copy()

    evolution_df["package_path"] = evolution_df["package_path"].apply(clean_path)

    structural_df["module_path"] = structural_df["module_path"].apply(clean_path)

    # Exclude empty structural paths.
    structural_paths = [
        path for path in structural_df["module_path"].dropna().unique() if path
    ]

    # Keep unique paths, preserving case-sensitive distinctions.
    structural_paths = sorted(set(structural_paths))

    print(f"Evolution records: {len(evolution_df)}")
    print(f"Structural rows: {len(structural_df)}")
    print(f"Unique structural module paths: {len(structural_paths)}")

    results = []

    # -----------------------------------------------------
    # Process every evolution package
    # -----------------------------------------------------

    for _, row in evolution_df.iterrows():
        package = row["package_path"]

        exact_candidates = []
        parent_candidates = []
        child_candidates = []

        if is_default_package(package):
            relationship_status = "default_package"

        else:
            for module_path in structural_paths:
                relationship = classify_relationship(package, module_path)

                if relationship == "exact":
                    exact_candidates.append(module_path)

                elif relationship == "evolution_is_parent":
                    parent_candidates.append(module_path)

                elif relationship == "evolution_is_child":
                    child_candidates.append(module_path)

            exact_count = len(exact_candidates)
            parent_count = len(parent_candidates)
            child_count = len(child_candidates)

            # -------------------------------------------------
            # Final relationship classification
            # -------------------------------------------------

            if exact_count > 0:
                relationship_status = "exact_match"

            elif parent_count > 0 and child_count > 0:
                relationship_status = "both_directions"

            elif parent_count > 0:
                if parent_count == 1:
                    relationship_status = "parent_single_candidate"
                else:
                    relationship_status = "parent_multiple_candidates"

            elif child_count > 0:
                if child_count == 1:
                    relationship_status = "child_single_candidate"
                else:
                    relationship_status = "child_multiple_candidates"

            else:
                relationship_status = "no_hierarchical_candidate"

        # -----------------------------------------------------
        # Preserve original evolution metrics
        # -----------------------------------------------------

        result = row.to_dict()

        result.update(
            {
                "exact_match_count": len(exact_candidates),
                "exact_candidates": join_candidates(exact_candidates),
                "parent_candidate_count": len(parent_candidates),
                "parent_candidates": join_candidates(parent_candidates),
                "child_candidate_count": len(child_candidates),
                "child_candidates": join_candidates(child_candidates),
                "relationship_status": relationship_status,
            }
        )

        results.append(result)

    result_df = pd.DataFrame(results)

    # -----------------------------------------------------
    # Repository summary
    # -----------------------------------------------------

    status_counts = result_df["relationship_status"].value_counts().to_dict()

    summary = {
        "repository": repository,
        "evolution_records": len(result_df),
        "structural_rows": len(structural_df),
        "unique_structural_module_paths": len(structural_paths),
        "exact_matches": status_counts.get("exact_match", 0),
        "parent_single_candidate": status_counts.get("parent_single_candidate", 0),
        "parent_multiple_candidates": status_counts.get(
            "parent_multiple_candidates", 0
        ),
        "child_single_candidate": status_counts.get("child_single_candidate", 0),
        "child_multiple_candidates": status_counts.get("child_multiple_candidates", 0),
        "both_directions": status_counts.get("both_directions", 0),
        "no_hierarchical_candidate": status_counts.get("no_hierarchical_candidate", 0),
        "default_package": status_counts.get("default_package", 0),
    }

    print("\nAlignment summary:")

    for key, value in summary.items():
        if key != "repository":
            print(f"  {key}: {value}")

    return result_df, summary


# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Directional hierarchical alignment diagnostic "
            "for historical package evolution and Structural V2."
        )
    )

    parser.add_argument(
        "--repositories",
        nargs="*",
        default=REPOSITORIES,
        help="Repository names to process.",
    )

    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    all_results = []
    all_summaries = []

    print("\n" + "#" * 75)
    print("PACKAGE EVOLUTION ALIGNMENT DIAGNOSTIC V4")
    print("#" * 75)

    # -----------------------------------------------------
    # Process repositories
    # -----------------------------------------------------

    for repository in args.repositories:
        evolution_file = EVOLUTION_DIR / f"{repository}{EVOLUTION_SUFFIX}"

        structural_file = STRUCTURAL_DIR / f"{repository}{STRUCTURAL_SUFFIX}"

        try:
            result_df, summary = analyze_repository(
                repository, evolution_file, structural_file
            )

            # Save individual repository output.
            output_file = OUTPUT_DIR / f"{repository}_alignment_v4.csv"

            result_df.to_csv(output_file, index=False, encoding="utf-8-sig")

            print(f"\nSaved: {output_file}")

            all_results.append(result_df)
            all_summaries.append(summary)

        except Exception as error:
            print(f"\nERROR processing {repository}: {error}", file=sys.stderr)

    # -----------------------------------------------------
    # Combined outputs
    # -----------------------------------------------------

    if all_results:
        combined_df = pd.concat(all_results, ignore_index=True)

        combined_file = OUTPUT_DIR / "alignment_v4_all_repositories.csv"

        combined_df.to_csv(combined_file, index=False, encoding="utf-8-sig")

        print(f"\nSaved combined results: {combined_file}")

    if all_summaries:
        summary_df = pd.DataFrame(all_summaries)

        summary_file = OUTPUT_DIR / "alignment_v4_summary.csv"

        summary_df.to_csv(summary_file, index=False, encoding="utf-8-sig")

        print(f"Saved summary: {summary_file}")

        print("\n" + "=" * 75)
        print("FINAL SUMMARY")
        print("=" * 75)

        print(summary_df.to_string(index=False))

    print("\n" + "#" * 75)
    print("ALIGNMENT V4 DIAGNOSTIC COMPLETED")
    print(f"Output directory: {OUTPUT_DIR}")
    print("#" * 75)


if __name__ == "__main__":
    main()
