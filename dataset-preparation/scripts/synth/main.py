"""CLI entry point and orchestration for the Teacher LLM synthesis pipeline.

Processing is parallel across worker threads; each request is dispatched
round-robin across all endpoints in ``config.VLLM_ENDPOINTS`` (one GPU per
endpoint, each with ``--max-concurrency 1``)::

    python -m synth --limit 5 --dry-run --verbose
    python -m synth --resume --concurrency 4
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from synth import assign, config, output, pool, prompt, teacher, tokens

logger = logging.getLogger("synth")

# P0-4: Max commit-level retries on top of LLM-level retries.
# Worst case per commit: 3 commit attempts × 4 LLM attempts = 12 HTTP requests
# before a commit is marked "error".  A 5 s sleep between commit retries gives
# the GPU time to recover from an OOM or transient blip.
_COMMIT_RETRIES: int = 2


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    """Parse command-line arguments.

    Returns:
        The parsed argument namespace.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Teacher LLM synthesis pipeline — synthesizes commit messages "
            "from the training pool using the Qwen 3.8 27B Q6 Teacher."
        ),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Process at most N records (after seeded shuffle). Default: all.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic selection (default: 42).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("dataset-preparation/outputs/synthesised"),
        help=("Output directory (default: dataset-preparation/outputs/synthesised)."),
    )
    parser.add_argument(
        "--pool-dir",
        type=Path,
        default=Path("dataset-preparation/outputs/training-pool-v1"),
        help=(
            "Training-pool root directory (default: "
            "dataset-preparation/outputs/training-pool-v1)."
        ),
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("dataset-preparation/outputs/training-pool-v1/raw"),
        help=(
            "Raw sample directory (default: "
            "dataset-preparation/outputs/training-pool-v1/raw)."
        ),
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.3,
        help="Sampling temperature (default: 0.3).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=2048,
        help="Maximum output tokens per Teacher call (default: 2048).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=2,
        help=(
            "Number of worker threads (default: 2 — one per GPU endpoint). "
            "Each request is dispatched round-robin across all endpoints in "
            "config.VLLM_ENDPOINTS; keep this at or below the number of "
            "endpoints since each server handles one request at a time."
        ),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip commits that already have a successful output.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Print assignment summary and a sample rendered prompt; "
            "do NOT call the Teacher."
        ),
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args()


# ---------------------------------------------------------------------------
# SHA-256 verification
# ---------------------------------------------------------------------------
def _verify_sha256(diff_bytes: bytes, expected_sha: str | None) -> bool:
    """Verify the SHA-256 of *diff_bytes* against *expected_sha*.

    The pool's ``diff_sha256`` was computed on the **raw file bytes**
    (by ``03_inspect_raw_commits.py``), so verification must hash the
    raw bytes verbatim.  Re-encoding a lossy-decoded ``str`` produces a
    different digest for any non-UTF-8 content.

    Args:
        diff_bytes: The raw diff file bytes (from ``read_bytes()``).
        expected_sha: Expected SHA-256 hex digest (from the candidate record).
            If ``None`` or empty, verification is skipped.

    Returns:
        True if the hashes match (or verification was skipped).
    """
    if not expected_sha:
        return True
    actual = hashlib.sha256(diff_bytes).hexdigest()
    return actual == expected_sha.strip().lower()


# ---------------------------------------------------------------------------
# Per-commit processing
# ---------------------------------------------------------------------------
def _process_one(
    record: dict[str, Any],
    raw_dir: Path,
    output_dir: Path,
    temperature: float,
    max_tokens: int,
    resume: bool,
) -> dict[str, Any]:
    """Process a single commit: read, verify, synthesize, write.

    Args:
        record: Candidate record (with ``assigned_style``, ``assigned_type``).
        raw_dir: Root of the raw sample tree.
        output_dir: Root output directory.
        temperature: Sampling temperature.
        max_tokens: Maximum output tokens.
        resume: If True, skip already-completed commits.

    Returns:
        Result dict with keys ``sample_path``, ``status``, and ``error``.
    """
    sample_path: str = record.get("sample_path", "<unknown>")

    # Step 0 — resume check.
    if resume and output.is_already_done(output_dir, record):
        logger.debug("Skipping %s (already done)", sample_path)
        return {"sample_path": sample_path, "status": "skipped", "error": None}

    # Step 1 — read ground truth.
    try:
        diff_bytes, diff_text, commit_json = pool.read_ground_truth(
            raw_dir, sample_path
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        logger.warning("Cannot read ground truth for %s: %s", sample_path, exc)
        return {
            "sample_path": sample_path,
            "status": "error",
            "error": f"missing ground truth: {exc}",
        }

    # Step 2 — SHA-256 verification (hash the raw bytes, not the re-encoded text).
    if not _verify_sha256(diff_bytes, record.get("diff_sha256")):
        logger.warning("SHA-256 mismatch for %s", sample_path)
        return {
            "sample_path": sample_path,
            "status": "error",
            "error": "sha256 mismatch",
        }

    # Step 3 — synthesize.
    try:
        synth_msg, prompt_used = teacher.synthesize(
            record,
            diff_text,
            commit_json,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except ValueError as exc:
        # Sanity check failure.
        logger.warning("Synthesis rejected for %s: %s", sample_path, exc)
        metadata = output.build_metadata(
            record,
            "",
            prompt_used="unknown",
            temperature=temperature,
            max_tokens=max_tokens,
            status="rejected",
            error=str(exc),
        )
        try:
            output.write_commit_output(
                output_dir,
                record,
                diff_text,
                output.format_original_message(record, commit_json),
                "",
                metadata,
            )
        except OSError:
            logger.exception("Failed to write rejected output for %s", sample_path)
        return {
            "sample_path": sample_path,
            "status": "rejected",
            "error": str(exc),
        }
    except (RuntimeError, Exception) as exc:
        # Teacher call failure or unexpected error.
        logger.error("Synthesis failed for %s: %s", sample_path, exc)
        metadata = output.build_metadata(
            record,
            "",
            prompt_used="unknown",
            temperature=temperature,
            max_tokens=max_tokens,
            status="error",
            error=str(exc),
        )
        try:
            output.write_commit_output(
                output_dir,
                record,
                diff_text,
                output.format_original_message(record, commit_json),
                "",
                metadata,
            )
        except OSError:
            logger.exception("Failed to write error output for %s", sample_path)
        return {
            "sample_path": sample_path,
            "status": "error",
            "error": str(exc),
        }

    # Step 4 — write successful output.
    original_msg = output.format_original_message(record, commit_json)
    metadata = output.build_metadata(
        record,
        synth_msg,
        prompt_used=prompt_used,
        temperature=temperature,
        max_tokens=max_tokens,
        status="success",
    )
    try:
        output.write_commit_output(
            output_dir,
            record,
            diff_text,
            original_msg,
            synth_msg,
            metadata,
        )
    except OSError as exc:
        logger.error("Failed to write output for %s: %s", sample_path, exc)
        return {
            "sample_path": sample_path,
            "status": "error",
            "error": f"write failed: {exc}",
        }

    return {"sample_path": sample_path, "status": "success", "error": None}


# ---------------------------------------------------------------------------
# Dry-run summary
# ---------------------------------------------------------------------------
def _print_dry_run_summary(records: list[dict[str, Any]]) -> None:
    """Print assignment summary and a sample rendered prompt (no Teacher call)."""
    style_counts = Counter(r["assigned_style"] for r in records)
    type_counts = Counter(r["assigned_type"] for r in records)
    lang_counts = Counter(r.get("language", "unknown") for r in records)

    print("\n" + "=" * 60)
    print("DRY RUN — Assignment Summary (no Teacher calls made)")
    print("=" * 60)
    print(f"Total records: {len(records)}")
    print()

    print("By style (strict N/3):")
    for style in ("plain", "ticket", "conventional"):
        count = style_counts.get(style, 0)
        pct = 100.0 * count / len(records) if records else 0.0
        print(f"  {style:<15} {count:>8,}  ({pct:.1f}%)")
    print()

    print("By type (D16 rule + 70:30 subject-only quota):")
    for type_ in ("subject_only", "subject_and_body"):
        count = type_counts.get(type_, 0)
        pct = 100.0 * count / len(records) if records else 0.0
        print(f"  {type_:<20} {count:>8,}  ({pct:.1f}%)")
    print()

    print("By language:")
    for lang in sorted(lang_counts, key=lambda l: (-lang_counts[l], l)):
        print(f"  {lang:<15} {lang_counts[lang]:>8,}")
    print("=" * 60 + "\n")

    # Render a sample Prompt A for the first record to verify prompt rendering.
    if records:
        first = records[0]
        logger.info(
            "Rendering sample Prompt A for %s to verify prompt rendering",
            first.get("sample_path", "?"),
        )
        try:
            # Use a minimal fake diff — this is just a rendering check.
            sample_diff = (
                "diff --git a/example.js b/example.js\n"
                "index 0000000..1111111 100644\n"
                "--- a/example.js\n"
                "+++ b/example.js\n"
                "@@ -1,3 +1,4 @@\n"
                " function foo() {\n"
                "+  console.log('hello');\n"
                "   return 42;\n"
                " }\n"
            )
            sample_prompt = prompt.build_prompt_a(first, sample_diff, commit_json=None)
            print("Sample rendered Prompt A (first 500 chars):")
            print("-" * 60)
            print(sample_prompt[:500])
            if len(sample_prompt) > 500:
                print(f"... [{len(sample_prompt) - 500} more chars]")
            print("-" * 60)
            print()
            print(f"Prompt A rendered successfully ({len(sample_prompt)} chars).")
        except Exception as exc:
            print(f"WARNING: Prompt A rendering failed: {exc}", file=sys.stderr)
            logger.exception("Prompt A rendering failed")


# ---------------------------------------------------------------------------
# Live status line
# ---------------------------------------------------------------------------
def _short_reason(error: str | None) -> str:
    """Reduce a free-form error string to a very short tag for the status line.

    Args:
        error: Raw error text from a failed/rejected result (may be ``None``).

    Returns:
        A short lowercase tag (e.g. ``timeout``, ``sha256 mismatch``,
        ``rejected``) capped at 16 characters.
    """
    text = (error or "unknown").strip().lower()
    if "timeout" in text:
        return "timeout"
    if "sha256" in text:
        return "sha256 mismatch"
    if "connection" in text or "refused" in text:
        return "connection"
    if "reject" in text:
        return "rejected"
    return text[:16]


def _render_status_line(
    processed: int,
    total: int,
    repo: str,
    total_repos: int,
    repos_done: int,
    commit_id: str,
    mark: str,
    reason: str | None = None,
) -> str:
    """Build the single-line in-place status string (≤ ~120 chars).

    Args:
        processed: Commits completed so far (including the current one).
        total: Total commits selected for this run.
        repo: Name of the current repository.
        total_repos: Total distinct repos in the selection.
        repos_done: Distinct repos fully processed so far.
        commit_id: Full commit id (truncated to 8 chars in the line).
        mark: Status mark — ``✓``/``OK`` for success, ``✗``/``ERR`` for failure.
        reason: Short failure tag; appended after the mark when given.

    Returns:
        The rendered status line (no trailing newline).
    """
    pct = 100.0 * processed / total if total else 0.0
    remaining = total - processed
    line = (
        f"[{pct:5.1f}%] {processed:,}/{total:,} done | {remaining:,} left | "
        f"repos {repos_done}/{total_repos} done | {repo} | "
        f"{commit_id[:8]} {mark}"
    )
    if reason:
        line += f" {reason}"
    # Hard cap so the line never scrolls in a 120-column terminal.
    return line[:120]


def _print_status(line: str) -> None:
    """Write *line* in place (``\\r`` prefix, flushed)."""
    print(f"\r{line:<120}", end="", flush=True)


def _print_status_newline(line: str) -> None:
    """Write *line* and move to a new line (used at repo transitions and end)."""
    print(line, flush=True)


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------
def main() -> None:
    """Run the full Teacher LLM synthesis pipeline."""
    args = parse_args()

    # --- Logging ---
    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    logger.info("=== Teacher LLM Synthesis Pipeline ===")
    logger.info("Pool dir:     %s", args.pool_dir)
    logger.info("Raw dir:      %s", args.raw_dir)
    logger.info("Output dir:   %s", args.output_dir)
    logger.info("Seed:         %d", args.seed)
    logger.info("Limit:        %s", args.limit if args.limit else "none")
    logger.info("Temperature:  %.2f", args.temperature)
    logger.info("Max tokens:   %d", args.max_tokens)
    logger.info("Concurrency:  %d worker(s)", args.concurrency)
    logger.info(
        "Endpoints:    %s (round-robin dispatch)",
        ", ".join(config.VLLM_ENDPOINTS),
    )
    logger.info("Resume:       %s", args.resume)
    logger.info("Dry run:      %s", args.dry_run)

    # --- Step 1: Load pool ---
    logger.info("Loading pool from %s …", args.pool_dir)
    records = list(pool.load_pool(args.pool_dir))
    logger.info("Loaded %d candidate records", len(records))

    # --- Step 2: Downsample ---
    records = pool.downsample(records, args.seed)
    logger.info("Downsampled to %d records", len(records))

    # --- Step 3: Apply limit ---
    records = pool.apply_limit(records, args.limit, args.seed)
    logger.info("After limit: %d records", len(records))

    if not records:
        logger.warning("No records to process — exiting.")
        return

    # --- Step 4: Assign style (N/3) ---
    records = assign.assign_style(records, args.seed)
    style_counts = Counter(r["assigned_style"] for r in records)
    logger.info(
        "Style assignment: %s",
        ", ".join(f"{s}={c}" for s, c in sorted(style_counts.items())),
    )

    # --- Step 5: Assign type (D16 + 70:30 subject-only quota) ---
    # Scan already-completed outputs so the quota counts them at their stored
    # type — this keeps the final dataset ratio correct when resuming.
    completed_types: dict[str, str] = {}
    if args.resume:
        output_dir_early = args.output_dir.resolve()
        completed_types = output.scan_completed_types(output_dir_early)
        if completed_types:
            logger.info(
                "Resume: %d already-completed outputs found; "
                "quota will count them at their stored type.",
                len(completed_types),
            )
    records = assign.assign_types(records, args.seed, completed_types)
    type_counts = Counter(r["assigned_type"] for r in records)
    logger.info(
        "Type assignment: %s (target subject_and_body fraction %.0f%%)",
        ", ".join(f"{t}={c}" for t, c in sorted(type_counts.items())),
        config.SUBJECT_AND_BODY_FRACTION * 100,
    )

    # --- Step 6: Dry-run mode ---
    if args.dry_run:
        _print_dry_run_summary(records)
        logger.info("Dry run complete — no Teacher calls made.")
        return

    # --- Step 7: Process with worker threads (round-robin across endpoints) ---
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = args.raw_dir.resolve()

    total = len(records)
    started_at = time.monotonic()

    # Build deterministic repo tracking: distinct repos with commit counts.
    repo_counts: dict[str, int] = {}
    for record in records:
        name = (
            record.get("repository")
            or record.get("sample_path", "<unknown>").split("/", 1)[0]
        )
        repo_counts[name] = repo_counts.get(name, 0) + 1
    total_repos = len(repo_counts)

    logger.info(
        "Processing %d records across %d repos with %d worker(s)…",
        total,
        total_repos,
        args.concurrency,
    )

    results: list[dict[str, Any]] = []
    processed = 0
    repos_done: set[str] = set()
    remaining: dict[str, int] = dict(repo_counts)

    def _process_with_retry(record: dict[str, Any]) -> dict[str, Any]:
        """Process one commit with commit-level retries (P0-4).

        Retry the whole commit up to ``_COMMIT_RETRIES`` times if
        ``_process_one`` returns an "error" status.  Only "error" is retried —
        "rejected" (sanity check) and "success" are NOT retried.  The 5 s sleep
        between attempts gives the GPU time to recover from a transient blip.
        """
        sample_path: str = record.get("sample_path", "<unknown>")
        result: dict[str, Any] | None = None
        for commit_attempt in range(_COMMIT_RETRIES + 1):
            try:
                result = _process_one(
                    record,
                    raw_dir,
                    output_dir,
                    args.temperature,
                    args.max_tokens,
                    args.resume,
                )
            except Exception as exc:  # noqa: BLE001 — defensive: never kill the run
                logger.exception("Unexpected exception processing %s", sample_path)
                result = {
                    "sample_path": sample_path,
                    "status": "error",
                    "error": f"unexpected: {exc}",
                }
            if result["status"] != "error":
                break
            if commit_attempt < _COMMIT_RETRIES:
                logger.warning(
                    "Commit %s failed (attempt %d/%d): %s — retrying in 5s",
                    sample_path[:60],
                    commit_attempt + 1,
                    _COMMIT_RETRIES + 1,
                    result.get("error", "unknown"),
                )
                time.sleep(5.0)
        assert result is not None  # loop always assigns on first iteration
        return result

    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        future_to_record = {
            executor.submit(_process_with_retry, record): record for record in records
        }
        for future in as_completed(future_to_record):
            record = future_to_record[future]
            sample_path: str = record.get("sample_path", "<unknown>")
            commit_id: str = record.get("commit_id", sample_path.rsplit("/", 1)[-1])
            repo: str = (
                record.get("repository", sample_path.split("/", 1)[0])
                or sample_path.split("/", 1)[0]
            )
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001 — defensive: never kill the run
                logger.exception("Worker crashed on %s", sample_path)
                result = {
                    "sample_path": sample_path,
                    "status": "error",
                    "error": f"worker crashed: {exc}",
                }
            results.append(result)
            processed += 1

            # Optional verbose detail (never on by default — the full
            # synthesized message goes to the output file, not the console).
            if args.verbose:
                logger.info(
                    "%s -> %s%s",
                    sample_path,
                    result["status"],
                    f" ({result['error']})" if result["error"] else "",
                )

            # Render + print the in-place status line.
            status = result["status"]
            if status == "success":
                mark, reason = "OK", None
            elif status == "skipped":
                mark, reason = "skip", None
            else:
                mark, reason = "ERR", _short_reason(result.get("error"))
            line = _render_status_line(
                processed=processed,
                total=total,
                repo=repo,
                total_repos=total_repos,
                repos_done=len(repos_done),
                commit_id=commit_id,
                mark=mark,
                reason=reason,
            )

            # Repo transition visible: newline when this was the last commit
            # of the current repo.
            remaining[repo] -= 1
            remaining_in_repo = remaining[repo]
            if remaining_in_repo <= 0:
                repos_done.add(repo)
                _print_status_newline(line)
            else:
                _print_status(line)

    # --- Step 8: Final summary ---
    status_counts = Counter(r["status"] for r in results)
    success = status_counts.get("success", 0)
    skipped = status_counts.get("skipped", 0)
    errors = status_counts.get("error", 0)
    rejected = status_counts.get("rejected", 0)

    elapsed = time.monotonic() - started_at
    hours, remainder = divmod(int(elapsed), 3600)
    minutes, seconds = divmod(remainder, 60)
    elapsed_str = f"{hours:d}h {minutes:02d}m {seconds:02d}s"

    style_counts = Counter(r["assigned_style"] for r in records)
    type_counts = Counter(r["assigned_type"] for r in records)
    lang_counts = Counter(r.get("language", "unknown") for r in records)

    logger.info("")
    logger.info("=" * 60)
    logger.info("SYNTHESIS COMPLETE")
    logger.info("=" * 60)
    logger.info("Total processed:  %s", f"{total:,}")
    logger.info("Success:          %s", f"{success:,}")
    logger.info("Skipped:          %s  (already done, --resume)", f"{skipped:,}")
    logger.info("Errors:           %s", f"{errors:,}")
    logger.info("Rejected:         %s  (sanity check)", f"{rejected:,}")
    logger.info("Elapsed:          %s", elapsed_str)
    logger.info("Repos completed:  %d / %d", len(repos_done), total_repos)
    logger.info(
        "By style: %s",
        ", ".join(f"{s}={c:,}" for s, c in sorted(style_counts.items())),
    )
    logger.info(
        "By type:  %s",
        ", ".join(f"{t}={c:,}" for t, c in sorted(type_counts.items())),
    )
    logger.info(
        "Type ratio target: %.0f%% subject_and_body / %.0f%% subject_only",
        config.SUBJECT_AND_BODY_FRACTION * 100,
        (1 - config.SUBJECT_AND_BODY_FRACTION) * 100,
    )
    logger.info(
        "By language: %s",
        ", ".join(
            f"{lang}={c:,}"
            for lang, c in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ),
    )
    logger.info("=" * 60)

    # Log the first 10 errors/rejections.
    problem_results = [r for r in results if r["status"] in ("error", "rejected")]
    if problem_results:
        logger.warning(
            "%d problem(s) encountered; showing first 10:",
            len(problem_results),
        )
        for r in problem_results[:10]:
            logger.warning(
                "  %s [%s]: %s",
                r["sample_path"],
                r["status"],
                (r["error"] or "")[:100],
            )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    main()
