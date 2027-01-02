from pathlib import Path

# project root
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Arcan replication package
ARCan_ZIP_URL = (
    "https://zenodo.org/api/records/15051564/files/replication-package.zip/content"
)

ARCn_FILES = {
    "smells": ("replication-package/Cochane-AS-study/data/Arcan-smells-metrics.csv"),
    "components": (
        "replication-package/Cochange-AS-study/data/Arcan-components-metrics.csv"
    ),
    "edges": ("replication-package/Cochange-AS-study/data/Arcan-affects-edges.csv"),
}

# output directories
ARCan_OUTPUT_DIR = PROJECT_ROOT / "data" / "processed" / "arcan"

ARCan_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# processing configuration
CHUNK_SIZE = 50_000
ADTI_THRESHOLD = 10

# latest-version dataset
SELECT_LATEST_VERSION = True

# keep original component without qualifying smells
PRESERVE_ZERO_SMELL_COMPONENTS = True
