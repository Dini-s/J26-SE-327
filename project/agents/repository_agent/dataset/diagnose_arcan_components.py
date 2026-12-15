import csv
import sqlite3
from collections import Counter
from io import TextIOWrapper
from pathlib import Path

from remotezip import RemoteZip

ZENODO_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

EDGES_FILE = "replication-package/Cochange-AS-study/data/Arcan-affects-edges.csv"

BASE_DIR = Path(__file__).resolve().parents[3]
DB_FILE = BASE_DIR / "data" / "processed" / "arcan" / "arcan_stage4.sqlite"

SAMPLE_SIZE = 100000

connection = sqlite3.connect(DB_FILE)

counts = Counter()
examples = []

try:
    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(EDGES_FILE) as raw_file:
            with TextIOWrapper(raw_file, encoding="utf-8-sig", newline="") as text_file:
                reader = csv.DictReader(text_file)

                for row in reader:
                    if counts["scanned"] >= SAMPLE_SIZE:
                        break

                    counts["scanned"] += 1

                    project_id = row["project_id"].strip()
                    analysis_id = row["project_analysis_id"].strip()
                    smell_id = row["from"].strip()
                    component_id = row["to"].strip()

                    # Only inspect selected latest versions.
                    latest = connection.execute(
                        """
                        SELECT 1
                        FROM components
                        WHERE project_id = ?
                          AND analysis_id = ?
                        LIMIT 1
                    """,
                        (project_id, analysis_id),
                    ).fetchone()

                    if latest is None:
                        continue

                    counts["latest_edges"] += 1

                    # Check whether the component exists
                    # in this exact project/version.
                    exact = connection.execute(
                        """
                        SELECT 1
                        FROM components
                        WHERE project_id = ?
                          AND analysis_id = ?
                          AND component_id = ?
                    """,
                        (project_id, analysis_id, component_id),
                    ).fetchone()

                    if exact:
                        counts["exact_match"] += 1
                        continue

                    counts["missing_exact"] += 1

                    # Check whether it exists in another
                    # version of the same project.
                    other_version = connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM components
                        WHERE project_id = ?
                          AND component_id = ?
                    """,
                        (project_id, component_id),
                    ).fetchone()[0]

                    if other_version:
                        counts["found_other_version"] += 1
                    else:
                        counts["not_found_in_project"] += 1

                    if len(examples) < 20:
                        examples.append(
                            {
                                "project_id": project_id,
                                "analysis_id": analysis_id,
                                "smell_id": smell_id,
                                "component_id": component_id,
                                "other_version_count": other_version,
                            }
                        )

    print("\nCOMPONENT MISMATCH DIAGNOSTIC")
    print("=" * 50)

    for key, value in counts.items():
        print(f"{key}: {value:,}")

    print("\nFIRST 20 UNMATCHED COMPONENTS")
    for item in examples:
        print(item)

finally:
    connection.close()
