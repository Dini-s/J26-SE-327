import csv
import re
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPO = PROJECT_ROOT / "data" / "raw" / "R06_hadoop"
OUTPUT_DIR = PROJECT_ROOT / "data" / "evolution" / "validation"

PACKAGES = [
    "org.apache.hadoop.fs.azure.metrics",
    "org.apache.hadoop.fs.azure.security",
    "org.apache.hadoop.fs.s3a.impl.statistics",
    "org.apache.hadoop.hdfs.server.datanode.web.dtp",
]


def run_git(args, allow_no_match=False):
    result = subprocess.run(
        ["git", "-C", str(REPO), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if allow_no_match and result.returncode == 1:
        return ""
    if result.returncode != 0:
        raise RuntimeError(
            f"Git command failed (exit {result.returncode}):\\n{result.stderr}"
        )
    return result.stdout


def find_exact_package_files(package):
    pattern = rf"^[[:space:]]*package[[:space:]]+{re.escape(package)}[[:space:]]*;"
    output = run_git(
        ["grep", "-n", "-I", "-E", pattern, "HEAD", "--", "*.java"],
        allow_no_match=True,
    )

    matches = []
    for line in output.splitlines():
        # Format: HEAD:path/to/File.java:line_number:matched source line
        parts = line.split(":", 3)
        if len(parts) >= 3 and parts[0] == "HEAD":
            matches.append(parts[1])
    return sorted(set(matches))


def main():
    if not REPO.exists():
        raise FileNotFoundError(f"Repository not found: {REPO}")

    snapshot = run_git(["rev-parse", "--short", "HEAD"]).strip()
    print("VERIFYING CURRENT JAVA PACKAGE OWNERSHIP")
    print("=" * 65)
    print(f"Repository: {REPO}")
    print(f"Snapshot: HEAD ({snapshot})")
    print("Search method: one targeted Git search per package")

    results = []
    for package in PACKAGES:
        print(f"\\nPACKAGE: {package}")
        exact_files = find_exact_package_files(package)
        print(f"Exact source files: {len(exact_files)}")
        for source_file in exact_files[:10]:
            print(f"  {source_file}")

        results.append(
            {
                "repository": "R06_hadoop",
                "package_path": package,
                "exact_source_file_count": len(exact_files),
                "exact_source_files": ";".join(exact_files),
                "verification_snapshot": f"HEAD ({snapshot})",
            }
        )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_file = OUTPUT_DIR / "R06_hadoop_package_ownership_v5.csv"
    with output_file.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)

    print("\\n" + "=" * 65)
    print(f"Saved: {output_file}")


if __name__ == "__main__":
    main()
