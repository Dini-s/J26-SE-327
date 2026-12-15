import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]

DB_FILE = BASE_DIR / "data" / "processed" / "arcan" / "arcan_stage4.sqlite"

connection = sqlite3.connect(DB_FILE)

projects = [
    ("6", "209"),
    ("20", "236"),
    ("24", "269"),
]

try:
    for project_id, analysis_id in projects:
        print("\n" + "=" * 55)
        print(f"PROJECT {project_id} | ANALYSIS {analysis_id}")
        print("=" * 55)

        rows = connection.execute(
            """
            SELECT component_id, file_path, loc
            FROM components
            WHERE project_id = ?
              AND analysis_id = ?
            ORDER BY component_id
            LIMIT 15
        """,
            (project_id, analysis_id),
        ).fetchall()

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM components
            WHERE project_id = ?
              AND analysis_id = ?
        """,
            (project_id, analysis_id),
        ).fetchone()[0]

        print("Total extracted components:", count)
        print("\nFirst 15 components:")

        for row in rows:
            print(row)

finally:
    connection.close()
