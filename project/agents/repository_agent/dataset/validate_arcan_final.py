import pandas as pd
import sqlite3
from pathlib import Path
from collections import Counter

BASE_DIR = Path(__file__).resolve().parents[3]

CSV_FILE = (
    BASE_DIR / "data" / "processed" / "arcan" / "arcan_component_smell_dataset.csv"
)

DB_FILE = BASE_DIR / "data" / "processed" / "arcan" / "validation_temp.sqlite"

CHUNK_SIZE = 100_000

if not CSV_FILE.exists():
    raise FileNotFoundError(CSV_FILE)

# Disk-backed duplicate checking
conn = sqlite3.connect(DB_FILE)
cur = conn.cursor()

cur.execute("""
    CREATE TABLE IF NOT EXISTS component_keys (
        project_id INTEGER,
        analysis_id INTEGER,
        component_id INTEGER,
        PRIMARY KEY (project_id, analysis_id, component_id)
    )
""")

# Start with a clean validation table
cur.execute("DELETE FROM component_keys")
conn.commit()

total_rows = 0
unique_projects = set()
unique_snapshots = set()
languages = Counter()
labels = Counter()
missing = Counter()

zero_loc = 0
negative_loc = 0
negative_atdi = 0
blank_paths = 0
unique_components = 0

print("Starting chunked validation...")

for chunk in pd.read_csv(CSV_FILE, chunksize=CHUNK_SIZE):
    total_rows += len(chunk)

    # Project and snapshot counts
    unique_projects.update(chunk["project_id"].dropna().unique())

    unique_snapshots.update(
        zip(
            chunk["project_id"].dropna(),
            chunk.loc[chunk["project_id"].notna(), "project_analysis_id"],
        )
    )

    # Distribution
    languages.update(
        chunk["project_language"].fillna("MISSING").value_counts().to_dict()
    )

    labels.update(
        chunk["has_observed_architecture_smell"].fillna(-1).value_counts().to_dict()
    )

    # Missing values
    for col in chunk.columns:
        missing[col] += int(chunk[col].isna().sum())

    # Data quality checks
    zero_loc += int((chunk["loc"] == 0).sum())
    negative_loc += int((chunk["loc"] < 0).sum())
    negative_atdi += int((chunk["arcan_atdi_sum"] < 0).sum())

    blank_paths += int(chunk["file_path"].fillna("").str.strip().eq("").sum())

    # Check unique component identity using SQLite
    keys = [
        (int(row.project_id), int(row.project_analysis_id), int(row.component_id))
        for row in chunk[
            ["project_id", "project_analysis_id", "component_id"]
        ].itertuples(index=False)
    ]

    before = conn.total_changes

    cur.executemany(
        """
        INSERT OR IGNORE INTO component_keys
        VALUES (?, ?, ?)
    """,
        keys,
    )

    unique_components += conn.total_changes - before
    conn.commit()

duplicate_rows = total_rows - unique_components

print("\n========== ARCAN VALIDATION REPORT ==========")
print("Total rows:", total_rows)
print("Unique component keys:", unique_components)
print("Duplicate component rows:", duplicate_rows)
print("Unique projects:", len(unique_projects))
print("Unique project snapshots:", len(unique_snapshots))

print("\nLanguage distribution:")
for key, value in languages.items():
    print(f"  {key}: {value}")

print("\nArchitecture-smell label distribution:")
for key, value in labels.items():
    print(f"  {key}: {value}")

print("\nLOC checks:")
print("  Zero LOC:", zero_loc)
print("  Negative LOC:", negative_loc)

print("\nOther checks:")
print("  Negative ATDI:", negative_atdi)
print("  Blank file paths:", blank_paths)

print("\nMissing values:")
for key, value in missing.items():
    print(f"  {key}: {value}")

print("\nValidation completed.")

conn.close()
