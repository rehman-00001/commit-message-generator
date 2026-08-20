"""Load and downsample the training pool for Teacher LLM synthesis.

The pool is a read-only artifact (D20, D21).  This module streams candidate
records from ``reports/**/candidate-*.jsonl`` and joins them to the raw
sample directories under ``raw/<sample_path>/``.

Design references:
    D20 — stream, never load all 400 K into memory.
    D22 — join key is ``sample_path = <short-slug>/<commit_id>``.
    D23 — ``reports/`` is the primary (richest) input.
    D25 — downsampling: 20 K per code language + all CSS (16 510).
"""

from __future__ import annotations

import json
import logging
import random
from pathlib import Path
from typing import Any, Iterator

from synth import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Candidate shard glob (D23)
# ---------------------------------------------------------------------------
_CANDIDATE_PATTERN = "candidate-*.jsonl"


# ---------------------------------------------------------------------------
# Pool loading
# ---------------------------------------------------------------------------
def load_pool(pool_dir: Path) -> Iterator[dict[str, Any]]:
    """Stream candidate records from ``pool_dir / "reports"``.

    Yields one dict per non-empty JSONL line.  Records are yielded lazily —
    the full pool is never loaded into memory (D20).

    Args:
        pool_dir: Root of the training-pool tree (contains ``reports/``).

    Yields:
        Parsed JSON records from ``candidate-*.jsonl`` shards.

    Raises:
        FileNotFoundError: If no candidate JSONL files are found.
    """
    reports_dir = pool_dir / "reports"
    if not reports_dir.is_dir():
        raise FileNotFoundError(
            f"reports directory not found: {reports_dir} "
            f"(expected candidate shards under {reports_dir}/**/candidate-*.jsonl)"
        )

    shards = sorted(reports_dir.rglob(_CANDIDATE_PATTERN))
    if not shards:
        raise FileNotFoundError(
            f"no {_CANDIDATE_PATTERN!r} shards found under {reports_dir}"
        )

    logger.debug("Found %d candidate shard(s) under %s", len(shards), reports_dir)

    for shard in shards:
        try:
            handle = shard.open("r", encoding="utf-8")
        except OSError as exc:
            raise OSError(f"cannot read candidate shard {shard}: {exc}") from exc

        with handle:
            for line_number, raw_line in enumerate(handle, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                location = f"{shard}:{line_number}"
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    logger.warning("Skipping malformed JSON at %s: %s", location, exc)
                    continue
                if not isinstance(record, dict):
                    logger.warning(
                        "Skipping non-object JSON at %s (got %s)",
                        location,
                        type(record).__name__,
                    )
                    continue
                yield record


# ---------------------------------------------------------------------------
# Ground-truth read
# ---------------------------------------------------------------------------
def read_ground_truth(
    raw_dir: Path,
    sample_path: str,
) -> tuple[bytes, str, dict[str, Any]]:
    """Read the raw diff and commit metadata for one sample.

    Args:
        raw_dir: Root of the raw sample tree (``raw/``).
        sample_path: Join key ``<short-slug>/<commit_id>`` (D22).

    Returns:
        Tuple of ``(diff_bytes, diff_text, commit_json)`` where *diff_bytes*
        is the raw file bytes (used for SHA-256 verification) and *diff_text*
        is the same content lossy-decoded to UTF-8 (used for the prompt and
        the Teacher LLM), and *commit_json* is the parsed ``commit.json``
        object.

    Raises:
        FileNotFoundError: If either ``diff.patch`` or ``commit.json`` is
            missing for the given *sample_path*.
    """
    sample_dir = raw_dir / sample_path
    patch_path = sample_dir / "diff.patch"
    commit_path = sample_dir / "commit.json"

    if not patch_path.is_file():
        raise FileNotFoundError(f"diff.patch not found: {patch_path}")
    if not commit_path.is_file():
        raise FileNotFoundError(f"commit.json not found: {commit_path}")

    try:
        diff_bytes = patch_path.read_bytes()
    except OSError as exc:
        raise OSError(f"cannot read {patch_path}: {exc}") from exc

    # Lossy-decode for the prompt / Teacher LLM.  The SHA-256 verification
    # must use the raw bytes (diff_bytes), never the re-encoded text.
    diff_text = diff_bytes.decode("utf-8", errors="replace")

    try:
        with commit_path.open("r", encoding="utf-8") as fh:
            commit_json: dict[str, Any] = json.load(fh)
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        raise OSError(f"cannot read {commit_path}: {exc}") from exc

    if not isinstance(commit_json, dict):
        raise ValueError(f"commit.json must contain a JSON object: {commit_path}")

    return diff_bytes, diff_text, commit_json


# ---------------------------------------------------------------------------
# Downsampling (D25)
# ---------------------------------------------------------------------------
def downsample(records: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    """Select the locked 236 510-record subset (D25).

    For each supported language:
      * **CSS** — take *all* records (the pool has exactly 16 510).
      * **All other languages** — deterministically select
        ``config.PER_LANGUAGE_TARGET`` (20 000) records via a seeded shuffle.

    Languages with fewer records than the target contribute all available
    records.  The final list is **not** shuffled — the caller decides
    ordering.

    Args:
        records: Full candidate record list (all languages, all repos).
        seed: Integer seed for deterministic per-language selection.

    Returns:
        The selected records (≤ 236 510).
    """
    by_language: dict[str, list[dict[str, Any]]] = {
        lang: [] for lang in config.SUPPORTED_LANGUAGES
    }

    for record in records:
        language = record.get("language")
        if isinstance(language, str) and language in by_language:
            by_language[language].append(record)

    selected: list[dict[str, Any]] = []

    for language in config.SUPPORTED_LANGUAGES:
        group = by_language[language]
        if not group:
            logger.warning("No records found for language %r", language)
            continue

        if language == "CSS":
            # CSS is capped at the full pool (16 510 records, D25).
            selected.extend(group)
            logger.debug(
                "CSS: taking all %d records (cap %d)",
                len(group),
                config.CSS_CAP,
            )
            continue

        # Deterministic per-language selection (D25).
        rng = random.Random(seed)
        shuffled = list(group)
        rng.shuffle(shuffled)
        take = min(config.PER_LANGUAGE_TARGET, len(shuffled))
        selected.extend(shuffled[:take])
        if take < config.PER_LANGUAGE_TARGET:
            logger.warning(
                "%s: only %d records available (target %d)",
                language,
                take,
                config.PER_LANGUAGE_TARGET,
            )

    logger.info(
        "Downsampled to %d records (target %d)",
        len(selected),
        config.TOTAL_TARGET,
    )
    return selected


# ---------------------------------------------------------------------------
# Limit (for smoke tests / small runs)
# ---------------------------------------------------------------------------
def apply_limit(
    records: list[dict[str, Any]],
    limit: int | None,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Return at most *limit* records (seeded shuffle, then truncate).

    If *limit* is ``None`` or ≥ ``len(records)`` the list is returned
    unchanged.

    Args:
        records: Record list.
        limit: Maximum number of records to keep, or ``None`` for no limit.
        seed: Integer seed for the shuffle.

    Returns:
        A (possibly shorter) list of records.
    """
    if limit is None or limit >= len(records):
        return records

    rng = random.Random(seed)
    shuffled = list(records)
    rng.shuffle(shuffled)
    return shuffled[:limit]
