from pathlib import Path
from zipfile import ZipFile
import json
import math

import pandas as pd


# ============================================================
# PATHS
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[3]

ARCHIVE_FILE = PROJECT_ROOT / "data" / "historical.zip"
EVIDENCE_FILE = (
    PROJECT_ROOT / "data" / "labels" / "hrim_historical_label_evidence_v1.csv"
)

OUTPUT_DIR = PROJECT_ROOT / "data" / "evaluation" / "historical_snapshot_validation_v2"


# ============================================================
# CONFIGURATION
# ============================================================

ARCHITECTURE_COLUMNS = [
    "package_path",
    "java_files",
    "nonempty_lines",
    "fan_in",
    "fan_out",
    "total_coupling",
    "instability",
]

DEPENDENCY_COLUMNS = [
    "source_package",
    "target_package",
]

NUMERIC_METRICS = [
    "fan_in",
    "fan_out",
    "total_coupling",
    "instability",
]

TOLERANCE = 1e-9


# ============================================================
# HELPERS
# ============================================================


def is_missing(value):
    return pd.isna(value) or str(value).strip() == ""


def numeric_value(value):
    if is_missing(value):
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def close_enough(actual, expected):
    if actual is None or expected is None:
        return actual is None and expected is None

    return math.isclose(
        actual,
        expected,
        rel_tol=TOLERANCE,
        abs_tol=TOLERANCE,
    )


def read_archive_csv(archive, repository, date, file_type):
    member = f"historical/{repository}/{date}_{file_type}.csv"

    try:
        with archive.open(member) as file:
            return pd.read_csv(file)
    except KeyError:
        return None


def validate_columns(df, required, description):
    missing = set(required) - set(df.columns)

    if missing:
        raise ValueError(f"{description} is missing columns: {sorted(missing)}")


# ============================================================
# SNAPSHOT CACHE
# ============================================================


class SnapshotLoader:
    def __init__(self, archive):
        self.archive = archive
        self.cache = {}

    def get_architecture(self, repository, date):
        key = (repository, date, "architecture")

        if key not in self.cache:
            df = read_archive_csv(
                self.archive,
                repository,
                date,
                "architecture",
            )

            if df is not None:
                validate_columns(
                    df,
                    ARCHITECTURE_COLUMNS,
                    f"{repository} architecture {date}",
                )

            self.cache[key] = df

        return self.cache[key]

    def get_dependencies(self, repository, date):
        key = (repository, date, "dependencies")

        if key not in self.cache:
            df = read_archive_csv(
                self.archive,
                repository,
                date,
                "dependencies",
            )

            if df is not None:
                validate_columns(
                    df,
                    DEPENDENCY_COLUMNS,
                    f"{repository} dependencies {date}",
                )

            self.cache[key] = df

        return self.cache[key]


# ============================================================
# VALIDATE ONE EVIDENCE RECORD
# ============================================================


def validate_record(row, loader):

    repository = row["repository"]
    package = row["package_path"]

    feature_date = row["feature_snapshot_date"]
    observation_date = row["label_observation_snapshot_date"]

    result = {
        "sample_id": row["sample_id"],
        "repository": repository,
        "package_path": package,
        "feature_snapshot_date": feature_date,
        "label_observation_snapshot_date": observation_date,
    }

    old_arch = loader.get_architecture(repository, feature_date)
    new_arch = loader.get_architecture(repository, observation_date)

    old_dep = loader.get_dependencies(repository, feature_date)
    new_dep = loader.get_dependencies(repository, observation_date)

    # --------------------------------------------------------
    # Snapshot availability
    # --------------------------------------------------------

    snapshots_available = all(
        item is not None for item in [old_arch, new_arch, old_dep, new_dep]
    )

    result["snapshots_available"] = snapshots_available

    if not snapshots_available:
        result["validation_status"] = "MISSING_SNAPSHOT"
        return result

    # --------------------------------------------------------
    # Package presence
    # --------------------------------------------------------

    old_rows = old_arch[old_arch["package_path"] == package]

    new_rows = new_arch[new_arch["package_path"] == package]

    old_present = not old_rows.empty
    new_present = not new_rows.empty

    result["calculated_package_present_next"] = int(new_present)

    expected_present = numeric_value(row["package_present_next_snapshot"])

    result["package_presence_match"] = (
        expected_present is not None and expected_present == int(new_present)
    )

    # --------------------------------------------------------
    # Dependency edge comparison
    # Outgoing edges from the selected package
    # --------------------------------------------------------

    old_edges = set(
        zip(
            old_dep.loc[
                old_dep["source_package"] == package,
                "source_package",
            ],
            old_dep.loc[
                old_dep["source_package"] == package,
                "target_package",
            ],
        )
    )

    new_edges = set(
        zip(
            new_dep.loc[
                new_dep["source_package"] == package,
                "source_package",
            ],
            new_dep.loc[
                new_dep["source_package"] == package,
                "target_package",
            ],
        )
    )

    added_edges = len(new_edges - old_edges)
    removed_edges = len(old_edges - new_edges)

    result["calculated_dependency_edges_added"] = added_edges
    result["calculated_dependency_edges_removed"] = removed_edges

    expected_added = numeric_value(row["dependency_edges_added_next"])

    expected_removed = numeric_value(row["dependency_edges_removed_next"])

    result["dependency_added_match"] = (
        expected_added is not None and expected_added == added_edges
    )

    result["dependency_removed_match"] = (
        expected_removed is not None and expected_removed == removed_edges
    )

    # --------------------------------------------------------
    # Architecture metric comparisons
    # --------------------------------------------------------

    for metric in NUMERIC_METRICS:
        old_value = None
        new_value = None

        if old_present:
            old_value = numeric_value(old_rows.iloc[0][metric])

        if new_present:
            new_value = numeric_value(new_rows.iloc[0][metric])

        calculated_delta = None

        if old_value is not None and new_value is not None:
            calculated_delta = abs(new_value - old_value)

        result[f"calculated_abs_{metric}_delta"] = calculated_delta

        expected_column_map = {
            "total_coupling": "abs_coupling_delta_next",
            "instability": "abs_instability_delta_next",
        }

        expected_column = expected_column_map.get(metric)

        if expected_column and expected_column in row.index:
            expected_delta = numeric_value(row[expected_column])

            result[f"{metric}_delta_match"] = close_enough(
                calculated_delta,
                expected_delta,
            )

    # --------------------------------------------------------
    # Candidate fan delta
    #
    # This is a diagnostic calculation:
    # |fan_in difference| + |fan_out difference|
    #
    # It must not be treated as the original rule until
    # the original definition is recovered.
    # --------------------------------------------------------

    if old_present and new_present:
        old_fan_in = numeric_value(old_rows.iloc[0]["fan_in"])

        new_fan_in = numeric_value(new_rows.iloc[0]["fan_in"])

        old_fan_out = numeric_value(old_rows.iloc[0]["fan_out"])

        new_fan_out = numeric_value(new_rows.iloc[0]["fan_out"])

        if all(
            value is not None
            for value in [
                old_fan_in,
                new_fan_in,
                old_fan_out,
                new_fan_out,
            ]
        ):
            candidate_fan_delta = abs(new_fan_in - old_fan_in) + abs(
                new_fan_out - old_fan_out
            )
        else:
            candidate_fan_delta = None

    else:
        candidate_fan_delta = None

    result["candidate_abs_fan_delta"] = candidate_fan_delta

    expected_fan_delta = numeric_value(row["abs_fan_delta_next"])

    result["candidate_fan_delta_match"] = close_enough(
        candidate_fan_delta,
        expected_fan_delta,
    )

    result["validation_status"] = "CHECKED"

    return result


# ============================================================
# SUMMARY
# ============================================================


def build_summary(details):

    checks = [
        "snapshots_available",
        "package_presence_match",
        "dependency_added_match",
        "dependency_removed_match",
        "fan_in_delta_match",
        "fan_out_delta_match",
        "total_coupling_delta_match",
        "instability_delta_match",
        "candidate_fan_delta_match",
    ]

    summary = []

    for check in checks:
        if check not in details.columns:
            continue

        values = details[check].dropna()

        summary.append(
            {
                "check": check,
                "checked_records": len(values),
                "passed": int(values.sum()),
                "failed": int((~values).sum()),
                "pass_rate_percent": (
                    round(values.mean() * 100, 2) if len(values) else None
                ),
            }
        )

    return pd.DataFrame(summary)


# ============================================================
# MAIN
# ============================================================


def main():

    print("=" * 70)
    print("HRIM HISTORICAL SNAPSHOT EVIDENCE VALIDATION")
    print("=" * 70)

    if not ARCHIVE_FILE.exists():
        raise FileNotFoundError(ARCHIVE_FILE)

    if not EVIDENCE_FILE.exists():
        raise FileNotFoundError(EVIDENCE_FILE)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    evidence = pd.read_csv(EVIDENCE_FILE)

    required_columns = [
        "sample_id",
        "repository",
        "package_path",
        "feature_snapshot_date",
        "label_observation_snapshot_date",
        "package_present_next_snapshot",
        "dependency_edges_added_next",
        "dependency_edges_removed_next",
        "abs_coupling_delta_next",
        "abs_fan_delta_next",
        "abs_instability_delta_next",
        "architecture_change_proxy_label",
    ]

    validate_columns(
        evidence,
        required_columns,
        "Historical evidence CSV",
    )

    print(f"\nEvidence records: {len(evidence)}")
    print(f"Repositories: {evidence['repository'].nunique()}")

    with ZipFile(ARCHIVE_FILE, "r") as archive:
        loader = SnapshotLoader(archive)

        results = []

        for index, row in evidence.iterrows():
            results.append(validate_record(row, loader))

            if (index + 1) % 500 == 0:
                print(f"Processed {index + 1}/{len(evidence)} records")

    details = pd.DataFrame(results)

    summary = build_summary(details)

    repository_summary = (
        details.groupby("repository")
        .agg(
            records=("sample_id", "count"),
            snapshots_available=("snapshots_available", "sum"),
            package_matches=("package_presence_match", "sum"),
            dependency_added_matches=("dependency_added_match", "sum"),
            dependency_removed_matches=("dependency_removed_match", "sum"),
        )
        .reset_index()
    )

    # --------------------------------------------------------
    # Save reports
    # --------------------------------------------------------

    details.to_csv(
        OUTPUT_DIR / "evidence_validation_details.csv",
        index=False,
    )

    summary.to_csv(
        OUTPUT_DIR / "validation_summary.csv",
        index=False,
    )

    repository_summary.to_csv(
        OUTPUT_DIR / "repository_validation_summary.csv",
        index=False,
    )

    report = {
        "evidence_records": int(len(evidence)),
        "repositories": int(evidence["repository"].nunique()),
        "checked_records": int((details["validation_status"] == "CHECKED").sum()),
        "missing_snapshot_records": int(
            (details["validation_status"] == "MISSING_SNAPSHOT").sum()
        ),
        "note": (
            "Independent snapshot comparison. "
            "Candidate fan delta is diagnostic only. "
            "Original labeling thresholds and Boolean logic "
            "have not been assumed."
        ),
    }

    with open(
        OUTPUT_DIR / "validation_report.json",
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(report, file, indent=4)

    # --------------------------------------------------------
    # Display results
    # --------------------------------------------------------

    print("\n--- Validation summary ---")
    print(summary.to_string(index=False))

    print("\n--- Repository summary ---")
    print(repository_summary.to_string(index=False))

    print("\n--- Overall report ---")
    print(json.dumps(report, indent=4))

    print(f"\nReports saved to: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
