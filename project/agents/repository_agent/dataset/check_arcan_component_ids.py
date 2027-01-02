import csv
from collections import defaultdict
from io import TextIOWrapper
from pathlib import Path

from remotezip import RemoteZip

ZENODO_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

COMPONENTS_FILE = (
    "replication-package/Cochange-AS-study/data/Arcan-components-metrics.csv"
)

TARGET_IDS = {"0", "52", "1157", "2069", "87", "2078", "2110", "2150", "2158"}

BASE_DIR = Path(__file__).resolve().parents[3]

results = defaultdict(list)
total = 0

try:
    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(COMPONENTS_FILE) as raw_file:
            with TextIOWrapper(raw_file, encoding="utf-8-sig", newline="") as text_file:
                reader = csv.DictReader(text_file)

                for row in reader:
                    total += 1

                    component_id = row["component_id"].strip()

                    if component_id in TARGET_IDS:
                        results[component_id].append(
                            {
                                "project_id": row["project_id"],
                                "analysis_id": row["project_analysis_id"],
                                "file_path": row["filePathRelative"],
                            }
                        )

                    if total % 1000000 == 0:
                        print(f"Scanned {total:,} rows")

    print("\nGLOBAL COMPONENT ID CHECK")
    print("=" * 55)

    for component_id in sorted(TARGET_IDS):
        records = results[component_id]

        print(f"\nComponent ID: {component_id}")
        print("Occurrences:", len(records))

        for record in records[:10]:
            print(record)

finally:
    print("\nTotal source rows scanned:", total)
