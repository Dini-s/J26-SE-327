import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]
DB_FILE = BASE_DIR / "data" / "processed" / "arcan" / "arcan_stage4.sqlite"

connection = sqlite3.connect(DB_FILE)

connection.execute("""
    CREATE TABLE IF NOT EXISTS edge_batch (
        project_id TEXT,
        analysis_id TEXT,
        smell_id TEXT,
        component_id TEXT
    )
""")

connection.commit()

tables = connection.execute("""
    SELECT name
    FROM sqlite_master
    WHERE type = 'table'
    ORDER BY name
""").fetchall()

print("DATABASE TABLES")
for table in tables:
    print("-", table[0])

connection.close()
