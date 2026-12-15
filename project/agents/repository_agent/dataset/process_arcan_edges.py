import csv
import json
import sqlite3
import time
from io import TextIOWrapper
from pathlib import Path

from remotezip import RemoteZip

ZENODO_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

EDGES_FILE = "replication-package/Cochange-AS-study/data/Arcan-affects-edges.csv"

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data" / "processed" / "arcan"

COMPONENTS_FILE = DATA_DIR / "latest_components.csv"
SMELLS_FILE = DATA_DIR / "latest_smells.csv"

DB_FILE = DATA_DIR / "arcan_stage4.sqlite"
OUTPUT_FILE = DATA_DIR / "arcan_component_smell_dataset.csv"
REPORT_FILE = DATA_DIR / "stage4_edges_report.json"

ATDI_THRESHOLD = 10
BATCH_SIZE = 5000
MAX_ATTEMPTS = 5


def create_database():
    connection = sqlite3.connect(DB_FILE)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA temp_store=FILE")

    connection.executescript("""
        CREATE TABLE IF NOT EXISTS components (
            project_id TEXT,
            analysis_id TEXT,
            component_id TEXT,
            project_full_name TEXT,
            project_language TEXT,
            version_date TEXT,
            file_path TEXT,
            loc REAL,
            fan_in REAL,
            fan_out REAL,
            PRIMARY KEY (project_id, analysis_id, component_id)
        );

        CREATE TABLE IF NOT EXISTS smells (
            project_id TEXT,
            analysis_id TEXT,
            smell_id TEXT,
            atdi REAL,
            smell_type TEXT,
            severity TEXT,
            PRIMARY KEY (project_id, analysis_id, smell_id)
        );

        CREATE TABLE IF NOT EXISTS smell_aggregates (
            project_id TEXT,
            analysis_id TEXT,
            component_id TEXT,
            num_smells INTEGER DEFAULT 0,
            atdi_sum REAL DEFAULT 0,
            PRIMARY KEY (project_id, analysis_id, component_id)
        );

        CREATE TABLE IF NOT EXISTS edge_batch (
            project_id TEXT,
            analysis_id TEXT,
            smell_id TEXT,
            component_id TEXT
        );
    """)

    connection.commit()
    return connection


def import_components(connection):
    print("\nIMPORTING COMPONENTS")
    count = 0
    batch = []

    with open(COMPONENTS_FILE, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            batch.append(
                (
                    row["project_id"],
                    row["project_analysis_id"],
                    row["component_id"],
                    row["project_full_name"],
                    row["project_language"],
                    row["project_version_date"],
                    row["filePathRelative"],
                    float(row["LOC"] or 0),
                    float(row["FanIn"] or 0),
                    float(row["FanOut"] or 0),
                )
            )

            if len(batch) >= BATCH_SIZE:
                connection.executemany(
                    "INSERT OR REPLACE INTO components VALUES (?,?,?,?,?,?,?,?,?,?)",
                    batch,
                )
                connection.commit()
                count += len(batch)
                batch.clear()
                print(f"Imported {count:,} components")

    if batch:
        connection.executemany(
            "INSERT OR REPLACE INTO components VALUES (?,?,?,?,?,?,?,?,?,?)", batch
        )
        connection.commit()
        count += len(batch)

    print(f"Components imported: {count:,}")


# impor smells
def import_smells(connection):
    print("\nIMPORTING SMELLS")
    count = 0
    batch = []

    with open(SMELLS_FILE, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            try:
                atdi = float(row["ATDI"] or 0)
            except ValueError:
                atdi = 0.0

            batch.append(
                (
                    row["project_id"],
                    row["project_analysis_id"],
                    row["smell_id"],
                    atdi,
                    row["smellType"],
                    row["severity"],
                )
            )

            if len(batch) >= BATCH_SIZE:
                connection.executemany(
                    "INSERT OR REPLACE INTO smells VALUES (?,?,?,?,?,?)", batch
                )
                connection.commit()
                count += len(batch)
                batch.clear()
                print(f"Imported {count:,} smells")

    if batch:
        connection.executemany(
            "INSERT OR REPLACE INTO smells VALUES (?,?,?,?,?,?)", batch
        )
        connection.commit()
        count += len(batch)

    print(f"Smells imported: {count:,}")


def process_edges(connection):
    print("\nPROCESSING ARCAN AFFECTS EDGES")
    print("Using latest-version filtering and SQLite batch joins.")

    total_edges = 0
    latest_version_edges = 0
    outside_latest_version = 0
    matched_edges = 0
    qualifying_edges = 0
    unmatched_smells = 0
    unmatched_components = 0
    invalid_rows = 0

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            connection.execute("DELETE FROM smell_aggregates")
            connection.execute("DELETE FROM edge_batch")
            connection.commit()

            total_edges = 0
            latest_version_edges = 0
            outside_latest_version = 0
            matched_edges = 0
            qualifying_edges = 0
            unmatched_smells = 0
            unmatched_components = 0
            invalid_rows = 0

            batch = []

            def process_batch(batch_rows):
                nonlocal latest_version_edges
                nonlocal outside_latest_version
                nonlocal matched_edges
                nonlocal qualifying_edges
                nonlocal unmatched_smells
                nonlocal unmatched_components

                if not batch_rows:
                    return

                connection.executemany(
                    """
                    INSERT INTO edge_batch
                    (project_id, analysis_id, smell_id, component_id)
                    VALUES (?, ?, ?, ?)
                    """,
                    batch_rows,
                )

                # Identify edges outside the selected latest versions.
                outside_count = connection.execute("""
                    SELECT COUNT(*)
                    FROM edge_batch e
                    WHERE NOT EXISTS (
                        SELECT 1
                        FROM components c
                        WHERE c.project_id = e.project_id
                          AND c.analysis_id = e.analysis_id
                    )
                """).fetchone()[0]

                outside_latest_version += outside_count
                latest_version_edges += len(batch_rows) - outside_count

                # Count unmatched smell endpoints in latest versions.
                unmatched_smells += connection.execute("""
                    SELECT COUNT(*)
                    FROM edge_batch e
                    WHERE EXISTS (
                        SELECT 1
                        FROM components c
                        WHERE c.project_id = e.project_id
                          AND c.analysis_id = e.analysis_id
                    )
                    AND NOT EXISTS (
                        SELECT 1
                        FROM smells s
                        WHERE s.project_id = e.project_id
                          AND s.analysis_id = e.analysis_id
                          AND s.smell_id = e.smell_id
                    )
                """).fetchone()[0]

                # Count unmatched component endpoints in latest versions.
                unmatched_components += connection.execute("""
                    SELECT COUNT(*)
                    FROM edge_batch e
                    WHERE EXISTS (
                        SELECT 1
                        FROM components c
                        WHERE c.project_id = e.project_id
                          AND c.analysis_id = e.analysis_id
                    )
                    AND EXISTS (
                        SELECT 1
                        FROM smells s
                        WHERE s.project_id = e.project_id
                          AND s.analysis_id = e.analysis_id
                          AND s.smell_id = e.smell_id
                    )
                    AND NOT EXISTS (
                        SELECT 1
                        FROM components c
                        WHERE c.project_id = e.project_id
                          AND c.analysis_id = e.analysis_id
                          AND c.component_id = e.component_id
                    )
                """).fetchone()[0]

                # Count fully matched relationships.
                matched_edges += connection.execute("""
                    SELECT COUNT(*)
                    FROM edge_batch e
                    INNER JOIN smells s
                    ON s.project_id = e.project_id
                    AND s.analysis_id = e.analysis_id
                    AND s.smell_id = e.smell_id
                    INNER JOIN components c
                    ON c.project_id = e.project_id
                    AND c.analysis_id = e.analysis_id
                    AND c.component_id = e.component_id
                """).fetchone()[0]

                # Count fully matched relationships with ATDI > threshold.
                qualifying_edges += connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM edge_batch e
                    INNER JOIN smells s
                      ON s.project_id = e.project_id
                     AND s.analysis_id = e.analysis_id
                     AND s.smell_id = e.smell_id
                    INNER JOIN components c
                      ON c.project_id = e.project_id
                     AND c.analysis_id = e.analysis_id
                     AND c.component_id = e.component_id
                    WHERE s.atdi > ?
                """,
                    (ATDI_THRESHOLD,),
                ).fetchone()[0]

                # Aggregate only verified latest-version relationships.
                connection.execute(
                    """
                    INSERT INTO smell_aggregates
                    (
                        project_id,
                        analysis_id,
                        component_id,
                        num_smells,
                        atdi_sum
                    )
                    SELECT
                        e.project_id,
                        e.analysis_id,
                        e.component_id,
                        COUNT(*),
                        SUM(s.atdi)
                    FROM edge_batch e
                    INNER JOIN smells s
                      ON s.project_id = e.project_id
                     AND s.analysis_id = e.analysis_id
                     AND s.smell_id = e.smell_id
                    INNER JOIN components c
                      ON c.project_id = e.project_id
                     AND c.analysis_id = e.analysis_id
                     AND c.component_id = e.component_id
                    WHERE s.atdi > ?
                    GROUP BY
                        e.project_id,
                        e.analysis_id,
                        e.component_id
                    ON CONFLICT(project_id, analysis_id, component_id)
                    DO UPDATE SET
                        num_smells =
                            num_smells + excluded.num_smells,
                        atdi_sum =
                            atdi_sum + excluded.atdi_sum
                """,
                    (ATDI_THRESHOLD,),
                )

                connection.execute("DELETE FROM edge_batch")
                connection.commit()

            with RemoteZip(ZENODO_URL) as archive:
                with archive.open(EDGES_FILE) as raw_file:
                    with TextIOWrapper(
                        raw_file, encoding="utf-8-sig", newline=""
                    ) as text_file:
                        reader = csv.DictReader(text_file)

                        for row in reader:
                            total_edges += 1

                            try:
                                project_id = row["project_id"].strip()
                                analysis_id = row["project_analysis_id"].strip()
                                smell_id = row["from"].strip()
                                component_id = row["to"].strip()

                                if not all(
                                    [project_id, analysis_id, smell_id, component_id]
                                ):
                                    invalid_rows += 1
                                    continue

                                batch.append(
                                    (project_id, analysis_id, smell_id, component_id)
                                )

                            except (KeyError, AttributeError, TypeError):
                                invalid_rows += 1
                                continue

                            if len(batch) >= BATCH_SIZE:
                                process_batch(batch)
                                batch.clear()

                            if total_edges % 500000 == 0:
                                print(
                                    f"Scanned: {total_edges:,} | "
                                    f"Latest-version edges: "
                                    f"{latest_version_edges:,} | "
                                    f"Matched: {matched_edges:,}"
                                )

            if batch:
                process_batch(batch)
                batch.clear()

            print("\nEDGE PROCESSING COMPLETED")
            break

        except Exception as error:
            print(f"\nAttempt {attempt} failed: {error}")

            connection.execute("DELETE FROM smell_aggregates")
            connection.execute("DELETE FROM edge_batch")
            connection.commit()

            if attempt == MAX_ATTEMPTS:
                raise

            print("Retrying after 15 seconds...")
            time.sleep(15)

    return {
        "total_edges_scanned": total_edges,
        "latest_version_edges": latest_version_edges,
        "outside_latest_version_edges": outside_latest_version,
        "matched_edges": matched_edges,
        "qualifying_edges": qualifying_edges,
        "unmatched_smell_edges": unmatched_smells,
        "unmatched_component_edges": unmatched_components,
        "invalid_rows": invalid_rows,
        "atdi_threshold": ATDI_THRESHOLD,
    }


def export_dataset(connection):
    print("\nEXPORTING COMPONENT-LEVEL DATASET")

    sql = """
        SELECT
            c.project_id,
            c.project_full_name,
            c.analysis_id,
            c.version_date,
            c.project_language,
            c.component_id,
            c.file_path,
            c.loc,
            c.fan_in,
            c.fan_out,
            COALESCE(a.num_smells, 0),
            COALESCE(a.atdi_sum, 0),
            CASE
                WHEN COALESCE(a.num_smells, 0) > 0 THEN 1
                ELSE 0
            END
        FROM components c
        LEFT JOIN smell_aggregates a
          ON c.project_id = a.project_id
         AND c.analysis_id = a.analysis_id
         AND c.component_id = a.component_id
    """

    headers = [
        "project_id",
        "project_full_name",
        "project_analysis_id",
        "project_version_date",
        "project_language",
        "component_id",
        "file_path",
        "loc",
        "fan_in",
        "fan_out",
        "num_smells",
        "arcan_atdi_sum",
        "has_observed_architecture_smell",
    ]

    count = 0

    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(headers)

        cursor = connection.execute(sql)

        while True:
            rows = cursor.fetchmany(BATCH_SIZE)

            if not rows:
                break

            writer.writerows(rows)
            count += len(rows)

            print(f"Exported {count:,} components")

    return count


def main():
    print("=" * 65)
    print("ARCAN STAGE 4: EDGE PROCESSING AND COMPONENT MAPPING")
    print("=" * 65)

    if not COMPONENTS_FILE.exists() or not SMELLS_FILE.exists():
        raise FileNotFoundError("Stage 3 CSV files are missing.")

    connection = create_database()

    try:
        import_components(connection)
        import_smells(connection)

        edge_report = process_edges(connection)
        output_rows = export_dataset(connection)

        report = {
            "components_file": str(COMPONENTS_FILE),
            "smells_file": str(SMELLS_FILE),
            "database_file": str(DB_FILE),
            "output_file": str(OUTPUT_FILE),
            "output_component_rows": output_rows,
            **edge_report,
        }

        with open(REPORT_FILE, "w", encoding="utf-8") as file:
            json.dump(report, file, indent=2)

        print("\nSTAGE 4 COMPLETED")
        print("-" * 65)
        print(json.dumps(report, indent=2))

    finally:
        connection.close()


if __name__ == "__main__":
    main()
