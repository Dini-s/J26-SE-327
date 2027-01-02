import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]

FILES = {
    "FULL": BASE_DIR / "data/processed/arcan/arcan_benchmark_full.csv",
    "LOC20": BASE_DIR / "data/processed/arcan/arcan_benchmark_loc20.csv",
}

for name, path in FILES.items():
    print(f"\n========== {name} PROJECT LABEL ANALYSIS ==========")

    project_data = {}

    for chunk in pd.read_csv(
        path,
        usecols=["project_id", "project_full_name", "has_observed_architecture_smell"],
        chunksize=100_000,
    ):
        grouped = chunk.groupby(["project_id", "project_full_name"])[
            "has_observed_architecture_smell"
        ].agg(["count", "sum"])

        for (project_id, project_name), row in grouped.iterrows():
            key = (project_id, project_name)

            if key not in project_data:
                project_data[key] = {"components": 0, "positive": 0}

            project_data[key]["components"] += int(row["count"])
            project_data[key]["positive"] += int(row["sum"])

    both_classes = 0
    positive_only = 0
    negative_only = 0
    small_projects = 0

    for values in project_data.values():
        total = values["components"]
        positive = values["positive"]
        negative = total - positive

        if positive > 0 and negative > 0:
            both_classes += 1
        elif positive > 0:
            positive_only += 1
        else:
            negative_only += 1

        if total < 10:
            small_projects += 1

    print("Total projects:", len(project_data))
    print("Projects with both classes:", both_classes)
    print("Positive-only projects:", positive_only)
    print("Negative-only projects:", negative_only)
    print("Projects with fewer than 10 components:", small_projects)

print("\nAnalysis completed.")
