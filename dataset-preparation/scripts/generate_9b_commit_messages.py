#!/usr/bin/env python3
"""Generate commit messages for a small sample using an OpenAI-compatible API.

Pipeline: git diff -> grounded summary -> commit message.
The raw dataset is read-only; results are written to a separate JSONL file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--selection-index", type=Path,
                   default=Path("./outputs/training-pool-v1/selection-index.jsonl"))
    p.add_argument("--raw-root", type=Path, default=Path("./outputs/raw"))
    p.add_argument("--endpoint", default="http://localhost:1234/v1")
    p.add_argument("--model", default="qwen/qwen3.5-9b")
    p.add_argument("--samples", type=int, default=10)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--max-diff-tokens", type=int, default=12_000)
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--temperature", type=float, default=0.2)
    p.add_argument("--output", type=Path,
                   default=Path("./outputs/qwen3.5-9b-commit-message-eval-10.jsonl"))
    p.add_argument("--overwrite", action="store_true",
                   help="Replace only --output; never modifies files under --raw-root.")
    return p.parse_args()


def diff_token_count(row: dict[str, Any]) -> int | None:
    """Read token counts across selector/inspector schema variants."""
    for key in ("diff_tokens", "estimated_diff_tokens", "formatted_input_tokens"):
        value = row.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            tokens = int(float(value))
        except (TypeError, ValueError):
            continue
        if tokens > 0:
            return tokens
    total = row.get("total_budget_tokens")
    reserved = row.get("reserved_output_tokens", 0)
    try:
        tokens = int(float(total)) - int(float(reserved or 0))
        if tokens > 0:
            return tokens
    except (TypeError, ValueError):
        pass
    return None


def load_candidates(path: Path, max_tokens: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            # Tolerate indexes that wrap the original candidate record.
            for key in ("candidate", "record", "sample"):
                if isinstance(row.get(key), dict):
                    row = {**row[key], **{k: v for k, v in row.items() if k != key}}
                    break
            tokens = diff_token_count(row)
            if row.get("sample_path") and (tokens is None or tokens <= max_tokens):
                rows.append(row)
    return rows


def choose_diverse(rows: list[dict[str, Any]], count: int, seed: int) -> list[dict[str, Any]]:
    """Deterministic round-robin across language/domain and three size bands."""
    rng = random.Random(seed)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        tokens = diff_token_count(row) or 0
        band = "small" if tokens <= 2_000 else "medium" if tokens <= 6_000 else "large"
        kind = str(row.get("language") or row.get("primary_domain") or "unknown")
        groups.setdefault((kind, band), []).append(row)
    for group in groups.values():
        rng.shuffle(group)
    keys = sorted(groups)
    rng.shuffle(keys)
    selected: list[dict[str, Any]] = []
    while keys and len(selected) < count:
        next_keys = []
        for key in keys:
            if groups[key] and len(selected) < count:
                selected.append(groups[key].pop())
            if groups[key]:
                next_keys.append(key)
        keys = next_keys
    if len(selected) < count:
        raise ValueError(f"only {len(selected)} eligible samples available; requested {count}")
    return selected


def chat(endpoint: str, model: str, messages: list[dict[str, str]],
         temperature: float, timeout: float, max_tokens: int) -> tuple[str, dict[str, Any], float]:
    url = endpoint.rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")
    request = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"cannot reach {url}: {exc.reason}") from exc
    elapsed = time.perf_counter() - started
    try:
        content = payload["choices"][0]["message"].get("content") or ""
        text = content.strip()
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise RuntimeError(f"unexpected API response: {payload}") from exc
    return text, payload.get("usage") or {}, elapsed


def load_existing(path: Path) -> dict[str, dict[str, Any]]:
    existing: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return existing
    with path.open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            if record.get("sample_path"):
                existing[str(record["sample_path"])] = record
    return existing


def main() -> int:
    args = parse_args()
    if args.samples < 1:
        raise ValueError("--samples must be at least 1")
    candidates = load_candidates(args.selection_index, args.max_diff_tokens)
    selected = choose_diverse(candidates, args.samples, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)

    # Resume by default. --overwrite explicitly discards prior evaluation output.
    existing = {} if args.overwrite else load_existing(args.output)
    mode = "w" if args.overwrite else "a"

    with args.output.open(mode, encoding="utf-8") as out:
        for index, row in enumerate(selected, 1):
            sample_path = str(row["sample_path"])
            previous = existing.get(sample_path, {})
            if previous.get("generated_commit_message", "").strip():
                first_line = previous["generated_commit_message"].splitlines()[0]
                print(f"[{index}/{args.samples}] {sample_path}\n  RESUMED: {first_line}", flush=True)
                continue
            diff_path = args.raw_root / sample_path / "diff.patch"
            diff_bytes = diff_path.read_bytes()
            actual_sha = hashlib.sha256(diff_bytes).hexdigest()
            expected_sha = row.get("diff_sha256")
            if expected_sha and actual_sha != expected_sha:
                raise ValueError(f"SHA-256 mismatch for {diff_path}")
            diff = diff_bytes.decode("utf-8", errors="replace")

            summary_prompt = (
                "/no_think\n"
                "Analyze the git diff below and produce a factual, implementation-focused summary. "
                "Describe only changes supported by the patch. Identify the main behavior/change, "
                "important supporting changes, and relevant tests/config/docs. Do not write a commit "
                "message, do not infer issue IDs, and do not mention the original commit message.\n\n"
                f"GIT DIFF:\n{diff}"
            )
            summary = str(previous.get("generated_summary") or "").strip()
            if summary:
                summary_usage = previous.get("summary_call", {}).get("usage", {})
                summary_seconds = previous.get("summary_call", {}).get("seconds", 0.0)
            else:
                summary, summary_usage, summary_seconds = chat(
                    args.endpoint, args.model,
                    [{"role": "system", "content": "/no_think\nYou accurately summarize code changes from git diffs."},
                     {"role": "user", "content": summary_prompt}],
                    args.temperature, args.timeout, 1024,
                )
                if not summary:
                    raise RuntimeError(f"model returned an empty summary for {sample_path}")

            structure = "subject and body" if row.get("has_body") else "subject only"
            message_prompt = (
                "/no_think\n"
                "Write a high-quality Git commit message from the grounded diff summary below.\n"
                f"Required structure: {structure}.\n"
                "Use imperative mood. The subject must be specific, concise, and at most 72 characters. "
                "If a body is required, add a blank line followed by a concise explanation of what changed "
                "and why it matters. Return only the commit message. Do not use Markdown, invent details, "
                "or add an issue/ticket ID.\n\n"
                f"GROUNDED DIFF SUMMARY:\n{summary}"
            )
            commit_message, message_usage, message_seconds = chat(
                args.endpoint, args.model,
                [{"role": "system", "content": "/no_think\nYou write precise Git commit messages grounded in supplied change summaries."},
                 {"role": "user", "content": message_prompt}],
                args.temperature, args.timeout, 1024,
            )
            if not commit_message:
                raise RuntimeError(
                    f"model returned an empty commit message for {sample_path}; "
                    "the saved summary will be reused on the next run"
                )

            result = {
                "sample_number": index,
                "sample_path": sample_path,
                "repository": row.get("repository"),
                "commit_id": row.get("commit_id"),
                "language": row.get("language"),
                "primary_domain": row.get("primary_domain"),
                "diff_sha256": actual_sha,
                "diff_tokens": diff_token_count(row),
                "requested_structure": structure,
                "generated_summary": summary,
                "generated_commit_message": commit_message,
                "summary_call": {"seconds": round(summary_seconds, 3), "usage": summary_usage},
                "commit_message_call": {"seconds": round(message_seconds, 3), "usage": message_usage},
                "model": args.model,
            }
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
            out.flush()
            print(f"[{index}/{args.samples}] {sample_path}\n  {commit_message.splitlines()[0]}", flush=True)

    print(f"Wrote {args.samples} results to {args.output}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, FileExistsError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)