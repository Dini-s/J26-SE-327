import csv
from collections import Counter
from io import TextIOWrapper

from remotezip import RemoteZip

ZENODO_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

EDGES_FILE = "replication-package/Cochange-AS-study/data/Arcan-affects-edges.csv"

SAMPLE_SIZE = 100000

seen = set()
duplicates = 0
valid = 0
scanned = 0

try:
    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(EDGES_FILE) as raw_file:
            with TextIOWrapper(raw_file, encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)

                for row in reader:
                    if scanned >= SAMPLE_SIZE:
                        break

                    scanned += 1

                    key = (
                        row["project_id"].strip(),
                        row["project_analysis_id"].strip(),
                        row["from"].strip(),
                        row["to"].strip(),
                    )

                    if not all(key):
                        continue

                    valid += 1

                    if key in seen:
                        duplicates += 1
                    else:
                        seen.add(key)

    print("\nDUPLICATE EDGE DIAGNOSTIC")
    print("=" * 45)
    print("Rows scanned:", scanned)
    print("Valid rows:", valid)
    print("Unique relationships:", len(seen))
    print("Duplicate relationships:", duplicates)

    if valid:
        print(f"Duplicate rate: {duplicates / valid * 100:.2f}%")

except Exception as error:
    print("Diagnostic failed:", error)
