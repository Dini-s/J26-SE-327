import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]
DB_FILE = BASE_DIR / "data" / "processed" / "arcan" / "arcan_stage4.sqlite"

connection = sqlite3.connect(DB_FILE)

try:
    connection.execute("BEGIN")

    # Find one valid smell and component sharing a project/version.
    sample = connection.execute("""
        SELECT
            s.project_id,
            s.analysis_id,
            s.smell_id,
            c.component_id,
            s.atdi
        FROM smells s
        INNER JOIN components c
          ON c.project_id = s.project_id
         AND c.analysis_id = s.analysis_id
        WHERE s.atdi > 10
        LIMIT 1
    """).fetchone()

    if sample is None:
        raise RuntimeError("No matching test records found.")

    project_id, analysis_id, smell_id, component_id, atdi = sample

    print("TEST RECORD FOUND")
    print("Project:", project_id)
    print("Analysis:", analysis_id)
    print("ATDI:", atdi)

    # Insert one test edge into the staging table.
    connection.execute(
        """
        INSERT INTO edge_batch
        VALUES (?, ?, ?, ?)
    """,
        (project_id, analysis_id, smell_id, component_id),
    )

    # Test the batch aggregation SQL.
    connection.execute("""
        INSERT INTO smell_aggregates
        (project_id, analysis_id, component_id, num_smells, atdi_sum)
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
        WHERE s.atdi > 10
        GROUP BY
            e.project_id,
            e.analysis_id,
            e.component_id
        ON CONFLICT(project_id, analysis_id, component_id)
        DO UPDATE SET
            num_smells = num_smells + excluded.num_smells,
            atdi_sum = atdi_sum + excluded.atdi_sum
    """)

    result = connection.execute(
        """
        SELECT num_smells, atdi_sum
        FROM smell_aggregates
        WHERE project_id = ?
          AND analysis_id = ?
          AND component_id = ?
    """,
        (project_id, analysis_id, component_id),
    ).fetchone()

    print("\nBATCH AGGREGATION RESULT")
    print("Number of smells:", result[0])
    print("ATDI sum:", result[1])

    assert result[0] == 1
    assert abs(result[1] - atdi) < 0.000001

    print("\nSUCCESS: SQLite batch aggregation works.")

finally:
    # Undo all test database changes.
    connection.rollback()
    connection.close()
