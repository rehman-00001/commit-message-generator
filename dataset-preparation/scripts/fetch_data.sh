#!/usr/bin/env bash
# Download and extract the synth data Release asset onto this machine.
#
# Run from the repository root (or anywhere; paths are resolved from here).
# Extract targets: dataset-preparation/outputs/training-pool-v1 and
# dataset-preparation/outputs/synthesised.
#
# Usage:
#   REPO_OWNER=yourname REPO_NAME=commit-message-generator \
#   RELEASE_TAG=v1-data bash dataset-preparation/scripts/fetch_data.sh
#
# All three env vars are optional if the defaults below are overridden, or if
# you already downloaded the tarball locally (pass its path as $1).

set -euo pipefail

REPO_OWNER="${REPO_OWNER:-}"
REPO_NAME="${REPO_NAME:-commit-message-generator}"
RELEASE_TAG="${RELEASE_TAG:-}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TARGET="${ROOT}/dataset-preparation/outputs"

LOCAL_ARCHIVE="${1:-}"

if [ -n "$LOCAL_ARCHIVE" ]; then
  ARCHIVE="$LOCAL_ARCHIVE"
elif [ -n "$REPO_OWNER" ] && [ -n "$RELEASE_TAG" ]; then
  ARCHIVE="${TARGET}/synth-data.tar.gz"
  URL="https://github.com/${REPO_OWNER}/${REPO_NAME}/releases/download/${RELEASE_TAG}/synth-data.tar.gz"
  echo "Downloading ${URL}"
  curl -fL --retry 3 -o "$ARCHIVE" "$URL"
else
  echo "ERROR: pass a local archive path as \$1, or set REPO_OWNER and RELEASE_TAG." >&2
  exit 1
fi

if [ ! -f "$ARCHIVE" ]; then
  echo "ERROR: archive not found: $ARCHIVE" >&2
  exit 1
fi

mkdir -p "$TARGET"
echo "Extracting ${ARCHIVE} -> ${ROOT}/dataset-preparation/"
# Archive paths are relative to dataset-preparation/ (see package_data.sh).
tar -xzf "$ARCHIVE" -C "${ROOT}/dataset-preparation"

echo "Done. Verify with:"
echo "  ls ${TARGET}/training-pool-v1/reports  (candidate shards)"
echo "  ls ${TARGET}/synthesised               (generated outputs)"