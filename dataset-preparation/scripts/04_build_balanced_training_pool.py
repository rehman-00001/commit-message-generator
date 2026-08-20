#!/usr/bin/env python3
"""Build a bounded, quality-filtered, balanced training-candidate pool.

This selector consumes schema-6 unified ``candidates-*.jsonl`` shards. It:

1. removes known low-quality records before allocation;
2. selects at most ``--target-records`` records;
3. fixes feasible language/repository totals under a hard global repository
   cap and a small repository-coverage floor;
4. applies corpus-wide quality-tier, year, and context preferences inside
   those exact language/repository totals; and
5. caps non-code/unsupported-code records as an auxiliary pool.

Every JSONL row is parsed once into a disposable SQLite index. Allocation,
deterministic per-cell ranking, output JSONL writing, and raw-copy lookup all
operate from that index, so the source shards are not parsed repeatedly and
the complete inventory does not need to fit in RAM.

Selected JSON objects are written unchanged. Raw sample directories are not
copied unless ``--copy-raw`` is explicitly supplied. When copying is enabled,
symlinks are rejected and both commit.json and diff.patch are required.

Chunking, teacher validation, target rewriting, and train/eval splitting are
later stages.

Example:

    python3 ./scripts/04_build_balanced_training_pool.py \
      --reports-root ./reports-unified \
      --raw-root ./outputs/raw \
      --output-root ./training-candidates-v1 \
      --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence


DEFAULT_LANGUAGES = (
    "TypeScript",
    "C#",
    "Go",
    "Python",
    "Java",
    "C",
    "C++",
    "JavaScript",
    "Rust",
    "Kotlin",
    "HTML",
    "CSS",
)

DEFAULT_INPUT_PATTERNS = ("candidates-*.jsonl",)
DEFAULT_REQUIRED_FILES = ("commit.json", "diff.patch")
DEFAULT_INVENTORY_SCHEMA_VERSION = 6
DEFAULT_EXPECTED_REPOSITORIES = 89
DEFAULT_TARGET_RECORDS = 400_000
DEFAULT_MAX_CONTEXT_TOKENS = 65_536
DEFAULT_MIN_REPOSITORY_RECORDS = 100

HARD_EXCLUDED_FLAGS = frozenset(
    {
        "empty_original_subject",
        "fixup_or_squash",
        "merge_like_message",
        "whitespace_only",
        "work_in_progress_message",
    }
)

QUALITY_TIER_TARGET_SHARES = {
    "standard": 0.86,
    "dependency": 0.05,
    "lockfile": 0.005,
    "revert_or_release": 0.02,
    "contains_unsupported": 0.01,
    "large_change": 0.05,
    "artifact_dominated": 0.005,
}

CONTEXT_BUCKET_TARGET_SHARES = {
    "0-8k": 0.88,
    "8k-32k": 0.10,
    "32k-64k": 0.02,
}

YEAR_BUCKET_TARGET_SHARES = {
    "pre-2015": 0.05,
    "2015-2019": 0.30,
    "2020-2022": 0.30,
    "2023+": 0.35,
}

PATCH_HASH_KEYS = (
    "patch_sha256",
    "diff_sha256",
    "patch_hash",
    "diff_hash",
)

LANGUAGE_ALIASES = {
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "c#": "C#",
    "csharp": "C#",
    "cs": "C#",
    "go": "Go",
    "golang": "Go",
    "python": "Python",
    "py": "Python",
    "java": "Java",
    "c": "C",
    "c++": "C++",
    "cpp": "C++",
    "cplusplus": "C++",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "rust": "Rust",
    "rs": "Rust",
    "kotlin": "Kotlin",
    "kt": "Kotlin",
    "html": "HTML",
    "htm": "HTML",
    "css": "CSS",
}

AUXILIARY_LANGUAGES = ("non-code", "other-code")
Cell = tuple[str, str, str, str, str, str, str]
Prefix = tuple[str, ...]
AxisTargets = dict[str, dict[str, int]]
AXIS_COLUMNS = {
    "language",
    "repository",
    "quality_tier",
    "context_bucket",
    "year_bucket",
    "primary_domain",
    "message_format",
}


class DatasetError(RuntimeError):
    """Raised for malformed input or an allocation/copy integrity failure."""


@dataclass(frozen=True)
class IngestStats:
    records_read: int
    unique_records: int
    duplicates_skipped: int
    repository_count: int
    quality_eligible_records: int
    quality_excluded_records: int
    exclusion_reasons: dict[str, int]


@dataclass
class _FlowEdge:
    to: int
    reverse: int
    capacity: int


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def nonnegative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def share(value: str) -> float:
    parsed = float(value)
    if not 0.0 < parsed <= 1.0:
        raise argparse.ArgumentTypeError("must be greater than 0 and at most 1")
    return parsed


def auxiliary_share(value: str) -> float:
    parsed = float(value)
    if not 0.0 <= parsed < 1.0:
        raise argparse.ArgumentTypeError("must be at least 0 and less than 1")
    return parsed


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Select a bounded, quality-filtered, language-first subset of "
            "schema-6 unified commit/diff candidates."
        )
    )
    parser.add_argument("--reports-root", type=Path, required=True)
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument(
        "--work-dir",
        type=Path,
        help=(
            "Directory for the disposable SQLite index (default: output "
            "parent). Put this on fast local storage for large inventories."
        ),
    )
    parser.add_argument(
        "--languages",
        default=",".join(DEFAULT_LANGUAGES),
        help="Comma-separated primary languages to balance.",
    )
    parser.add_argument(
        "--target-records",
        type=positive_int,
        default=DEFAULT_TARGET_RECORDS,
        help=(
            "Maximum final candidate count after quality filtering "
            f"(default: {DEFAULT_TARGET_RECORDS:,})."
        ),
    )
    parser.add_argument(
        "--max-language-share",
        type=share,
        default=0.12,
        help=(
            "Maximum share of selected code records from any one language "
            "(default: 0.12)."
        ),
    )
    parser.add_argument(
        "--max-auxiliary-share",
        type=auxiliary_share,
        default=0.12,
        help=(
            "Maximum final-pool share for non-code and unsupported-code records "
            "combined (default: 0.12)."
        ),
    )
    parser.add_argument(
        "--max-repository-share",
        type=share,
        default=0.05,
        help=(
            "Hard global ceiling for any repository's final-pool share; "
            "enforced during allocation (default: 0.05)."
        ),
    )
    parser.add_argument(
        "--min-repository-records",
        type=nonnegative_int,
        default=DEFAULT_MIN_REPOSITORY_RECORDS,
        help=(
            "Reserve up to this many selected records for every repository "
            "with eligible data, subject to inventory and target capacity; "
            f"use 0 to disable (default: {DEFAULT_MIN_REPOSITORY_RECORDS})."
        ),
    )
    parser.add_argument(
        "--max-context-tokens",
        type=positive_int,
        default=DEFAULT_MAX_CONTEXT_TOKENS,
        help=(
            "Exclude records above this total token budget before allocation "
            f"(default: {DEFAULT_MAX_CONTEXT_TOKENS:,})."
        ),
    )
    parser.add_argument(
        "--min-subject-chars",
        type=nonnegative_int,
        default=3,
        help="Exclude non-empty subjects shorter than this (default: 3).",
    )
    parser.add_argument(
        "--max-subject-chars",
        type=positive_int,
        default=200,
        help="Exclude subjects longer than this (default: 200).",
    )
    parser.add_argument(
        "--seed",
        default="commit-message-training-pool-schema6-v2",
        help="Seed for deterministic selection.",
    )
    parser.add_argument(
        "--input-pattern",
        action="append",
        dest="input_patterns",
        help="Recursive JSONL glob to include; repeat for multiple patterns.",
    )
    parser.add_argument(
        "--required-inventory-schema",
        type=nonnegative_int,
        default=DEFAULT_INVENTORY_SCHEMA_VERSION,
        help=(
            "Required corpus_inventory.json schema version; use 0 to disable "
            f"(default: {DEFAULT_INVENTORY_SCHEMA_VERSION})."
        ),
    )
    parser.add_argument(
        "--expected-repositories",
        type=nonnegative_int,
        default=DEFAULT_EXPECTED_REPOSITORIES,
        help=(
            "Fail unless this many repositories are found; use 0 to disable "
            f"(default: {DEFAULT_EXPECTED_REPOSITORIES})."
        ),
    )
    parser.add_argument(
        "--required-file",
        action="append",
        dest="required_files",
        help=(
            "Required regular file when --copy-raw is enabled; repeat for "
            "multiple files (default: commit.json and diff.patch)."
        ),
    )
    parser.add_argument(
        "--shard-size",
        type=positive_int,
        default=1000,
        help="Maximum records per output JSONL shard.",
    )
    parser.add_argument(
        "--workers",
        type=positive_int,
        default=min(16, (os.cpu_count() or 1) + 4),
        help=(
            "Parallel raw-directory copy workers (default: up to 16; use fewer "
            "on HDDs and tune upward only for fast SSD/NVMe storage)."
        ),
    )
    parser.add_argument(
        "--copy-raw",
        action="store_true",
        help=(
            "Copy selected raw sample directories. The default writes manifests "
            "only and leaves ./outputs/raw in place."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute and print the allocation without writing the output tree.",
    )
    return parser.parse_args(argv)


def resolved_directory(path: Path, label: str) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.is_dir():
        raise DatasetError(f"{label} is not a directory: {resolved}")
    return resolved


def ensure_output_is_safe(
    output_root: Path, reports_root: Path, raw_root: Path
) -> None:
    if output_root.exists():
        raise DatasetError(f"output root already exists: {output_root}")
    for source, label in ((reports_root, "reports root"), (raw_root, "raw root")):
        if output_root == source or output_root.is_relative_to(source):
            raise DatasetError(f"output root must not be inside the {label}")


def prepare_work_dir(
    requested: Path | None,
    output_root: Path,
    reports_root: Path,
    raw_root: Path,
) -> Path:
    work_dir = (requested or output_root.parent).expanduser()
    work_dir.mkdir(parents=True, exist_ok=True)
    resolved = work_dir.resolve()
    for source, label in ((reports_root, "reports root"), (raw_root, "raw root")):
        if resolved == source or resolved.is_relative_to(source):
            raise DatasetError(f"work directory must not be inside the {label}")
    return resolved


def discover_shards(reports_root: Path, patterns: Sequence[str]) -> list[Path]:
    found: set[Path] = set()
    for pattern in patterns:
        found.update(
            path.resolve() for path in reports_root.rglob(pattern) if path.is_file()
        )
    shards = sorted(found, key=lambda path: path.as_posix())
    if not shards:
        raise DatasetError(
            f"no JSONL shards found under {reports_root} for {', '.join(patterns)}"
        )
    return shards


def validate_inventory_contract(
    reports_root: Path,
    required_schema_version: int,
) -> dict[str, Any]:
    inventory_path = reports_root / "corpus_inventory.json"
    try:
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DatasetError(f"missing unified inventory: {inventory_path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"cannot read unified inventory {inventory_path}: {exc}") from exc
    if not isinstance(inventory, dict):
        raise DatasetError(f"unified inventory must be a JSON object: {inventory_path}")
    schema_version = inventory.get("schema_version")
    if required_schema_version and schema_version != required_schema_version:
        raise DatasetError(
            f"expected inventory schema {required_schema_version}, "
            f"found {schema_version!r} in {inventory_path}"
        )
    if inventory.get("pipeline_mode") != "unified_single_pass":
        raise DatasetError(
            f"inventory is not unified_single_pass: {inventory_path}"
        )
    if inventory.get("rescue_pass_required") is not False:
        raise DatasetError(
            f"inventory does not explicitly disable the rescue pass: {inventory_path}"
        )
    return inventory


def normalize_sample_path(value: Any, location: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DatasetError(f"{location}: missing or invalid sample_path")
    candidate = value.strip()
    if "\\" in candidate:
        raise DatasetError(f"{location}: sample_path must use '/' separators")
    path = PurePosixPath(candidate)
    if path.is_absolute() or not path.parts or any(part == ".." for part in path.parts):
        raise DatasetError(f"{location}: unsafe sample_path: {candidate!r}")
    normalized = path.as_posix()
    if normalized in {"", "."}:
        raise DatasetError(f"{location}: unsafe sample_path: {candidate!r}")
    return normalized


def record_identity(data: Mapping[str, Any], sample_path: str) -> str:
    for key in PATCH_HASH_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return f"patch:{value.strip().lower()}"
    return f"sample:{sample_path}"


def normalize_language(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return LANGUAGE_ALIASES.get(cleaned.casefold(), cleaned)


def list_language_values(value: Any) -> list[str]:
    def split_one(raw: Any) -> list[str]:
        if not isinstance(raw, str):
            return []
        whole = normalize_language(raw)
        if whole in set(LANGUAGE_ALIASES.values()):
            return [raw]
        # '/' separates tags such as C/C++, while '+' only separates when
        # followed by a letter so the two pluses in C++ remain intact.
        return re.split(r"\+(?=[A-Za-z])|[,|/]", raw)

    if isinstance(value, list):
        raw_values = [
            fragment
            for item in value
            for fragment in split_one(item)
        ]
    elif isinstance(value, str):
        raw_values = split_one(value)
    else:
        return []
    normalized = [normalize_language(item) for item in raw_values]
    return [item for item in normalized if item]


def language_candidates(
    data: Mapping[str, Any], target_languages: frozenset[str]
) -> tuple[str, ...]:
    # Schema 6 already provides a deterministic primary-language label. Do not
    # reassign mixed-language records to whichever language happens to be rare;
    # detected_languages is retained in the unchanged output row for reporting.
    language = normalize_language(data.get("language"))
    if language in target_languages:
        return (language,)
    if language:
        return ("other-code",)
    if list_language_values(data.get("detected_languages")):
        return ("other-code",)
    return ("non-code",)


def collect_flags(data: Mapping[str, Any]) -> set[str]:
    result: set[str] = set()
    for key in ("flags", "warning_flags", "rescue_flags", "audit_flags"):
        value = data.get(key)
        if isinstance(value, list):
            result.update(
                str(item).strip().casefold()
                for item in value
                if str(item).strip()
            )
        elif isinstance(value, str):
            result.update(
                item.strip().casefold()
                for item in re.split(r"[,|+]", value)
                if item.strip()
            )
    return result


def normalized_primary_domain(data: Mapping[str, Any]) -> str:
    value = data.get("primary_domain")
    if isinstance(value, str) and value.strip():
        return value.strip().casefold()
    return "unknown"


def message_format(data: Mapping[str, Any]) -> str:
    return "subject_and_body" if bool(data.get("has_body")) else "subject_only"


def committed_year_bucket(data: Mapping[str, Any]) -> str:
    value = data.get("committed_at")
    if not isinstance(value, str):
        return "unknown"
    match = re.match(r"^(\d{4})-", value.strip())
    if match is None:
        return "unknown"
    year = int(match.group(1))
    if year < 2015:
        return "pre-2015"
    if year <= 2019:
        return "2015-2019"
    if year <= 2022:
        return "2020-2022"
    return "2023+"


def numeric_field(data: Mapping[str, Any], keys: Sequence[str]) -> int | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and value >= 0:
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def total_budget_tokens(data: Mapping[str, Any]) -> int | None:
    return numeric_field(
        data,
        ("total_budget_tokens", "formatted_input_tokens", "diff_tokens"),
    )


def normalized_context_bucket(data: Mapping[str, Any]) -> str:
    explicit = data.get("context_bucket")
    if explicit in {"0-8k", "8k-32k", "32k-64k", "64k-128k"}:
        return str(explicit)
    tokens = total_budget_tokens(data)
    if tokens is None:
        return "unknown"
    if tokens <= 8_192:
        return "0-8k"
    if tokens <= 32_768:
        return "8k-32k"
    if tokens <= 65_536:
        return "32k-64k"
    return "64k-128k"


def quality_exclusion_reasons(
    data: Mapping[str, Any],
    *,
    min_subject_chars: int,
    max_subject_chars: int,
    max_context_tokens: int,
) -> tuple[str, ...]:
    reasons: set[str] = set()
    flags = collect_flags(data)
    reasons.update(f"flag:{flag}" for flag in flags & HARD_EXCLUDED_FLAGS)

    rejection_reasons = data.get("rejection_reasons")
    if isinstance(rejection_reasons, list) and rejection_reasons:
        reasons.add("record_has_rejection_reasons")

    subject = data.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        reasons.add("missing_subject")
    else:
        subject_length = len(subject.strip())
        if subject_length < min_subject_chars:
            reasons.add("subject_too_short")
        if subject_length > max_subject_chars:
            reasons.add("subject_too_long")

    files_changed = numeric_field(data, ("files_changed",))
    ambiguous_files = numeric_field(data, ("ambiguous_artifact_file_count",))
    if (
        files_changed is not None
        and files_changed > 0
        and ambiguous_files is not None
        and ambiguous_files >= files_changed
    ):
        reasons.add("snapshot_or_golden_only")

    budget_tokens = total_budget_tokens(data)
    if budget_tokens is None:
        reasons.add("missing_total_budget_tokens")
    elif budget_tokens > max_context_tokens:
        reasons.add("training_context_limit_exceeded")

    return tuple(sorted(reasons))


def quality_tier(data: Mapping[str, Any]) -> str:
    flags = collect_flags(data)
    if "lockfile_only" in flags:
        return "lockfile"
    if "dependency_update" in flags:
        return "dependency"
    if flags & {"revert_message", "release_message"}:
        return "revert_or_release"
    if "contains_unsupported_code" in flags:
        return "contains_unsupported"
    if flags & {"large_file_count", "large_changed_line_count"}:
        return "large_change"
    if "generated_or_vendored_dominated" in flags:
        return "artifact_dominated"
    return "standard"


def deterministic_rank(seed: str, identity: str) -> str:
    payload = f"{seed}\0{identity}".encode("utf-8")
    return hashlib.blake2b(payload, digest_size=16).hexdigest()


def create_index(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;
        PRAGMA temp_store = FILE;
        PRAGMA cache_size = -262144;
        PRAGMA locking_mode = EXCLUSIVE;

        CREATE TABLE records (
            identity TEXT PRIMARY KEY,
            repository TEXT NOT NULL,
            sample_path TEXT NOT NULL,
            source_shard TEXT NOT NULL,
            source_line INTEGER NOT NULL,
            raw_json TEXT NOT NULL,
            language TEXT NOT NULL,
            quality_tier TEXT NOT NULL,
            context_bucket TEXT NOT NULL,
            year_bucket TEXT NOT NULL,
            primary_domain TEXT NOT NULL,
            message_format TEXT NOT NULL,
            budget_tokens INTEGER,
            eligible INTEGER NOT NULL CHECK (eligible IN (0, 1)),
            exclusion_reasons TEXT NOT NULL,
            rank_hex TEXT NOT NULL,
            selected INTEGER NOT NULL DEFAULT 0
                CHECK (selected IN (0, 1)),
            CHECK (selected = 0 OR eligible = 1)
        ) WITHOUT ROWID;
        """
    )
    return connection


def ingest_inventory(
    connection: sqlite3.Connection,
    shards: Sequence[Path],
    target_languages: frozenset[str],
    seed: str,
    *,
    min_subject_chars: int,
    max_subject_chars: int,
    max_context_tokens: int,
) -> IngestStats:
    insert_sql = """
        INSERT OR IGNORE INTO records (
            identity,
            repository,
            sample_path,
            source_shard,
            source_line,
            raw_json,
            language,
            quality_tier,
            context_bucket,
            year_bucket,
            primary_domain,
            message_format,
            budget_tokens,
            eligible,
            exclusion_reasons,
            rank_hex
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    batch: list[tuple[Any, ...]] = []
    records_read = 0

    connection.execute("BEGIN")
    try:
        for shard in shards:
            try:
                handle = shard.open("r", encoding="utf-8")
            except OSError as exc:
                raise DatasetError(f"cannot read {shard}: {exc}") from exc

            with handle:
                for line_number, raw_line in enumerate(handle, start=1):
                    raw_json = raw_line.strip()
                    if not raw_json:
                        continue
                    location = f"{shard}:{line_number}"
                    try:
                        data = json.loads(raw_json)
                    except json.JSONDecodeError as exc:
                        raise DatasetError(f"{location}: invalid JSON: {exc}") from exc
                    if not isinstance(data, dict):
                        raise DatasetError(
                            f"{location}: JSONL record must be an object"
                        )

                    repository_value = data.get("repository")
                    if (
                        not isinstance(repository_value, str)
                        or not repository_value.strip()
                    ):
                        raise DatasetError(
                            f"{location}: missing or invalid repository"
                        )
                    repository = repository_value.strip()
                    sample_path = normalize_sample_path(
                        data.get("sample_path"), location
                    )
                    identity = record_identity(data, sample_path)
                    language = language_candidates(data, target_languages)[0]
                    exclusion_reasons = quality_exclusion_reasons(
                        data,
                        min_subject_chars=min_subject_chars,
                        max_subject_chars=max_subject_chars,
                        max_context_tokens=max_context_tokens,
                    )
                    batch.append(
                        (
                            identity,
                            repository,
                            sample_path,
                            str(shard),
                            line_number,
                            raw_json,
                            language,
                            quality_tier(data),
                            normalized_context_bucket(data),
                            committed_year_bucket(data),
                            normalized_primary_domain(data),
                            message_format(data),
                            total_budget_tokens(data),
                            int(not exclusion_reasons),
                            json.dumps(exclusion_reasons),
                            deterministic_rank(seed, identity),
                        )
                    )
                    records_read += 1

                    if len(batch) >= 5_000:
                        connection.executemany(insert_sql, batch)
                        batch.clear()
                    if records_read % 100_000 == 0:
                        log(f"Indexed {records_read:,} inventory records")

        if batch:
            connection.executemany(insert_sql, batch)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise

    unique_records = int(
        connection.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    )
    repository_count = int(
        connection.execute(
            "SELECT COUNT(DISTINCT repository) FROM records"
        ).fetchone()[0]
    )
    quality_eligible_records = int(
        connection.execute(
            "SELECT COUNT(*) FROM records WHERE eligible = 1"
        ).fetchone()[0]
    )
    quality_excluded_records = unique_records - quality_eligible_records
    exclusion_reasons: Counter[str] = Counter()
    for row in connection.execute(
        "SELECT exclusion_reasons FROM records WHERE eligible = 0"
    ):
        for reason in json.loads(str(row["exclusion_reasons"])):
            exclusion_reasons[str(reason)] += 1
    stats = IngestStats(
        records_read=records_read,
        unique_records=unique_records,
        duplicates_skipped=records_read - unique_records,
        repository_count=repository_count,
        quality_eligible_records=quality_eligible_records,
        quality_excluded_records=quality_excluded_records,
        exclusion_reasons=dict(sorted(exclusion_reasons.items())),
    )
    log(
        f"Indexed {stats.unique_records:,} unique records in one JSONL pass "
        f"({stats.duplicates_skipped:,} duplicates skipped); "
        f"{stats.quality_eligible_records:,} passed quality filters"
    )
    return stats


def create_query_indexes(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE INDEX records_cell_rank_idx ON records (
            eligible,
            language,
            repository,
            quality_tier,
            context_bucket,
            year_bucket,
            primary_domain,
            message_format,
            rank_hex,
            identity
        );
        CREATE INDEX records_selected_idx ON records (selected, eligible);
        ANALYZE;
        """
    )


def inventory_cells(connection: sqlite3.Connection) -> Counter[Cell]:
    cells: Counter[Cell] = Counter()
    for row in connection.execute(
        """
        SELECT
            language,
            repository,
            quality_tier,
            context_bucket,
            year_bucket,
            primary_domain,
            message_format,
            COUNT(*) AS record_count
        FROM records
        WHERE eligible = 1
        GROUP BY
            language,
            repository,
            quality_tier,
            context_bucket,
            year_bucket,
            primary_domain,
            message_format
        """
    ):
        cell: Cell = (
            str(row["language"]),
            str(row["repository"]),
            str(row["quality_tier"]),
            str(row["context_bucket"]),
            str(row["year_bucket"]),
            str(row["primary_domain"]),
            str(row["message_format"]),
        )
        cells[cell] = int(row["record_count"])
    return cells


def aggregate_axis(counts: Mapping[Cell, int], index: int) -> Counter[str]:
    result: Counter[str] = Counter()
    for cell, count in counts.items():
        result[cell[index]] += count
    return result


def fair_allocate(availability: Mapping[str, int], total: int) -> dict[str, int]:
    available_total = sum(availability.values())
    if total < 0 or total > available_total:
        raise DatasetError(
            f"cannot allocate {total} records from {available_total} available"
        )
    if total == 0:
        return {key: 0 for key in availability}

    low, high = 0, max(availability.values(), default=0)
    while low < high:
        middle = (low + high + 1) // 2
        used = sum(min(count, middle) for count in availability.values())
        if used <= total:
            low = middle
        else:
            high = middle - 1

    allocation = {
        key: min(count, low) for key, count in availability.items()
    }
    remaining = total - sum(allocation.values())
    expandable = sorted(
        key for key, count in availability.items() if allocation[key] < count
    )
    if remaining > len(expandable):
        raise DatasetError("internal water-filling allocation error")
    for key in expandable[:remaining]:
        allocation[key] += 1
    return allocation


def weighted_allocate(
    availability: Mapping[str, int],
    total: int,
    weights: Mapping[str, float],
) -> dict[str, int]:
    available_total = sum(availability.values())
    if total < 0 or total > available_total:
        raise DatasetError(
            f"cannot allocate {total} weighted records from "
            f"{available_total} available"
        )
    allocation = {key: 0 for key in availability}
    remaining = total
    while remaining:
        active = [
            key
            for key, available in availability.items()
            if allocation[key] < available
        ]
        if not active:
            raise DatasetError("internal weighted allocation capacity error")
        weight_total = sum(max(0.0, weights.get(key, 0.0)) for key in active)
        if weight_total == 0.0:
            capacity = {
                key: availability[key] - allocation[key] for key in active
            }
            fallback = fair_allocate(capacity, remaining)
            for key, count in fallback.items():
                allocation[key] += count
            break

        grants: dict[str, int] = {}
        for key in active:
            capacity = availability[key] - allocation[key]
            ideal = remaining * max(0.0, weights.get(key, 0.0)) / weight_total
            grants[key] = min(capacity, math.floor(ideal))
        granted = sum(grants.values())
        if granted == 0:
            selected_key = min(
                active,
                key=lambda key: (-weights.get(key, 0.0), key),
            )
            grants[selected_key] = 1
            granted = 1
        for key, count in grants.items():
            allocation[key] += count
        remaining -= granted
    return allocation


def bounded_language_targets(
    availability: Mapping[str, int],
    total: int,
    max_share: float,
) -> dict[str, int]:
    missing = [language for language, count in availability.items() if count <= 0]
    if missing:
        raise DatasetError(
            "configured languages with no quality-eligible records: "
            + ", ".join(missing)
        )
    capacity_per_language = math.floor(total * max_share)
    capacities = {
        language: min(count, capacity_per_language)
        for language, count in availability.items()
    }
    if sum(capacities.values()) < total:
        raise DatasetError(
            f"cannot allocate {total:,} code records under the "
            f"{max_share:.2%} language ceiling; capacity is "
            f"{sum(capacities.values()):,}"
        )
    return fair_allocate(capacities, total)


def _add_flow_edge(
    graph: list[list[_FlowEdge]],
    source: int,
    destination: int,
    capacity: int,
) -> int:
    forward_index = len(graph[source])
    reverse_index = len(graph[destination])
    graph[source].append(
        _FlowEdge(destination, reverse_index, capacity)
    )
    graph[destination].append(_FlowEdge(source, forward_index, 0))
    return forward_index


def _augment_max_flow(
    graph: list[list[_FlowEdge]],
    source: int,
    sink: int,
    limit: int,
) -> int:
    added_flow = 0
    while added_flow < limit:
        levels = [-1] * len(graph)
        levels[source] = 0
        queue = deque([source])
        while queue:
            node = queue.popleft()
            for edge in graph[node]:
                if edge.capacity > 0 and levels[edge.to] < 0:
                    levels[edge.to] = levels[node] + 1
                    queue.append(edge.to)
        if levels[sink] < 0:
            break

        next_edges = [0] * len(graph)

        def send(node: int, amount: int) -> int:
            if node == sink:
                return amount
            while next_edges[node] < len(graph[node]):
                edge = graph[node][next_edges[node]]
                if edge.capacity > 0 and levels[edge.to] == levels[node] + 1:
                    sent = send(edge.to, min(amount, edge.capacity))
                    if sent:
                        edge.capacity -= sent
                        graph[edge.to][edge.reverse].capacity += sent
                        return sent
                next_edges[node] += 1
            return 0

        while added_flow < limit:
            sent = send(source, limit - added_flow)
            if sent == 0:
                break
            added_flow += sent
    return added_flow


def _used_capacity(
    graph: list[list[_FlowEdge]],
    reference: tuple[int, int, int],
) -> int:
    node, edge_index, original_capacity = reference
    return original_capacity - graph[node][edge_index].capacity


def _stable_flow_key(
    seed: str,
    prefix: Sequence[str],
    value: str,
) -> tuple[bytes, str]:
    payload = "\x1f".join((seed, *prefix, value)).encode("utf-8")
    return hashlib.sha256(payload).digest(), value


def ranked_fair_allocate(
    availability: Mapping[str, int],
    total: int,
    seed: str,
    prefix: Sequence[str],
) -> dict[str, int]:
    """Water-fill fairly, using a seeded tie-break instead of name order."""
    available_total = sum(availability.values())
    if total < 0 or total > available_total:
        raise DatasetError(
            f"cannot allocate {total} records from {available_total} available"
        )
    if total == 0:
        return {key: 0 for key in availability}

    low, high = 0, max(availability.values(), default=0)
    while low < high:
        middle = (low + high + 1) // 2
        used = sum(min(count, middle) for count in availability.values())
        if used <= total:
            low = middle
        else:
            high = middle - 1

    allocation = {
        key: min(count, low) for key, count in availability.items()
    }
    remaining = total - sum(allocation.values())
    expandable = sorted(
        (
            key
            for key, count in availability.items()
            if allocation[key] < count
        ),
        key=lambda key: _stable_flow_key(seed, prefix, key),
    )
    if remaining > len(expandable):
        raise DatasetError("internal ranked water-filling allocation error")
    for key in expandable[:remaining]:
        allocation[key] += 1
    return allocation


def _language_repository_flow(
    availability: Mapping[str, Mapping[str, int]],
    language_targets: Mapping[str, int],
    repository_cap: int,
) -> tuple[int, dict[tuple[str, str], int]]:
    """Solve exact language demands under one shared cap per repository."""
    languages = sorted(
        language
        for language, target in language_targets.items()
        if target > 0
    )
    repositories = sorted(
        {
            repository
            for language in languages
            for repository, count in availability.get(language, {}).items()
            if count > 0
        }
    )
    source = 0
    language_nodes = {
        language: index + 1 for index, language in enumerate(languages)
    }
    repository_offset = 1 + len(languages)
    repository_nodes = {
        repository: repository_offset + index
        for index, repository in enumerate(repositories)
    }
    sink = repository_offset + len(repositories)
    graph: list[list[_FlowEdge]] = [[] for _ in range(sink + 1)]
    edge_references: dict[
        tuple[str, str], tuple[int, int, int]
    ] = {}

    for language in languages:
        _add_flow_edge(
            graph,
            source,
            language_nodes[language],
            language_targets[language],
        )
        for repository, count in sorted(
            availability.get(language, {}).items()
        ):
            if count <= 0:
                continue
            node = language_nodes[language]
            edge_index = _add_flow_edge(
                graph,
                node,
                repository_nodes[repository],
                count,
            )
            edge_references[(language, repository)] = (
                node,
                edge_index,
                count,
            )

    for repository in repositories:
        _add_flow_edge(
            graph,
            repository_nodes[repository],
            sink,
            repository_cap,
        )

    target_total = sum(language_targets.values())
    total_flow = _augment_max_flow(graph, source, sink, target_total)

    allocations: dict[tuple[str, str], int] = {}
    for key, (node, edge_index, original_capacity) in edge_references.items():
        selected = _used_capacity(
            graph, (node, edge_index, original_capacity)
        )
        if selected:
            allocations[key] = selected
    return total_flow, allocations


def _minimum_required_repository_cap(
    availability: Mapping[str, Mapping[str, int]],
    language_targets: Mapping[str, int],
) -> int:
    total = sum(language_targets.values())
    repositories = {
        repository
        for language, target in language_targets.items()
        if target > 0
        for repository, count in availability.get(language, {}).items()
        if count > 0
    }
    lower_bound = max(1, math.ceil(total / len(repositories)))
    low, high = lower_bound, total
    while low < high:
        middle = (low + high) // 2
        possible, _ = _language_repository_flow(
            availability,
            language_targets,
            middle,
        )
        if possible == total:
            high = middle
        else:
            low = middle + 1
    return low


def fair_language_repository_targets(
    availability: Mapping[str, Mapping[str, int]],
    language_targets: Mapping[str, int],
    max_repository_share: float,
    min_repository_records: int,
    seed: str,
) -> dict[tuple[str, str], int]:
    """Allocate exact language totals under repository floors and ceilings.

    The allocation is solved as one feasible circulation. This is important:
    reserving repository floors separately can consume the wrong language and
    make an otherwise feasible capped allocation appear impossible.
    """
    languages = sorted(
        language
        for language, target in language_targets.items()
        if target > 0
    )
    total = sum(language_targets.values())
    if total == 0:
        return {}
    repositories = sorted(
        {
            repository
            for language in languages
            for repository, count in availability.get(language, {}).items()
            if count > 0
        }
    )
    if not repositories:
        raise DatasetError("no repositories can satisfy the language targets")

    repository_cap = math.floor(total * max_repository_share)
    if repository_cap <= 0:
        raise DatasetError(
            f"--max-repository-share {max_repository_share:.2%} permits zero "
            f"records per repository for a {total:,}-record pool"
        )

    possible, _ = _language_repository_flow(
        availability,
        language_targets,
        repository_cap,
    )
    if possible != total:
        minimum_cap = _minimum_required_repository_cap(
            availability, language_targets
        )
        required_share = minimum_cap / total
        raise DatasetError(
            f"cannot allocate {total:,} records under the global "
            f"{max_repository_share:.2%} repository ceiling "
            f"({repository_cap:,} records); the language/repository "
            f"distribution requires at least {minimum_cap:,} records "
            f"({required_share:.2%}) from one repository"
        )

    repository_availability: Counter[str] = Counter()
    for language in languages:
        repository_availability.update(availability.get(language, {}))
    effective_minimum = min(
        min_repository_records,
        total // len(repositories),
        repository_cap,
    )
    repository_minimums = {
        repository: min(
            effective_minimum,
            repository_availability[repository],
        )
        for repository in repositories
    }

    source = 0
    language_nodes = {
        language: index + 1 for index, language in enumerate(languages)
    }
    repository_offset = 1 + len(languages)
    repository_nodes = {
        repository: repository_offset + index
        for index, repository in enumerate(repositories)
    }
    sink = repository_offset + len(repositories)
    super_source = sink + 1
    super_sink = sink + 2
    graph: list[list[_FlowEdge]] = [[] for _ in range(super_sink + 1)]
    balance = [0] * (sink + 1)
    references: dict[
        tuple[str, str], list[tuple[int, int, int]]
    ] = defaultdict(list)

    def add_lower_bound_edge(
        start: int,
        end: int,
        lower: int,
        upper: int,
    ) -> tuple[int, int, int]:
        if lower < 0 or upper < lower:
            raise DatasetError("internal invalid flow bound")
        capacity = upper - lower
        edge_index = _add_flow_edge(graph, start, end, capacity)
        balance[start] -= lower
        balance[end] += lower
        return start, edge_index, capacity

    for language in languages:
        add_lower_bound_edge(
            source,
            language_nodes[language],
            language_targets[language],
            language_targets[language],
        )

    preferred_by_language: dict[str, dict[str, int]] = {}
    repository_orders: dict[str, list[str]] = {}
    for language in languages:
        row_availability = availability.get(language, {})
        if language_targets[language] > sum(row_availability.values()):
            raise DatasetError(
                f"repository capacity is too small for language {language}"
            )
        preferred_by_language[language] = ranked_fair_allocate(
            row_availability,
            language_targets[language],
            seed,
            ("language_repository", language),
        )
        repository_orders[language] = sorted(
            (
                repository
                for repository, count in row_availability.items()
                if count > 0
            ),
            key=lambda value: _stable_flow_key(
                seed,
                ("language_repository", language),
                value,
            ),
        )

    # Add preferred edges before overflow edges so deterministic max-flow
    # retains the water-filled repository distribution whenever constraints
    # allow it.
    for language in languages:
        node = language_nodes[language]
        for repository in repository_orders[language]:
            preferred = preferred_by_language[language].get(repository, 0)
            if preferred:
                reference = add_lower_bound_edge(
                    node,
                    repository_nodes[repository],
                    0,
                    preferred,
                )
                references[(language, repository)].append(reference)
    for language in languages:
        node = language_nodes[language]
        for repository in repository_orders[language]:
            extra = (
                availability[language][repository]
                - preferred_by_language[language].get(repository, 0)
            )
            if extra:
                reference = add_lower_bound_edge(
                    node,
                    repository_nodes[repository],
                    0,
                    extra,
                )
                references[(language, repository)].append(reference)

    for repository in repositories:
        add_lower_bound_edge(
            repository_nodes[repository],
            sink,
            repository_minimums[repository],
            repository_cap,
        )
    add_lower_bound_edge(sink, source, 0, total)

    required_flow = 0
    for node, node_balance in enumerate(balance):
        if node_balance > 0:
            _add_flow_edge(
                graph,
                super_source,
                node,
                node_balance,
            )
            required_flow += node_balance
        elif node_balance < 0:
            _add_flow_edge(
                graph,
                node,
                super_sink,
                -node_balance,
            )
    selected = _augment_max_flow(
        graph,
        super_source,
        super_sink,
        required_flow,
    )
    if selected != required_flow:
        raise DatasetError(
            f"cannot reserve --min-repository-records="
            f"{min_repository_records} while preserving the language "
            "targets and repository ceiling; lower the minimum or use 0 "
            "to disable it"
        )

    allocation: dict[tuple[str, str], int] = {}
    for key, edge_references in references.items():
        count = sum(
            _used_capacity(graph, reference)
            for reference in edge_references
        )
        if count:
            allocation[key] = count

    for language in languages:
        actual = sum(
            count
            for (candidate_language, _), count in allocation.items()
            if candidate_language == language
        )
        if actual != language_targets[language]:
            raise DatasetError("internal language/repository total mismatch")
    repository_totals: Counter[str] = Counter()
    for (_, repository), count in allocation.items():
        repository_totals[repository] += count
    if max(repository_totals.values(), default=0) > repository_cap:
        raise DatasetError("internal repository cap allocation error")
    for repository, minimum in repository_minimums.items():
        if repository_totals[repository] < minimum:
            raise DatasetError("internal repository minimum allocation error")
    return allocation


def allocate_weighted_axis(
    row_targets: Mapping[Prefix, int],
    availability: Mapping[Prefix, Mapping[str, int]],
    weights: Mapping[str, float],
    axis_name: str,
    seed: str,
) -> tuple[dict[Prefix, int], dict[str, int]]:
    """Allocate one axis globally while retaining exact parent-row totals."""
    rows = sorted(row for row, target in row_targets.items() if target > 0)
    total = sum(row_targets.values())
    global_availability: Counter[str] = Counter()
    for row in rows:
        row_availability = availability.get(row, {})
        if row_targets[row] > sum(row_availability.values()):
            raise DatasetError(
                f"{axis_name} capacity is too small for parent {row}"
            )
        global_availability.update(row_availability)
    desired_targets = weighted_allocate(
        global_availability,
        total,
        weights,
    )
    categories = sorted(global_availability)

    source = 0
    row_nodes = {row: index + 1 for index, row in enumerate(rows)}
    category_offset = 1 + len(rows)
    category_nodes = {
        category: category_offset + index
        for index, category in enumerate(categories)
    }
    sink = category_offset + len(categories)
    graph: list[list[_FlowEdge]] = [[] for _ in range(sink + 1)]
    references: dict[
        tuple[Prefix, str], list[tuple[int, int, int]]
    ] = defaultdict(list)
    preferred_by_row: dict[Prefix, dict[str, int]] = {}

    for row in rows:
        _add_flow_edge(
            graph, source, row_nodes[row], row_targets[row]
        )
        preferred_by_row[row] = weighted_allocate(
            availability[row],
            row_targets[row],
            weights,
        )
        for category in sorted(
            availability[row],
            key=lambda value: _stable_flow_key(
                seed, (axis_name, *row), value
            ),
        ):
            count = preferred_by_row[row].get(category, 0)
            if count <= 0:
                continue
            node = row_nodes[row]
            edge_index = _add_flow_edge(
                graph,
                node,
                category_nodes[category],
                count,
            )
            references[(row, category)].append((node, edge_index, count))

    for category in categories:
        preferred = desired_targets.get(category, 0)
        if preferred:
            _add_flow_edge(
                graph,
                category_nodes[category],
                sink,
                preferred,
            )

    selected = _augment_max_flow(graph, source, sink, total)
    if selected < total:
        for row in rows:
            node = row_nodes[row]
            for category in sorted(
                availability[row],
                key=lambda value: _stable_flow_key(
                    seed, (axis_name, "extra", *row), value
                ),
            ):
                extra = (
                    availability[row][category]
                    - preferred_by_row[row].get(category, 0)
                )
                if extra:
                    edge_index = _add_flow_edge(
                        graph,
                        node,
                        category_nodes[category],
                        extra,
                    )
                    references[(row, category)].append(
                        (node, edge_index, extra)
                    )
        selected += _augment_max_flow(
            graph, source, sink, total - selected
        )
    if selected < total:
        for category in categories:
            extra = (
                global_availability[category]
                - desired_targets.get(category, 0)
            )
            if extra:
                _add_flow_edge(
                    graph,
                    category_nodes[category],
                    sink,
                    extra,
                )
        selected += _augment_max_flow(
            graph, source, sink, total - selected
        )
    if selected != total:
        raise DatasetError(f"internal {axis_name} flow allocation error")

    child_targets: dict[Prefix, int] = {}
    effective_targets: Counter[str] = Counter()
    for (row, category), edge_references in references.items():
        count = sum(
            _used_capacity(graph, reference)
            for reference in edge_references
        )
        if count:
            child_targets[(*row, category)] = count
            effective_targets[category] += count
    for row in rows:
        actual = sum(
            count
            for child, count in child_targets.items()
            if child[:-1] == row
        )
        if actual != row_targets[row]:
            raise DatasetError(f"internal {axis_name} parent total mismatch")
    return child_targets, dict(sorted(effective_targets.items()))


def build_cell_quotas(
    cells: Mapping[Cell, int],
    target_languages: Sequence[str],
    max_language_share: float,
    max_auxiliary_share: float,
    max_repository_share: float,
    min_repository_records: int,
    target_records: int,
    seed: str,
) -> tuple[dict[Cell, int], AxisTargets]:
    by_language = aggregate_axis(cells, 0)
    code_availability = {
        language: by_language.get(language, 0)
        for language in target_languages
    }
    auxiliary_availability = {
        language: by_language.get(language, 0)
        for language in AUXILIARY_LANGUAGES
    }
    eligible_total = sum(by_language.values())
    final_target = min(target_records, eligible_total)
    auxiliary_cap = math.floor(final_target * max_auxiliary_share)
    auxiliary_target_total = min(
        sum(auxiliary_availability.values()), auxiliary_cap
    )
    code_target = min(
        sum(code_availability.values()),
        final_target - auxiliary_target_total,
    )
    final_target = code_target + auxiliary_target_total
    language_targets = bounded_language_targets(
        code_availability,
        code_target,
        max_language_share,
    )
    language_targets.update(
        fair_allocate(auxiliary_availability, auxiliary_target_total)
    )

    repo_counts_by_language: dict[str, Counter[str]] = defaultdict(Counter)
    quality_counts_by_language_repository: dict[
        Prefix, Counter[str]
    ] = defaultdict(Counter)
    year_counts_by_language_repository_quality: dict[
        Prefix, Counter[str]
    ] = defaultdict(Counter)
    context_counts_by_language_repository_quality_year: dict[
        Prefix, Counter[str]
    ] = defaultdict(Counter)
    domain_counts_by_prefix: dict[
        Prefix, Counter[str]
    ] = defaultdict(Counter)
    format_counts_by_prefix_domain: dict[
        Prefix, Counter[str]
    ] = defaultdict(Counter)

    for (
        language,
        repository,
        tier,
        context_bucket,
        year_bucket,
        domain,
        format_name,
    ), count in cells.items():
        repo_counts_by_language[language][repository] += count
        quality_counts_by_language_repository[
            (language, repository)
        ][tier] += count
        year_counts_by_language_repository_quality[
            (language, repository, tier)
        ][year_bucket] += count
        context_counts_by_language_repository_quality_year[
            (language, repository, tier, year_bucket)
        ][context_bucket] += count
        prefix = (
            language,
            repository,
            tier,
            year_bucket,
            context_bucket,
        )
        domain_counts_by_prefix[prefix][domain] += count
        format_counts_by_prefix_domain[
            (*prefix, domain)
        ][format_name] += count

    language_repository_targets = fair_language_repository_targets(
        repo_counts_by_language,
        language_targets,
        max_repository_share,
        min_repository_records,
        seed,
    )
    language_repository_quality_targets, quality_targets = (
        allocate_weighted_axis(
            language_repository_targets,
            quality_counts_by_language_repository,
            QUALITY_TIER_TARGET_SHARES,
            "quality_tier",
            seed,
        )
    )
    language_repository_quality_year_targets, year_targets = (
        allocate_weighted_axis(
            language_repository_quality_targets,
            year_counts_by_language_repository_quality,
            YEAR_BUCKET_TARGET_SHARES,
            "year_bucket",
            seed,
        )
    )
    (
        language_repository_quality_year_context_targets,
        context_targets,
    ) = allocate_weighted_axis(
        language_repository_quality_year_targets,
        context_counts_by_language_repository_quality_year,
        CONTEXT_BUCKET_TARGET_SHARES,
        "context_bucket",
        seed,
    )

    quotas: dict[Cell, int] = {}
    for prefix, prefix_target in sorted(
        language_repository_quality_year_context_targets.items()
    ):
        domain_targets = fair_allocate(
            domain_counts_by_prefix[prefix],
            prefix_target,
        )
        for domain, domain_target in sorted(domain_targets.items()):
            if domain_target == 0:
                continue
            format_targets = fair_allocate(
                format_counts_by_prefix_domain[(*prefix, domain)],
                domain_target,
            )
            for format_name, format_target in sorted(format_targets.items()):
                if format_target:
                    (
                        language,
                        repository,
                        tier,
                        year_bucket,
                        context_bucket,
                    ) = prefix
                    cell: Cell = (
                        language,
                        repository,
                        tier,
                        context_bucket,
                        year_bucket,
                        domain,
                        format_name,
                    )
                    quotas[cell] = format_target

    if sum(quotas.values()) != final_target:
        raise DatasetError("internal hierarchical allocation total mismatch")
    for cell, quota in quotas.items():
        if quota > cells.get(cell, 0):
            raise DatasetError(f"allocation exceeds availability for {cell}")
    axis_targets: AxisTargets = {
        "language": dict(sorted(language_targets.items())),
        "quality_tier": quality_targets,
        "context_bucket": context_targets,
        "year_bucket": year_targets,
    }
    for axis_name, axis_index in (
        ("language", 0),
        ("quality_tier", 2),
        ("context_bucket", 3),
        ("year_bucket", 4),
    ):
        actual = dict(sorted(aggregate_axis(quotas, axis_index).items()))
        expected = {
            key: count
            for key, count in axis_targets[axis_name].items()
            if count
        }
        if actual != expected:
            raise DatasetError(
                f"internal {axis_name} quota target mismatch"
            )
    return quotas, axis_targets
def select_records_sql(
    connection: sqlite3.Connection, quotas: Mapping[Cell, int]
) -> int:
    if sqlite3.sqlite_version_info < (3, 25, 0):
        raise DatasetError(
            "SQLite 3.25 or newer is required for deterministic window ranking"
        )

    connection.executescript(
        """
        CREATE TEMP TABLE quotas (
            language TEXT NOT NULL,
            repository TEXT NOT NULL,
            quality_tier TEXT NOT NULL,
            context_bucket TEXT NOT NULL,
            year_bucket TEXT NOT NULL,
            primary_domain TEXT NOT NULL,
            message_format TEXT NOT NULL,
            quota INTEGER NOT NULL CHECK (quota > 0),
            PRIMARY KEY (
                language,
                repository,
                quality_tier,
                context_bucket,
                year_bucket,
                primary_domain,
                message_format
            )
        ) WITHOUT ROWID;

        CREATE TEMP TABLE selected_ids (
            identity TEXT PRIMARY KEY
        ) WITHOUT ROWID;
        """
    )
    connection.executemany(
        """
        INSERT INTO quotas (
            language,
            repository,
            quality_tier,
            context_bucket,
            year_bucket,
            primary_domain,
            message_format,
            quota
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(*cell, quota) for cell, quota in quotas.items() if quota],
    )
    connection.execute(
        """
        INSERT INTO selected_ids (identity)
        SELECT identity
        FROM (
            SELECT
                records.identity AS identity,
                quotas.quota AS quota,
                ROW_NUMBER() OVER (
                    PARTITION BY
                        records.language,
                        records.repository,
                        records.quality_tier,
                        records.context_bucket,
                        records.year_bucket,
                        records.primary_domain,
                        records.message_format
                    ORDER BY records.rank_hex, records.identity
                ) AS cell_rank
            FROM records
            INNER JOIN quotas
                ON records.language = quotas.language
               AND records.repository = quotas.repository
               AND records.quality_tier = quotas.quality_tier
               AND records.context_bucket = quotas.context_bucket
               AND records.year_bucket = quotas.year_bucket
               AND records.primary_domain = quotas.primary_domain
               AND records.message_format = quotas.message_format
            WHERE records.eligible = 1
        )
        WHERE cell_rank <= quota
        """
    )
    connection.execute(
        """
        UPDATE records
        SET selected = 1
        WHERE identity IN (SELECT identity FROM selected_ids)
        """
    )
    connection.commit()

    selected_total = int(
        connection.execute("SELECT COUNT(*) FROM selected_ids").fetchone()[0]
    )
    expected_total = sum(quotas.values())
    if selected_total != expected_total:
        raise DatasetError(
            f"SQL selection produced {selected_total} records, "
            f"expected {expected_total}"
        )
    return selected_total


def validate_repository_share(
    connection: sqlite3.Connection,
    selected_total: int,
    max_share: float,
) -> tuple[str | None, int, float]:
    row = connection.execute(
        """
        SELECT repository, COUNT(*) AS selected_count
        FROM records
        WHERE selected = 1
        GROUP BY repository
        ORDER BY selected_count DESC, repository
        LIMIT 1
        """
    ).fetchone()
    if row is None or selected_total == 0:
        return None, 0, 0.0
    repository = str(row["repository"])
    count = int(row["selected_count"])
    actual_share = count / selected_total
    if actual_share > max_share + 1e-12:
        raise DatasetError(
            f"repository balance exceeded: {repository} has {count:,} records "
            f"({actual_share:.2%}), above --max-repository-share "
            f"{max_share:.2%}"
        )
    return repository, count, actual_share


def validate_repository_minimum(
    connection: sqlite3.Connection,
    selected_total: int,
    max_repository_share: float,
    requested_minimum: int,
) -> int:
    rows = connection.execute(
        """
        SELECT
            repository,
            SUM(eligible) AS eligible_count,
            SUM(selected) AS selected_count
        FROM records
        GROUP BY repository
        HAVING eligible_count > 0
        ORDER BY repository
        """
    ).fetchall()
    if not rows:
        return 0
    effective_minimum = min(
        requested_minimum,
        selected_total // len(rows),
        math.floor(selected_total * max_repository_share),
    )
    violations: list[str] = []
    for row in rows:
        required = min(effective_minimum, int(row["eligible_count"]))
        if int(row["selected_count"]) < required:
            violations.append(str(row["repository"]))
    if violations:
        raise DatasetError(
            "repository minimum allocation was not met for: "
            + ", ".join(violations)
        )
    return effective_minimum


def validate_axis_targets(
    connection: sqlite3.Connection,
    axis_targets: Mapping[str, Mapping[str, int]],
) -> None:
    columns = {
        "language": "language",
        "quality_tier": "quality_tier",
        "context_bucket": "context_bucket",
        "year_bucket": "year_bucket",
    }
    for axis_name, column in columns.items():
        actual = {
            str(row["value"]): int(row["selected_count"])
            for row in connection.execute(
                f"""
                SELECT {column} AS value, COUNT(*) AS selected_count
                FROM records
                WHERE selected = 1
                GROUP BY {column}
                ORDER BY {column}
                """
            )
        }
        expected = {
            key: count
            for key, count in axis_targets[axis_name].items()
            if count
        }
        if actual != expected:
            raise DatasetError(
                f"selected {axis_name} counts do not match allocation targets"
            )


def axis_comparison(
    connection: sqlite3.Connection, column: str
) -> dict[str, dict[str, int]]:
    if column not in AXIS_COLUMNS:
        raise DatasetError(f"unsupported summary axis: {column}")
    result: dict[str, dict[str, int]] = {}
    for row in connection.execute(
        f"""
        SELECT
            {column} AS value,
            COUNT(*) AS inventory,
            SUM(eligible) AS quality_eligible,
            SUM(selected) AS selected_count
        FROM records
        GROUP BY {column}
        ORDER BY {column}
        """
    ):
        inventory = int(row["inventory"])
        quality_eligible = int(row["quality_eligible"])
        selected = int(row["selected_count"])
        result[str(row["value"])] = {
            "inventory": inventory,
            "quality_eligible": quality_eligible,
            "selected": selected,
            "quality_excluded": inventory - quality_eligible,
            "not_selected_by_quota": quality_eligible - selected,
        }
    return result


def effective_target_summary(
    targets: Mapping[str, int], total: int
) -> dict[str, dict[str, int | float]]:
    return {
        key: {
            "records": count,
            "share": round(count / total, 6) if total else 0.0,
        }
        for key, count in sorted(targets.items())
    }


def build_summary(
    *,
    connection: sqlite3.Connection,
    reports_root: Path,
    raw_root: Path,
    patterns: Sequence[str],
    target_languages: Sequence[str],
    max_language_share: float,
    max_auxiliary_share: float,
    max_repository_share: float,
    min_repository_records: int,
    target_records: int,
    max_context_tokens: int,
    min_subject_chars: int,
    max_subject_chars: int,
    copy_raw: bool,
    source_inventory: Mapping[str, Any],
    seed: str,
    stats: IngestStats,
    quotas: Mapping[Cell, int],
    axis_targets: Mapping[str, Mapping[str, int]],
    effective_repository_minimum: int,
    selected_total: int,
    largest_repository: tuple[str | None, int, float],
) -> dict[str, Any]:
    token_row = connection.execute(
        """
        SELECT
            COALESCE(SUM(budget_tokens), 0) AS token_total,
            COALESCE(AVG(budget_tokens), 0) AS token_mean,
            COALESCE(MAX(budget_tokens), 0) AS token_max
        FROM records
        WHERE selected = 1
        """
    ).fetchone()
    repository_axis = axis_comparison(connection, "repository")
    zero_selected_repositories = sorted(
        repository
        for repository, values in repository_axis.items()
        if values["quality_eligible"] > 0 and values["selected"] == 0
    )
    below_100_repositories = sum(
        values["quality_eligible"] > 0 and values["selected"] < 100
        for values in repository_axis.values()
    )
    minimum_violations = sorted(
        repository
        for repository, values in repository_axis.items()
        if values["selected"]
        < min(effective_repository_minimum, values["quality_eligible"])
    )
    return {
        "schema_version": 7,
        "source_inventory_schema_version": source_inventory.get("schema_version"),
        "source_pipeline_mode": source_inventory.get("pipeline_mode"),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "reports_root": str(reports_root),
        "raw_root": str(raw_root),
        "input_patterns": list(patterns),
        "seed": seed,
        "inventory_jsonl_passes": 1,
        "selection_engine": "sqlite-row-number-per-cell",
        "output_mode": "manifests_and_raw_copy" if copy_raw else "manifests_only",
        "primary_balance_axis": "language",
        "secondary_balance_axes": [
            "repository_fairly_within_language_under_global_cap",
            "quality_tier_globally_within_language_repository_targets",
            "year_bucket_globally_within_language_repository_quality_targets",
            (
                "context_bucket_globally_within_language_repository_"
                "quality_year_targets"
            ),
            (
                "primary_domain_within_language_repository_quality_"
                "year_context_targets"
            ),
            "message_format_within_primary_domain",
        ],
        "target_languages": list(target_languages),
        "requested_target_records": target_records,
        "max_language_share": max_language_share,
        "max_auxiliary_share": max_auxiliary_share,
        "max_repository_share": max_repository_share,
        "min_repository_records": min_repository_records,
        "repository_cap_records": math.floor(
            selected_total * max_repository_share
        ),
        "repository_balance_enforcement": (
            "fair_language_repository_flow_with_global_cap"
        ),
        "max_context_tokens": max_context_tokens,
        "subject_length_bounds": {
            "minimum": min_subject_chars,
            "maximum": max_subject_chars,
        },
        "hard_excluded_flags": sorted(HARD_EXCLUDED_FLAGS),
        "quality_tier_target_shares": QUALITY_TIER_TARGET_SHARES,
        "context_bucket_target_shares": CONTEXT_BUCKET_TARGET_SHARES,
        "year_bucket_target_shares": YEAR_BUCKET_TARGET_SHARES,
        "target_share_semantics": (
            "desired soft weights; reported effective targets are adjusted "
            "to inventory capacity inside the hard language/repository "
            "allocation"
        ),
        "language_targets": dict(sorted(axis_targets["language"].items())),
        "effective_quality_tier_targets": effective_target_summary(
            axis_targets["quality_tier"], selected_total
        ),
        "effective_context_bucket_targets": effective_target_summary(
            axis_targets["context_bucket"], selected_total
        ),
        "effective_year_bucket_targets": effective_target_summary(
            axis_targets["year_bucket"], selected_total
        ),
        "records_read": stats.records_read,
        "unique_inventory_records": stats.unique_records,
        "duplicate_records_skipped": stats.duplicates_skipped,
        "repository_count": stats.repository_count,
        "quality_eligible_records": stats.quality_eligible_records,
        "quality_excluded_records": stats.quality_excluded_records,
        "quality_exclusion_reasons": stats.exclusion_reasons,
        "selected_total": selected_total,
        "largest_selected_repository": {
            "repository": largest_repository[0],
            "records": largest_repository[1],
            "share": round(largest_repository[2], 6),
        },
        "repository_coverage": {
            "repositories_with_selected_records": (
                len(repository_axis) - len(zero_selected_repositories)
            ),
            "repositories_with_zero_selected_records": len(
                zero_selected_repositories
            ),
            "zero_selected_repositories": zero_selected_repositories,
            "repositories_below_100_selected_records": below_100_repositories,
            "effective_minimum_records": effective_repository_minimum,
            "repositories_below_effective_minimum": len(minimum_violations),
            "minimum_violations": minimum_violations,
        },
        "not_selected_by_quota": stats.quality_eligible_records - selected_total,
        "selected_token_budget": {
            "total": int(token_row["token_total"]),
            "mean": round(float(token_row["token_mean"]), 2),
            "max": int(token_row["token_max"]),
        },
        "allocation_cell_count": len(quotas),
        "language": axis_comparison(connection, "language"),
        "repository": repository_axis,
        "quality_tier": axis_comparison(connection, "quality_tier"),
        "context_bucket": axis_comparison(connection, "context_bucket"),
        "year_bucket": axis_comparison(connection, "year_bucket"),
        "primary_domain": axis_comparison(connection, "primary_domain"),
        "message_format": axis_comparison(connection, "message_format"),
    }


def write_allocation_plan(
    staging_root: Path,
    cells: Mapping[Cell, int],
    quotas: Mapping[Cell, int],
) -> None:
    path = staging_root / "allocation-plan.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for cell in sorted(cells):
            available = cells[cell]
            selected = quotas.get(cell, 0)
            record = {
                "language": cell[0],
                "repository": cell[1],
                "quality_tier": cell[2],
                "context_bucket": cell[3],
                "year_bucket": cell[4],
                "primary_domain": cell[5],
                "message_format": cell[6],
                "available": available,
                "selected": selected,
                "dropped": available - selected,
            }
            json.dump(
                record,
                handle,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            handle.write("\n")


def relative_shard_name(source_shard: str, reports_root: Path) -> str:
    path = Path(source_shard)
    try:
        return path.relative_to(reports_root).as_posix()
    except ValueError:
        return path.as_posix()


def write_selection_index(
    staging_root: Path,
    connection: sqlite3.Connection,
    reports_root: Path,
    expected_total: int,
) -> None:
    path = staging_root / "selection-index.jsonl"
    written = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in connection.execute(
            """
            SELECT
                repository,
                sample_path,
                language,
                quality_tier,
                context_bucket,
                year_bucket,
                primary_domain,
                message_format,
                budget_tokens,
                source_shard,
                source_line,
                rank_hex
            FROM records
            WHERE selected = 1
            ORDER BY
                language,
                repository,
                quality_tier,
                context_bucket,
                year_bucket,
                primary_domain,
                message_format,
                rank_hex,
                identity
            """
        ):
            record = {
                "repository": str(row["repository"]),
                "sample_path": str(row["sample_path"]),
                "language": str(row["language"]),
                "quality_tier": str(row["quality_tier"]),
                "context_bucket": str(row["context_bucket"]),
                "year_bucket": str(row["year_bucket"]),
                "primary_domain": str(row["primary_domain"]),
                "message_format": str(row["message_format"]),
                "total_budget_tokens": int(row["budget_tokens"]),
                "source_shard": relative_shard_name(
                    str(row["source_shard"]), reports_root
                ),
                "source_line": int(row["source_line"]),
                "selection_rank": str(row["rank_hex"]),
            }
            json.dump(
                record,
                handle,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            handle.write("\n")
            written += 1
    if written != expected_total:
        raise DatasetError(
            f"wrote {written} selection-index rows, expected {expected_total}"
        )


def write_exclusion_index(
    staging_root: Path,
    connection: sqlite3.Connection,
    reports_root: Path,
    expected_total: int,
) -> None:
    path = staging_root / "exclusion-index.jsonl"
    written = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in connection.execute(
            """
            SELECT
                repository,
                sample_path,
                eligible,
                exclusion_reasons,
                source_shard,
                source_line
            FROM records
            WHERE selected = 0
            ORDER BY repository, sample_path, identity
            """
        ):
            eligible = bool(row["eligible"])
            reasons = (
                ["not_selected_by_quota"]
                if eligible
                else json.loads(str(row["exclusion_reasons"]))
            )
            record = {
                "repository": str(row["repository"]),
                "sample_path": str(row["sample_path"]),
                "selection_exclusion_reasons": reasons,
                "source_shard": relative_shard_name(
                    str(row["source_shard"]), reports_root
                ),
                "source_line": int(row["source_line"]),
            }
            json.dump(
                record,
                handle,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            handle.write("\n")
            written += 1
    if written != expected_total:
        raise DatasetError(
            f"wrote {written} exclusion-index rows, expected {expected_total}"
        )


def repository_slug(repository: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", repository).strip("-._")
    if not slug:
        raise DatasetError(f"cannot derive slug for repository {repository!r}")
    return slug


def write_selected_records(
    staging_root: Path,
    connection: sqlite3.Connection,
    shard_size: int,
    expected_total: int,
) -> None:
    used_slugs: dict[str, str] = {}
    current_repository: str | None = None
    current_handle: Any = None
    current_shard = 0
    current_shard_count = 0
    written = 0

    def open_next(repository: str) -> Any:
        nonlocal current_shard, current_shard_count
        slug = repository_slug(repository)
        existing = used_slugs.setdefault(slug, repository)
        if existing != repository:
            raise DatasetError(
                f"repository slug collision: "
                f"{existing!r}, {repository!r} -> {slug!r}"
            )
        current_shard += 1
        current_shard_count = 0
        repo_dir = staging_root / "reports" / slug
        repo_dir.mkdir(parents=True, exist_ok=True)
        path = repo_dir / f"candidate-{current_shard:05d}.jsonl"
        return path.open("w", encoding="utf-8", newline="\n")

    try:
        for row in connection.execute(
            """
            SELECT repository, raw_json
            FROM records
            WHERE selected = 1
            ORDER BY repository, rank_hex, identity
            """
        ):
            repository = str(row["repository"])
            if repository != current_repository:
                if current_handle is not None:
                    current_handle.close()
                current_repository = repository
                current_shard = 0
                current_handle = open_next(repository)
            elif current_shard_count >= shard_size:
                current_handle.close()
                current_handle = open_next(repository)

            current_handle.write(str(row["raw_json"]))
            current_handle.write("\n")
            current_shard_count += 1
            written += 1
    finally:
        if current_handle is not None and not current_handle.closed:
            current_handle.close()

    if written != expected_total:
        raise DatasetError(
            f"wrote {written} selected JSON records, expected {expected_total}"
        )


def required_file_parts(required_file: str) -> tuple[str, ...]:
    required = PurePosixPath(required_file)
    if (
        required.is_absolute()
        or not required.parts
        or any(part in {"", ".", ".."} for part in required.parts)
    ):
        raise DatasetError(f"unsafe --required-file: {required_file!r}")
    return required.parts


def sample_source(raw_root: Path, sample_path: str) -> Path:
    relative = Path(*PurePosixPath(sample_path).parts)
    unresolved = raw_root / relative

    # Reject a symlink in any sample-path component, including a broken one.
    component = raw_root
    for part in relative.parts:
        component = component / part
        if component.is_symlink():
            raise DatasetError(
                f"selected sample path contains symlink: {component}"
            )

    source = unresolved.resolve()
    try:
        source.relative_to(raw_root)
    except ValueError as exc:
        raise DatasetError(
            f"sample resolves outside raw root: {sample_path!r}"
        ) from exc
    return source


def reject_tree_symlinks(source: Path) -> None:
    for directory, dirnames, filenames in os.walk(
        source, topdown=True, followlinks=False
    ):
        current = Path(directory)
        for name in [*dirnames, *filenames]:
            candidate = current / name
            if candidate.is_symlink():
                raise DatasetError(
                    f"selected raw sample contains symlink: {candidate}"
                )


def check_duplicate_selected_paths(connection: sqlite3.Connection) -> None:
    duplicate = connection.execute(
        """
        SELECT sample_path, COUNT(*) AS record_count
        FROM records
        WHERE selected = 1
        GROUP BY sample_path
        HAVING COUNT(*) > 1
        LIMIT 1
        """
    ).fetchone()
    if duplicate is not None:
        raise DatasetError(
            f"duplicate selected sample_path: {duplicate['sample_path']} "
            f"({duplicate['record_count']} records)"
        )


def copy_raw_samples(
    staging_root: Path,
    connection: sqlite3.Connection,
    raw_root: Path,
    required_files: Sequence[str],
    workers: int,
    expected_total: int,
) -> None:
    required_parts = [required_file_parts(item) for item in required_files]
    check_duplicate_selected_paths(connection)
    raw_output = staging_root / "raw"
    raw_output.mkdir(parents=True, exist_ok=False)

    def copy_one(sample_path: str) -> None:
        source = sample_source(raw_root, sample_path)
        if not source.is_dir():
            raise DatasetError(f"missing raw sample directory: {source}")
        reject_tree_symlinks(source)
        for parts in required_parts:
            required_source = source.joinpath(*parts)
            if not required_source.is_file():
                raise DatasetError(f"missing required file: {required_source}")

        relative = Path(*PurePosixPath(sample_path).parts)
        destination = raw_output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            source,
            destination,
            copy_function=shutil.copy2,
            symlinks=False,
        )
        for parts in required_parts:
            required_destination = destination.joinpath(*parts)
            if not required_destination.is_file():
                raise DatasetError(
                    f"copied output is missing required file: "
                    f"{required_destination}"
                )

    copied = 0
    pending: set[Future[None]] = set()
    pending_limit = max(workers * 4, workers)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for row in connection.execute(
            """
            SELECT sample_path
            FROM records
            WHERE selected = 1
            ORDER BY repository, sample_path
            """
        ):
            pending.add(executor.submit(copy_one, str(row["sample_path"])))
            if len(pending) >= pending_limit:
                done, remaining = wait(
                    pending, return_when=FIRST_COMPLETED
                )
                pending = set(remaining)
                for future in done:
                    future.result()
                    copied += 1
                    if copied % 1_000 == 0:
                        log(
                            f"Copied {copied:,}/{expected_total:,} raw samples"
                        )

        while pending:
            done, remaining = wait(
                pending, return_when=FIRST_COMPLETED
            )
            pending = set(remaining)
            for future in done:
                future.result()
                copied += 1
                if copied % 1_000 == 0 or copied == expected_total:
                    log(
                        f"Copied {copied:,}/{expected_total:,} raw samples"
                    )

    if copied != expected_total:
        raise DatasetError(
            f"copied {copied} raw samples, expected {expected_total}"
        )


def write_summary(
    staging_root: Path, summary: Mapping[str, Any]
) -> None:
    with (staging_root / "selection-summary.json").open(
        "w", encoding="utf-8", newline="\n"
    ) as handle:
        json.dump(
            summary,
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        handle.write("\n")


def parse_target_languages(raw: str) -> tuple[str, ...]:
    values: list[str] = []
    for item in raw.split(","):
        language = normalize_language(item)
        if language and language not in values:
            values.append(language)
    if not values:
        raise DatasetError("--languages did not contain any valid values")
    return tuple(values)


def run(args: argparse.Namespace) -> int:
    reports_root = resolved_directory(args.reports_root, "reports root")
    raw_root = resolved_directory(args.raw_root, "raw root")
    output_root = args.output_root.expanduser().resolve()
    ensure_output_is_safe(output_root, reports_root, raw_root)
    work_dir = prepare_work_dir(
        args.work_dir, output_root, reports_root, raw_root
    )
    patterns = tuple(args.input_patterns or DEFAULT_INPUT_PATTERNS)
    required_files = tuple(args.required_files or DEFAULT_REQUIRED_FILES)
    target_languages = parse_target_languages(args.languages)
    target_set = frozenset(target_languages)

    if args.min_subject_chars > args.max_subject_chars:
        raise DatasetError(
            "--min-subject-chars cannot exceed --max-subject-chars"
        )

    minimum_share = 1.0 / len(target_languages)
    if args.max_language_share + 1e-12 < minimum_share:
        raise DatasetError(
            f"--max-language-share must be at least {minimum_share:.6f} "
            f"for {len(target_languages)} languages"
        )

    source_inventory = validate_inventory_contract(
        reports_root,
        args.required_inventory_schema,
    )
    shards = discover_shards(reports_root, patterns)
    log(f"Discovered {len(shards):,} input JSONL shards")

    with tempfile.TemporaryDirectory(
        prefix=".training-pool-index-", dir=work_dir
    ) as temporary_index_dir:
        database_path = Path(temporary_index_dir) / "inventory.sqlite3"
        connection = create_index(database_path)
        try:
            stats = ingest_inventory(
                connection,
                shards,
                target_set,
                args.seed,
                min_subject_chars=args.min_subject_chars,
                max_subject_chars=args.max_subject_chars,
                max_context_tokens=args.max_context_tokens,
            )
            if (
                args.expected_repositories
                and stats.repository_count != args.expected_repositories
            ):
                repositories = [
                    str(row["repository"])
                    for row in connection.execute(
                        "SELECT DISTINCT repository "
                        "FROM records ORDER BY repository"
                    )
                ]
                raise DatasetError(
                    f"expected {args.expected_repositories} repositories, "
                    f"found {stats.repository_count}: "
                    f"{', '.join(repositories)}"
                )

            create_query_indexes(connection)
            cells = inventory_cells(connection)
            quotas, axis_targets = build_cell_quotas(
                cells,
                target_languages,
                args.max_language_share,
                args.max_auxiliary_share,
                args.max_repository_share,
                args.min_repository_records,
                args.target_records,
                args.seed,
            )
            selected_total = select_records_sql(connection, quotas)
            validate_axis_targets(connection, axis_targets)
            largest_repository = validate_repository_share(
                connection,
                selected_total,
                args.max_repository_share,
            )
            effective_repository_minimum = validate_repository_minimum(
                connection,
                selected_total,
                args.max_repository_share,
                args.min_repository_records,
            )
            summary = build_summary(
                connection=connection,
                reports_root=reports_root,
                raw_root=raw_root,
                patterns=patterns,
                target_languages=target_languages,
                max_language_share=args.max_language_share,
                max_auxiliary_share=args.max_auxiliary_share,
                max_repository_share=args.max_repository_share,
                min_repository_records=args.min_repository_records,
                target_records=args.target_records,
                max_context_tokens=args.max_context_tokens,
                min_subject_chars=args.min_subject_chars,
                max_subject_chars=args.max_subject_chars,
                copy_raw=args.copy_raw,
                source_inventory=source_inventory,
                seed=args.seed,
                stats=stats,
                quotas=quotas,
                axis_targets=axis_targets,
                effective_repository_minimum=effective_repository_minimum,
                selected_total=selected_total,
                largest_repository=largest_repository,
            )

            log(
                f"Selected {selected_total:,} of "
                f"{stats.quality_eligible_records:,} quality-eligible records "
                f"({stats.quality_excluded_records:,} quality exclusions)"
            )
            if args.dry_run:
                json.dump(
                    summary,
                    sys.stdout,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                sys.stdout.write("\n")
                return 0

            staging_root = Path(
                tempfile.mkdtemp(
                    prefix=f".{output_root.name}.tmp-",
                    dir=output_root.parent,
                )
            )
            try:
                write_allocation_plan(staging_root, cells, quotas)
                write_selection_index(
                    staging_root,
                    connection,
                    reports_root,
                    selected_total,
                )
                write_exclusion_index(
                    staging_root,
                    connection,
                    reports_root,
                    stats.unique_records - selected_total,
                )
                write_selected_records(
                    staging_root,
                    connection,
                    args.shard_size,
                    selected_total,
                )
                if args.copy_raw:
                    copy_raw_samples(
                        staging_root,
                        connection,
                        raw_root,
                        required_files,
                        args.workers,
                        selected_total,
                    )
                write_summary(staging_root, summary)
                staging_root.rename(output_root)
            except BaseException:
                shutil.rmtree(staging_root, ignore_errors=True)
                raise
        finally:
            connection.close()

    log(f"Created stratified candidate pool at {output_root}")
    json.dump(
        summary,
        sys.stdout,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    sys.stdout.write("\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(parse_args(argv))
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except sqlite3.Error as exc:
        print(f"error: SQLite failure: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())