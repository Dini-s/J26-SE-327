import csv
from collections import Counter
from io import TextIOWrapper
from pathlib import Path

from remotezip import RemoteZip

ZENODO_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

COMPONENTS_FILE = (
    "replication-package/Cochange-AS-study/data/Arcan-components-metrics.csv"
)

TARGETS = {
    ("6", "209"): {"52", "1157", "0"},
    ("20", "236"): {"2069", "0"},
    ("24", "269"): {"2150", "2078", "2158", "87", "2110"},
}

results = {
    key: {
        "source_rows": 0,
        "found_ids": set(),
    }
    for key in TARGETS
}

total_scanned = 0

try:
    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(COMPONENTS_FILE) as raw_file:
            with TextIOWrapper(raw_file, encoding="utf-8-sig", newline="") as text_file:
                reader = csv.DictReader(text_file)

                for row in reader:
                    total_scanned += 1

                    key = (
                        row["project_id"].strip(),
                        row["project_analysis_id"].strip(),
                    )

                    if key not in TARGETS:
                        continue

                    results[key]["source_rows"] += 1

                    component_id = row["component_id"].strip()

                    if component_id in TARGETS[key]:
                        results[key]["found_ids"].add(component_id)

                    if total_scanned % 1000000 == 0:
                        print(f"Scanned {total_scanned:,} source rows")

    print("\nORIGINAL SOURCE VERIFICATION")
    print("=" * 50)
    print("Total source rows scanned:", total_scanned)

    for key, data in results.items():
        print(f"\nProject {key[0]} | Analysis {key[1]}")
        print("Source component rows:", data["source_rows"])
        print("Target IDs:", sorted(TARGETS[key]))
        print("Found IDs:", sorted(data["found_ids"]))
        print("Missing IDs:", sorted(TARGETS[key] - data["found_ids"]))

except Exception as error:
    print("\nSource verification failed:", error)
    raise
