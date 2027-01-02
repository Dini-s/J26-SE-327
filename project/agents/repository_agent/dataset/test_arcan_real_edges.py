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

total = 0
latest_version_edges = 0
outside_latest_version = 0

matched_smells = 0
unmatched_smells = 0

matched_components = 0
unmatched_components = 0

fully_matched = 0
qualifying = 0
invalid = 0

# Diagnostic counters
unmatched_by_edge_label = Counter()
unmatched_by_smell_type = Counter()
unmatched_by_atdi = Counter()

try:
    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(EDGES_FILE) as raw_file:
            with TextIOWrapper(raw_file, encoding="utf-8-sig", newline="") as text_file:
                reader = csv.DictReader(text_file)

                for row in reader:
                    if total >= SAMPLE_SIZE:
                        break

                    total += 1

                    try:
                        project_id = row["project_id"].strip()
                        analysis_id = row["project_analysis_id"].strip()
                        smell_id = row["from"].strip()
                        component_id = row["to"].strip()
                        edge_label = row.get("labelE", "").strip() or "Unknown"

                        # Check selected latest version
                        latest_version = connection.execute(
                            """
                            SELECT 1
                            FROM components
                            WHERE project_id = ?
                              AND analysis_id = ?
                            LIMIT 1
                            """,
                            (project_id, analysis_id),
                        ).fetchone()

                        if latest_version is None:
                            outside_latest_version += 1
                            continue

                        latest_version_edges += 1

                        # Check smell endpoint
                        smell = connection.execute(
                            """
                            SELECT atdi, smell_type
                            FROM smells
                            WHERE project_id = ?
                              AND analysis_id = ?
                              AND smell_id = ?
                            """,
                            (project_id, analysis_id, smell_id),
                        ).fetchone()

                        if smell is None:
                            unmatched_smells += 1
                            atdi = None
                            smell_type = "Unmatched smell"
                        else:
                            matched_smells += 1
                            atdi = smell[0]
                            smell_type = smell[1] or "Unknown"

                        # Check component endpoint
                        component = connection.execute(
                            """
                            SELECT 1
                            FROM components
                            WHERE project_id = ?
                              AND analysis_id = ?
                              AND component_id = ?
                            """,
                            (project_id, analysis_id, component_id),
                        ).fetchone()

                        if component is None:
                            unmatched_components += 1

                            unmatched_by_edge_label[edge_label] += 1
                            unmatched_by_smell_type[smell_type] += 1

                            if atdi is None:
                                unmatched_by_atdi["Unknown"] += 1
                            elif atdi > 10:
                                unmatched_by_atdi["ATDI > 10"] += 1
                            else:
                                unmatched_by_atdi["ATDI <= 10"] += 1

                        else:
                            matched_components += 1

                        if smell is not None and component is not None:
                            fully_matched += 1

                            if atdi > 10:
                                qualifying += 1

                    except (KeyError, AttributeError, TypeError, ValueError):
                        invalid += 1

                    if total % 20000 == 0:
                        print(f"Scanned {total:,} edge rows")

    print("\nLATEST-VERSION EDGE VALIDATION")
    print("=" * 55)

    print("Total edges scanned:", total)
    print("Outside latest versions:", outside_latest_version)
    print("Edges in latest versions:", latest_version_edges)

    print("\nENDPOINT MATCHING")
    print("Matched smells:", matched_smells)
    print("Unmatched smells:", unmatched_smells)
    print("Matched components:", matched_components)
    print("Unmatched components:", unmatched_components)
    print("Fully matched edges:", fully_matched)
    print("Qualifying fully matched edges (ATDI > 10):", qualifying)
    print("Invalid rows:", invalid)

    print("\nUNMATCHED COMPONENTS BY EDGE LABEL")
    for label, count in unmatched_by_edge_label.most_common():
        print(f"{label}: {count:,}")

    print("\nUNMATCHED COMPONENTS BY SMELL TYPE")
    for smell_type, count in unmatched_by_smell_type.most_common():
        print(f"{smell_type}: {count:,}")

    print("\nUNMATCHED COMPONENTS BY ATDI")
    for category, count in unmatched_by_atdi.most_common():
        print(f"{category}: {count:,}")

    if latest_version_edges:
        rate = fully_matched / latest_version_edges * 100
        print(f"\nFull matching rate: {rate:.2f}%")

finally:
    connection.close()
