import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]

INPUT_FILE = (
    BASE_DIR / "data" / "processed" / "arcan" / "arcan_component_smell_dataset.csv"
)

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "arcan"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

FULL_OUTPUT = OUTPUT_DIR / "arcan_benchmark_full.csv"
FILTERED_OUTPUT = OUTPUT_DIR / "arcan_benchmark_loc20.csv"

CHUNK_SIZE = 100_000

total_rows = 0
filtered_rows = 0

# Preserve the complete original dataset.
# Create a separate benchmark with LOC >= 20.
first_chunk = True

for chunk in pd.read_csv(INPUT_FILE, chunksize=CHUNK_SIZE):
    total_rows += len(chunk)

    filtered = chunk[chunk["loc"] >= 20].copy()
    filtered_rows += len(filtered)

    # Append filtered records to a separate file.
    filtered.to_csv(
        FILTERED_OUTPUT,
        mode="w" if first_chunk else "a",
        header=first_chunk,
        index=False,
    )

    first_chunk = False

# Copy the original CSV without modifying it.
# FULL_OUTPUT is a separate, byte-for-byte copy.
import shutil

shutil.copy2(INPUT_FILE, FULL_OUTPUT)

print("\n========== BENCHMARK PREPARATION ==========")
print("Original records:", total_rows)
print("Full benchmark:", FULL_OUTPUT)
print("LOC >= 20 records:", filtered_rows)
print("Filtered benchmark:", FILTERED_OUTPUT)
print("Removed by LOC filter:", total_rows - filtered_rows)
print("\nPreparation completed.")
