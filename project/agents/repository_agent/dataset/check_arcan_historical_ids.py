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

TARGETS = {
    "6": {"52", "1157", "0"},
    "20": {"2069", "0"},
    "24": {"2150", "2078", "2158", "87", "2110"},
}

results = defaultdict(list)
total = 0

try:
    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(COMPONENTS_FILE) as raw_file:
            with TextIOWrapper(raw_file, encoding="utf-8-sig", newline="") as text_file:
                reader = csv.DictReader(text_file)

                for row in reader:
                    total += 1

                    project_id = row["project_id"].strip()
                    component_id = row["component_id"].strip()

                    if project_id in TARGETS and component_id in TARGETS[project_id]:
                        results[(project_id, component_id)].append(
                            {
                                "analysis_id": row["project_analysis_id"],
                                "file_path": row["filePathRelative"],
                            }
                        )

                    if total % 1000000 == 0:
                        print(f"Scanned {total:,} rows")

    print("\nHISTORICAL COMPONENT ID VERIFICATION")
    print("=" * 55)

    for project_id, component_ids in TARGETS.items():
        for component_id in sorted(component_ids):
            records = results[(project_id, component_id)]

            print(f"\nProject {project_id} | Component {component_id}")

            print("Occurrences in this project:", len(records))

            for record in records[:10]:
                print(record)

finally:
    print("\nTotal source rows scanned:", total)
