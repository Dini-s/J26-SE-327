import pandas as pd
from pathlib import Path
from collections import Counter

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data" / "processed" / "arcan"

FILES = {
    "FULL": DATA_DIR / "arcan_benchmark_full.csv",
    "LOC20": DATA_DIR / "arcan_benchmark_loc20.csv",
}

CHUNK_SIZE = 100_000

for name, file_path in FILES.items():
    print(f"\n========== {name} BENCHMARK ==========")

    total = 0
    labels = Counter()
    languages = Counter()
    projects = set()
    project_counts = Counter()

    for chunk in pd.read_csv(file_path, chunksize=CHUNK_SIZE):
        total += len(chunk)

        labels.update(chunk["has_observed_architecture_smell"].value_counts().to_dict())

        languages.update(chunk["project_language"].value_counts().to_dict())

        projects.update(chunk["project_id"].unique())

        project_counts.update(chunk["project_id"].value_counts().to_dict())

    print("Total components:", total)
    print("Unique projects:", len(projects))

    print("\nLabel distribution:")
    for label in sorted(labels):
        count = labels[label]
        percentage = count / total * 100
        print(f"  Label {label}: {count:,} ({percentage:.2f}%)")

    print("\nLanguage distribution:")
    for language, count in languages.most_common():
        print(f"  {language}: {count:,} ({count / total * 100:.2f}%)")

    print("\nProject coverage:")
    print("  Projects with at least one component:", len(project_counts))
    print(
        "  Projects with fewer than 10 components:",
        sum(1 for count in project_counts.values() if count < 10),
    )
    print("  Minimum components per project:", min(project_counts.values()))
    print("  Maximum components per project:", max(project_counts.values()))

print("\nBenchmark comparison completed.")
