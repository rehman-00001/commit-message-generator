#!/usr/bin/env bash
# Package the synth input/output data into a single release asset.
#
# The synth pipeline needs:
#   outputs/training-pool-v1/reports/**/candidate-*.jsonl  (input records)
#   outputs/training-pool-v1/raw/**/                       (input raw diffs)
#   outputs/synthesised/                                   (outputs so far, for --resume)
#
# This script tars ONLY those pieces (preserving relative paths under
# outputs/) so the archive can be extracted straight into dataset-preparation/
# on another machine.  Everything else (repositories/, outputs/raw, reports/,
# reports-unified/) is regenerable and intentionally excluded.
#
# Usage:
#   bash dataset-preparation/scripts/package_data.sh [output.tar.gz]
#
# Then upload the resulting tarball as a GitHub Release asset and run
# fetch_data.sh on the target machine.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUTPUT_DIR="${ROOT}/dataset-preparation/outputs"
OUT_ARCHIVE="${1:-${ROOT}/synth-data.tar.gz}"

for piece in \
  "training-pool-v1/reports" \
  "training-pool-v1/raw" \
  "synthesised"; do
  if [ ! -d "${OUTPUT_DIR}/${piece}" ]; then
    echo "ERROR: missing ${OUTPUT_DIR}/${piece} — run the pipeline first." >&2
    exit 1
  fi
done

echo "Packaging synth data from ${OUTPUT_DIR} -> ${OUT_ARCHIVE}"
echo "  training-pool-v1/reports/  $(du -sh "${OUTPUT_DIR}/training-pool-v1/reports" | cut -f1)"
echo "  training-pool-v1/raw/      $(du -sh "${OUTPUT_DIR}/training-pool-v1/raw" | cut -f1)"
echo "  synthesised/               $(du -sh "${OUTPUT_DIR}/synthesised" | cut -f1)"

# Use -C OUTPUT_DIR so paths are relative to outputs/ (e.g. "training-pool-v1/...").
# One level up in OUTPUT_DIR's parent keeps tar paths identical to the target
# layout (dataset-preparation/outputs/...).
tar -C "${ROOT}/dataset-preparation" -czf "${OUT_ARCHIVE}" \
  outputs/training-pool-v1/reports \
  outputs/training-pool-v1/raw \
  outputs/synthesised

echo "Done: ${OUT_ARCHIVE} ($(du -h "${OUT_ARCHIVE}" | cut -f1))"
echo "Upload it as a GitHub Release asset, then run fetch_data.sh on the target machine."