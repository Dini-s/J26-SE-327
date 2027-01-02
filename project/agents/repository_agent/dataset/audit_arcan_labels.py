import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]

CSV_FILE = (
    BASE_DIR / "data" / "processed" / "arcan" / "arcan_component_smell_dataset.csv"
)

chunk_size = 100_000

total = 0
label_mismatches = 0
zero_loc_with_smells = 0
zero_loc_without_smells = 0
smells_without_atdi = 0
atdi_without_smells = 0

print("Auditing Arcan labels and LOC...")

for df in pd.read_csv(CSV_FILE, chunksize=chunk_size):
    total += len(df)

    # Check whether binary labels agree with smell counts
    expected_label = (df["num_smells"] > 0).astype(int)

    label_mismatches += int(
        (df["has_observed_architecture_smell"] != expected_label).sum()
    )

    # Zero-LOC investigation
    zero_loc = df["loc"] == 0

    zero_loc_with_smells += int((zero_loc & (df["num_smells"] > 0)).sum())

    zero_loc_without_smells += int((zero_loc & (df["num_smells"] == 0)).sum())

    # Check smell count and ATDI consistency
    smells_without_atdi += int(
        ((df["num_smells"] > 0) & (df["arcan_atdi_sum"] <= 0)).sum()
    )

    atdi_without_smells += int(
        ((df["num_smells"] == 0) & (df["arcan_atdi_sum"] != 0)).sum()
    )

print("\n========== LABEL AUDIT ==========")
print("Total records:", total)
print("Label mismatches:", label_mismatches)
print("Zero LOC with smells:", zero_loc_with_smells)
print("Zero LOC without smells:", zero_loc_without_smells)
print("Smells without positive ATDI:", smells_without_atdi)
print("ATDI without smells:", atdi_without_smells)

print("\nAudit completed.")
