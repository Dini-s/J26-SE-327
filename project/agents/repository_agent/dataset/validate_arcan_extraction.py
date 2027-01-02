import csv
from pathlib import Path
from collections import Counter

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data" / "processed" / "arcan"

FILES = {
    "components": DATA_DIR / "latest_components.csv",
    "smells": DATA_DIR / "latest_smells.csv",
}


def validate_file(name, path):
    print(f"\nVALIDATING {name.upper()}")
    print("-" * 55)

    if not path.exists():
        print(f"ERROR: File not found: {path}")
        return

    total_rows = 0
    projects = set()
    languages = Counter()
    duplicate_ids = 0
    seen_ids = set()
    empty_languages = 0

    with open(path, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        print("Columns:", reader.fieldnames)

        for row in reader:
            total_rows += 1

            project_id = row["project_id"]
            project_name = row["project_full_name"]
            analysis_id = row["project_analysis_id"]

            projects.add((project_id, project_name, analysis_id))

            language = (row["project_language"] or "").strip()

            if language:
                languages[language] += 1
            else:
                empty_languages += 1

            record_id = (
                project_id,
                analysis_id,
                row["component_id"] if name == "components" else row["smell_id"],
            )

            if record_id in seen_ids:
                duplicate_ids += 1
            else:
                seen_ids.add(record_id)

    print(f"Total rows: {total_rows:,}")
    print(f"Unique project-version groups: {len(projects):,}")
    print(f"Duplicate record IDs: {duplicate_ids:,}")
    print(f"Empty language values: {empty_languages:,}")

    print("Language distribution:")
    for language, count in languages.most_common():
        print(f"  {language}: {count:,}")


def main():
    print("=" * 60)
    print("ARCAN EXTRACTION VALIDATION")
    print("=" * 60)

    for name, path in FILES.items():
        validate_file(name, path)

    print("\nVALIDATION FINISHED")


if __name__ == "__main__":
    main()
