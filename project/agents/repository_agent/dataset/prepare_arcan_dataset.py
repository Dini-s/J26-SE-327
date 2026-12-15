import csv
import json
from io import TextIOWrapper
from pathlib import Path
from remotezip import RemoteZip

ZENODO_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

COMPONENTS_FILE = (
    "replication-package/Cochange-AS-study/data/Arcan-components-metrics.csv"
)

BASE_DIR = Path(__file__).resolve().parents[3]

RAW_DIR = BASE_DIR / "data" / "raw" / "arcan"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "arcan"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def identify_latest_versions():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    latest_versions = {}
    total_rows = 0
    invalid_rows = 0

    print("\nSTAGE 2: IDENTIFYING LATEST PROJECT VERSIONS")
    print("-" * 55)

    with RemoteZip(ZENODO_URL) as archive:
        with archive.open(COMPONENTS_FILE) as raw_file:
            text_file = TextIOWrapper(raw_file, encoding="utf-8-sig", newline="")

            reader = csv.DictReader(text_file)

            for row in reader:
                total_rows += 1

                try:
                    project_id = row["project_id"].strip()
                    project_name = row["project_full_name"].strip()
                    analysis_id = int(row["project_analysis_id"])

                    key = f"{project_id}::{project_name}"

                    if (
                        key not in latest_versions
                        or analysis_id > latest_versions[key]["project_analysis_id"]
                    ):
                        latest_versions[key] = {
                            "project_id": project_id,
                            "project_full_name": project_name,
                            "project_analysis_id": analysis_id,
                            "project_version_date": row["project_version_date"],
                        }

                except (ValueError, KeyError, AttributeError):
                    invalid_rows += 1

                if total_rows % 500000 == 0:
                    print(f"Processed {total_rows:,} component rows...")

    output_file = OUTPUT_DIR / "latest_project_versions.json"

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(list(latest_versions.values()), file, indent=2, ensure_ascii=False)

    print("\nSTAGE 2 COMPLETED")
    print("-" * 55)
    print(f"Total component rows scanned: {total_rows:,}")
    print(f"Invalid rows skipped: {invalid_rows:,}")
    print(f"Latest project versions: {len(latest_versions):,}")
    print(f"Saved to: {output_file}")

    return latest_versions


def extract_latest_version_data():

    import time
    import csv
    import json
    from io import TextIOWrapper
    from remotezip import RemoteZip

    smells_file = "replication-package/Cochange-AS-study/data/Arcan-smells-metrics.csv"

    components_file = (
        "replication-package/Cochange-AS-study/data/Arcan-components-metrics.csv"
    )

    versions_file = OUTPUT_DIR / "latest_project_versions.json"

    if not versions_file.exists():
        raise FileNotFoundError("Stage 2 JSON file is missing. Run Stage 2 first.")

    with open(versions_file, "r", encoding="utf-8") as file:
        versions = json.load(file)

    latest_lookup = {
        f"{item['project_id']}::{item['project_full_name']}": str(
            item["project_analysis_id"]
        )
        for item in versions
    }

    output_files = {
        "components": OUTPUT_DIR / "latest_components.csv",
        "smells": OUTPUT_DIR / "latest_smells.csv",
    }

    dataset_files = {"components": components_file, "smells": smells_file}

    results = {}

    print("\nSTAGE 3: EXTRACTING LATEST-VERSION DATA")
    print("-" * 55)
    print(f"Projects selected: {len(latest_lookup):,}")

    for dataset_name in ["components", "smells"]:
        source_file = dataset_files[dataset_name]
        output_file = output_files[dataset_name]

        max_attempts = 5
        success = False

        for attempt in range(1, max_attempts + 1):
            total_rows = 0
            matched_rows = 0

            print(f"\nProcessing {dataset_name} (attempt {attempt}/{max_attempts})...")

            try:
                # Open a fresh remote archive for every attempt.
                with RemoteZip(ZENODO_URL) as archive:
                    with archive.open(source_file) as raw_file:
                        with TextIOWrapper(
                            raw_file, encoding="utf-8-sig", newline=""
                        ) as text_file:
                            reader = csv.DictReader(text_file)

                            with open(
                                output_file, "w", encoding="utf-8", newline=""
                            ) as output:
                                writer = csv.DictWriter(
                                    output, fieldnames=reader.fieldnames
                                )

                                writer.writeheader()

                                for row in reader:
                                    total_rows += 1

                                    key = (
                                        f"{row['project_id'].strip()}::"
                                        f"{row['project_full_name'].strip()}"
                                    )

                                    latest_id = latest_lookup.get(key)

                                    if (
                                        latest_id is not None
                                        and row["project_analysis_id"].strip()
                                        == latest_id
                                    ):
                                        writer.writerow(row)
                                        matched_rows += 1

                                    if total_rows % 500000 == 0:
                                        print(
                                            f"Scanned {total_rows:,} | "
                                            f"Matched {matched_rows:,}"
                                        )

                success = True

                results[dataset_name] = {
                    "total_rows_scanned": total_rows,
                    "latest_version_rows": matched_rows,
                    "output_file": str(output_file),
                    "attempt": attempt,
                }

                print(f"\n{dataset_name.upper()} COMPLETED")
                print(f"Rows scanned: {total_rows:,}")
                print(f"Matched rows: {matched_rows:,}")

                break

            except Exception as error:
                print(f"\nAttempt {attempt} failed: {error}")

                # Remove incomplete output before retrying.
                if output_file.exists():
                    output_file.unlink()

                if attempt < max_attempts:
                    wait_time = 10 * attempt
                    print(f"Retrying in {wait_time} seconds...")
                    time.sleep(wait_time)

                else:
                    raise RuntimeError(
                        f"Could not extract {dataset_name} "
                        f"after {max_attempts} attempts."
                    ) from error

        if not success:
            raise RuntimeError(f"{dataset_name} extraction failed.")

    report_file = OUTPUT_DIR / "stage3_extraction_report.json"

    with open(report_file, "w", encoding="utf-8") as file:
        json.dump(results, file, indent=2)

    print("\nSTAGE 3 COMPLETED")
    print("-" * 55)
    print(f"Report saved: {report_file}")

    return results


if __name__ == "__main__":
    extract_latest_version_data()
