
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data" / "processed" / "arcan"

FULL = DATA_DIR / "arcan_benchmark_full.csv"
FILTERED = DATA_DIR / "arcan_benchmark_loc20.csv"

def get_project_counts(file_path):
    counts = {}

    for chunk in pd.read_csv(
        file_path,
        usecols=["project_id", "project_full_name"],
        chunksize=100_000
    ):
        grouped = chunk.groupby(
            ["project_id", "project_full_name"]
        ).size()

        for key, value in grouped.items():
            counts[key] = counts.get(key, 0) + int(value)

    return counts


print("Reading full benchmark...")
full_counts = get_project_counts(FULL)

print("Reading LOC >= 20 benchmark...")
filtered_counts = get_project_counts(FILTERED)

full_projects = set(full_counts)
filtered_projects = set(filtered_counts)

removed_projects = full_projects - filtered_projects

print("\n========== PROJECT COVERAGE AUDIT ==========")

print("Full projects:", len(full_projects))
print("Filtered projects:", len(filtered_projects))
print("Removed projects:", len(removed_projects))

print("\nProjects removed by LOC filter:")

for project_id, project_name in sorted(removed_projects):
    print(f"  {project_id}: {project_name}")
    print("    Original components:", full_counts[(project_id, project_name)])

print("\nProjects with fewer than 10 components:")

small_projects = [
    (key, count)
    for key, count in filtered_counts.items()
    if count < 10
]

for (project_id, project_name), count in sorted(
    small_projects, key=lambda item: item[1]
):
    print(f"  {project_id}: {project_name} — {count} components")

print("\nTotal projects below 10 components:", len(small_projects))
print("\nAudit completed.")
