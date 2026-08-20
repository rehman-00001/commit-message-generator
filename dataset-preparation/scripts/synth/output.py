"""Write per-commit synthesis output files.

For each successfully synthesized commit, four files are written under
``<output_dir>/<repo-slug>/<commit_id>/``:

* ``diff.patch`` — the raw diff, verbatim.
* ``original_commit_message.txt`` — the human-written message.
* ``synthesised_commit_message.txt`` — the Teacher's output.
* ``metadata.json`` — provenance and provenance metadata.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from synth import config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Atomic write helper (P0-1)
# ---------------------------------------------------------------------------
def _atomic_write(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write content to path atomically: write to temp file, fsync, rename."""
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp_path.write_text(content, encoding=encoding)
        # fsync the file to ensure data hits disk
        fd = os.open(str(tmp_path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(str(tmp_path), str(path))  # atomic rename
        # fsync the directory to ensure the rename is durable
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        # Clean up temp file on any failure
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------------
# Message formatting
# ---------------------------------------------------------------------------
def format_original_message(
    record: dict[str, Any],
    commit_json: dict[str, Any],
) -> str:
    """Format the original (human-written) commit message.

    Returns ``subject`` + ``"\\n\\n"`` + ``body`` if a body is present,
    else just ``subject``.  Always ends with exactly one trailing newline.

    Args:
        record: Candidate record (fallback for ``subject``).
        commit_json: Parsed ``commit.json`` with ``subject`` and ``body``.

    Returns:
        The formatted original message string.
    """
    subject = (commit_json.get("subject") or record.get("subject") or "").strip()
    body = (commit_json.get("body") or "").strip()

    if not subject:
        return "\n"

    if body:
        return subject + "\n\n" + body + "\n"
    return subject + "\n"


# ---------------------------------------------------------------------------
# Metadata construction
# ---------------------------------------------------------------------------
def build_metadata(
    record: dict[str, Any],
    synth_msg: str,
    prompt_used: str,
    temperature: float,
    max_tokens: int,
    status: str,
    error: str | None = None,
) -> dict[str, Any]:
    """Construct the metadata dict for ``metadata.json``.

    Args:
        record: Candidate record (source of most provenance fields).
        synth_msg: The synthesized message (unused directly but included
            for completeness in the signature).
        prompt_used: Which prompt path was used.
        temperature: Sampling temperature used.
        max_tokens: Maximum output tokens configured.
        status: ``"success"``, ``"error"``, or ``"rejected"``.
        error: Error message (if applicable), else ``None``.

    Returns:
        The metadata dict (JSON-serializable).
    """
    return {
        "sample_path": record.get("sample_path"),
        "commit_id": record.get("commit_id"),
        "repository": record.get("repository"),
        "language": record.get("language"),
        "assigned_style": record.get("assigned_style"),
        "assigned_type": record.get("assigned_type"),
        "prompt_used": prompt_used,
        "diff_sha256": record.get("diff_sha256"),
        "total_budget_tokens": (
            record.get("total_budget_tokens") or record.get("diff_tokens")
        ),
        "context_bucket": record.get("context_bucket"),
        "files_changed": record.get("files_changed"),
        "changed_lines": record.get("changed_lines"),
        "teacher_model": config.MODEL_NAME,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "synthesised_at": datetime.now(timezone.utc).isoformat(),
        "synthesis_status": status,
        "error": error,
    }


# ---------------------------------------------------------------------------
# Output writing
# ---------------------------------------------------------------------------
def write_commit_output(
    output_dir: Path,
    record: dict[str, Any],
    diff_text: str,
    original_msg: str,
    synth_msg: str,
    metadata: dict[str, Any],
) -> Path:
    """Write the four output files for one commit.

    Creates ``<output_dir>/<repo-slug>/<commit_id>/`` and writes:
      * ``diff.patch``
      * ``original_commit_message.txt``
      * ``synthesised_commit_message.txt``
      * ``metadata.json``

    Args:
        output_dir: Root output directory.
        record: Candidate record (provides ``sample_path``).
        diff_text: The raw diff content (verbatim).
        original_msg: The formatted original message.
        synth_msg: The Teacher's synthesized message.
        metadata: The metadata dict (see :func:`build_metadata`).

    Returns:
        The commit output directory path.

    Raises:
        OSError: If a file cannot be written.
    """
    sample_path: str = record["sample_path"]
    commit_dir = output_dir / sample_path
    commit_dir.mkdir(parents=True, exist_ok=True)

    # Write order matters: metadata.json MUST be last (it's the resume gate).
    #
    # diff.patch — verbatim, no trailing newline manipulation.
    try:
        _atomic_write(commit_dir / "diff.patch", diff_text)
    except OSError as exc:
        raise OSError(f"cannot write diff.patch in {commit_dir}: {exc}") from exc

    # original_commit_message.txt
    try:
        _atomic_write(commit_dir / "original_commit_message.txt", original_msg)
    except OSError as exc:
        raise OSError(
            f"cannot write original_commit_message.txt in {commit_dir}: {exc}"
        ) from exc

    # synthesised_commit_message.txt — single trailing newline.
    try:
        _atomic_write(
            commit_dir / "synthesised_commit_message.txt", synth_msg.strip() + "\n"
        )
    except OSError as exc:
        raise OSError(
            f"cannot write synthesised_commit_message.txt in {commit_dir}: {exc}"
        ) from exc

    # metadata.json
    try:
        _atomic_write(
            commit_dir / "metadata.json",
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
        )
    except OSError as exc:
        raise OSError(f"cannot write metadata.json in {commit_dir}: {exc}") from exc

    return commit_dir


# ---------------------------------------------------------------------------
# Resume check
# ---------------------------------------------------------------------------
def scan_completed_types(
    output_dir: Path,
) -> dict[str, str]:
    """Scan the output directory and return ``{sample_path: assigned_type}``
    for every commit that was already synthesized successfully.

    Used by the type-assignment quota so that already-completed commits are
    counted at their *actual* (stored) type rather than their newly computed
    type — this keeps the final dataset ratio correct when resuming.

    Args:
        output_dir: Root output directory.

    Returns:
        Mapping of ``sample_path`` → ``assigned_type`` for successful commits.
    """
    completed: dict[str, str] = {}
    if not output_dir.is_dir():
        return completed

    for metadata_path in output_dir.rglob("metadata.json"):
        try:
            data: dict[str, Any] = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            continue

        if data.get("synthesis_status") != "success":
            continue

        sample_path = data.get("sample_path")
        assigned_type = data.get("assigned_type")
        if sample_path and assigned_type:
            completed[sample_path] = assigned_type

    return completed


def is_already_done(output_dir: Path, record: dict[str, Any]) -> bool:
    """Return True if this commit was already synthesized successfully.

    Checks for the existence of ``metadata.json`` with
    ``synthesis_status == "success"``.

    Args:
        output_dir: Root output directory.
        record: Candidate record (provides ``sample_path``).

    Returns:
        True if the commit is already done, else False.
    """
    sample_path: str = record.get("sample_path", "")
    if not sample_path:
        return False

    metadata_path = output_dir / sample_path / "metadata.json"
    if not metadata_path.is_file():
        return False

    try:
        data: dict[str, Any] = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        logger.warning("Cannot read metadata for %s: %s", sample_path, exc)
        return False

    if data.get("synthesis_status") != "success":
        return False

    # P0-2: A successful commit must have all three sibling data files
    # present and non-empty.  A corrupt or half-written success commit is
    # silently skipped otherwise — verify and re-process if any check fails.
    commit_dir = output_dir / sample_path
    required_files = [
        "diff.patch",
        "original_commit_message.txt",
        "synthesised_commit_message.txt",
    ]
    for fname in required_files:
        fpath = commit_dir / fname
        if not fpath.exists() or fpath.stat().st_size == 0:
            logger.warning(
                "Resume: %s is missing or empty for %s — re-processing",
                fname,
                sample_path,
            )
            return False

    return True
