#!/usr/bin/env python3
"""Extract commits from one repository or a directory of repositories.

Output layout:

    <output-directory>/<repository-directory>/<full-commit-sha>/
        diff.patch
        commit.json

Each commit message is preserved exactly as stored by Git. The script skips
merge commits and infers the primary programming language from changed source
file extensions. It does not infer a convention, type, scope, or ticket ID.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import islice
from pathlib import Path
from typing import Iterator, Sequence


class ExtractionError(RuntimeError):
    """Raised when Git data cannot be read or a sample cannot be written."""


DATASET_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPOSITORIES_ROOT = DATASET_ROOT / "repositories"
DEFAULT_OUTPUT_ROOT = DATASET_ROOT / "outputs" / "raw"


LANGUAGE_BY_SUFFIX = {
    ".bash": "Shell",
    ".c": "C",
    ".cc": "C++",
    ".cjs": "JavaScript",
    ".cpp": "C++",
    ".cs": "C#",
    ".cts": "TypeScript",
    ".cxx": "C++",
    ".dart": "Dart",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".fs": "F#",
    ".fsx": "F#",
    ".go": "Go",
    ".hh": "C++",
    ".hpp": "C++",
    ".hxx": "C++",
    ".java": "Java",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".lua": "Lua",
    ".m": "Objective-C",
    ".mm": "Objective-C++",
    ".mjs": "JavaScript",
    ".mts": "TypeScript",
    ".php": "PHP",
    ".pl": "Perl",
    ".pm": "Perl",
    ".py": "Python",
    ".r": "R",
    ".rb": "Ruby",
    ".rs": "Rust",
    ".scala": "Scala",
    ".sh": "Shell",
    ".sol": "Solidity",
    ".swift": "Swift",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".vb": "Visual Basic",
    ".vue": "Vue",
    ".zsh": "Shell",
}


def run_git(
    repository: Path, arguments: Sequence[str], *, text: bool = False
) -> bytes | str:
    command = ["git", "-C", str(repository), *arguments]
    try:
        result = subprocess.run(
            command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except FileNotFoundError as error:
        raise ExtractionError("Git is not installed or is not on PATH") from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode("utf-8", errors="replace").strip()
        raise ExtractionError(
            detail or f"Git command failed: {' '.join(command)}"
        ) from error

    if text:
        return result.stdout.decode("utf-8", errors="replace")
    return result.stdout


def validate_repository(repository: Path, revision: str) -> None:
    inside = run_git(repository, ["rev-parse", "--is-inside-work-tree"], text=True)
    if str(inside).strip() != "true":
        raise ExtractionError(f"Not a Git work tree: {repository}")
    run_git(
        repository,
        ["rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"],
    )


def is_git_repository(path: Path) -> bool:
    try:
        inside = run_git(path, ["rev-parse", "--is-inside-work-tree"], text=True)
    except ExtractionError:
        return False
    return str(inside).strip() == "true"


def discover_repositories(path: Path) -> tuple[list[Path], bool]:
    """Return repositories and whether path is a repositories root."""
    if is_git_repository(path):
        return [path], False
    if not path.is_dir():
        raise ExtractionError(f"Repositories path is not a directory: {path}")

    repositories = sorted(
        (
            child
            for child in path.iterdir()
            if child.is_dir() and is_git_repository(child)
        ),
        key=lambda child: child.name,
    )
    if not repositories:
        raise ExtractionError(f"No Git repositories found directly under: {path}")
    return repositories, True


def iter_commit_ids(repository: Path, revision: str) -> Iterator[str]:
    output = run_git(repository, ["rev-list", revision], text=True)
    assert isinstance(output, str)
    for line in output.splitlines():
        commit_id = line.strip()
        if len(commit_id) != 40 or any(c not in "0123456789abcdef" for c in commit_id):
            raise ExtractionError(
                f"Unexpected commit ID returned by Git: {commit_id!r}"
            )
        yield commit_id


def read_commit_metadata(
    repository: Path, commit_id: str
) -> tuple[list[str], str, str, str | None]:
    formatted = run_git(repository, ["show", "-s", "--format=%P%x00%cI", commit_id])
    assert isinstance(formatted, bytes)
    fields = formatted.decode("utf-8", errors="replace").split("\x00", maxsplit=1)
    if len(fields) != 2:
        raise ExtractionError("Could not parse commit metadata")
    parent_text, committed_at = fields

    # Read the raw object so Git display formatting cannot abbreviate the message.
    raw_commit = run_git(repository, ["cat-file", "commit", commit_id])
    assert isinstance(raw_commit, bytes)
    separator = raw_commit.find(b"\n\n")
    if separator < 0:
        raise ExtractionError("Could not locate the message in the commit object")

    message = (
        raw_commit[separator + 2 :].rstrip(b"\r\n").decode("utf-8", errors="replace")
    )
    if not message:
        subject, body = "", None
    else:
        subject, newline, remainder = message.partition("\n")
        subject = subject.rstrip("\r")
        body_text = remainder.lstrip("\r\n").rstrip("\r\n") if newline else ""
        body = body_text or None

    parents = parent_text.split() if parent_text else []
    return parents, committed_at.rstrip("\r\n"), subject, body


def repository_identifier(repository: Path) -> str:
    """Return owner/repository for common remotes, or the directory name."""
    try:
        remote = run_git(repository, ["remote", "get-url", "origin"], text=True)
    except ExtractionError:
        return repository.name
    value = str(remote).strip().rstrip("/")
    if value.endswith(".git"):
        value = value[:-4]
    if "://" in value:
        parts = value.split("://", maxsplit=1)[1].split("/", maxsplit=1)
        if len(parts) == 2:
            return parts[1]
    if ":" in value:
        path = value.split(":", maxsplit=1)[1]
        if "/" in path:
            return path
    return repository.name


def changed_paths(repository: Path, commit_id: str, parents: list[str]) -> list[str]:
    options = ["--name-only", "-z", "--diff-filter=ACMRTUXB"]
    if parents:
        raw = run_git(repository, ["diff", *options, parents[0], commit_id, "--"])
    else:
        raw = run_git(
            repository,
            ["diff-tree", "--root", "-r", "--no-commit-id", *options, commit_id, "--"],
        )
    assert isinstance(raw, bytes)
    return [
        part.decode("utf-8", errors="replace") for part in raw.split(b"\x00") if part
    ]


def infer_language(paths: list[str]) -> str | None:
    """Infer the primary language by changed source-file count."""
    counts = Counter(
        language
        for path in paths
        if (language := LANGUAGE_BY_SUFFIX.get(Path(path).suffix.lower()))
    )
    if not counts:
        return None
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def create_patch(repository: Path, commit_id: str, parents: list[str]) -> bytes:
    options = [
        "--no-ext-diff",
        "--binary",
        "--full-index",
        "--find-renames",
        "--find-copies",
    ]
    if parents:
        patch = run_git(repository, ["diff", *options, parents[0], commit_id, "--"])
    else:
        patch = run_git(
            repository,
            [
                "diff-tree",
                "--root",
                "-r",
                "--no-commit-id",
                "--patch",
                *options,
                commit_id,
                "--",
            ],
        )
    assert isinstance(patch, bytes)
    return patch


def write_atomically(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output_file:
            output_file.write(content)
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def extract_commit(
    repository: Path,
    output_root: Path,
    commit_id: str,
    repository_name: str,
    forced_language: str | None,
    overwrite: bool,
) -> str:
    """Extract one commit and return extracted, existing, or merge."""
    sample_directory = output_root / commit_id
    patch_path = sample_directory / "diff.patch"
    metadata_path = sample_directory / "commit.json"
    if not overwrite and patch_path.is_file() and metadata_path.is_file():
        return "existing"

    parents, committed_at, subject, body = read_commit_metadata(repository, commit_id)
    if len(parents) > 1:
        return "merge"

    patch = create_patch(repository, commit_id, parents)
    language = forced_language or infer_language(
        changed_paths(repository, commit_id, parents)
    )
    metadata = {
        "repository": repository_name,
        "commit_id": commit_id,
        "language": language,
        "committed_at": committed_at,
        "subject": subject,
        "body": body,
    }
    encoded = (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    write_atomically(patch_path, patch)
    # Written last, commit.json acts as the completion marker.
    write_atomically(metadata_path, encoded)
    return "extracted"


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Extract non-merge commits from one repository or every immediate Git "
            "repository under a repositories root."
        )
    )
    parser.add_argument(
        "repositories",
        nargs="?",
        type=Path,
        default=DEFAULT_REPOSITORIES_ROOT,
        help=(
            "Git repository or repositories root "
            f"(default: {DEFAULT_REPOSITORIES_ROOT})"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_ROOT,
        help=f"Parent output directory (default: {DEFAULT_OUTPUT_ROOT})",
    )
    parser.add_argument(
        "--revision",
        default="HEAD",
        help="Branch or commit history to scan (default: HEAD)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Stop after extracting this many new commits per repository",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, os.cpu_count() or 1),
        help="Concurrent extraction workers (default: min(8, CPU count))",
    )
    parser.add_argument(
        "--language",
        help="Force one language for every commit; otherwise infer it from changed file extensions",
    )
    parser.add_argument(
        "--repository-name",
        help="Stored identifier, e.g. microsoft/TypeScript; otherwise derive it from origin",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-extract already completed commit folders",
    )
    arguments = parser.parse_args()
    if arguments.limit is not None and arguments.limit < 1:
        parser.error("--limit must be at least 1")
    if arguments.workers < 1:
        parser.error("--workers must be at least 1")
    return arguments


def next_batch(
    commit_ids: Iterator[str],
    workers: int,
    remaining_limit: int | None,
) -> list[str]:
    """Read a bounded batch without allowing --limit to be exceeded."""
    batch_size = workers * 4
    if remaining_limit is not None:
        batch_size = min(batch_size, remaining_limit)
    return list(islice(commit_ids, batch_size))


def extract_repository(
    repository: Path,
    output_root: Path,
    arguments: argparse.Namespace,
) -> Counter[str]:
    counts: Counter[str] = Counter(extracted=0, existing=0, merge=0, failed=0)
    try:
        validate_repository(repository, arguments.revision)
        repository_name = arguments.repository_name or repository_identifier(repository)
    except ExtractionError as error:
        counts["failed"] += 1
        print(f"error: {repository}: {error}", file=sys.stderr)
        return counts

    examined = 0
    try:
        commit_ids = iter_commit_ids(repository, arguments.revision)
        with ThreadPoolExecutor(max_workers=arguments.workers) as executor:
            while True:
                remaining = (
                    None
                    if arguments.limit is None
                    else arguments.limit - counts["extracted"]
                )
                if remaining == 0:
                    break

                batch = next_batch(commit_ids, arguments.workers, remaining)
                if not batch:
                    break

                futures = {
                    executor.submit(
                        extract_commit,
                        repository,
                        output_root,
                        commit_id,
                        repository_name,
                        arguments.language,
                        arguments.overwrite,
                    ): commit_id
                    for commit_id in batch
                }
                for future in as_completed(futures):
                    commit_id = futures[future]
                    examined += 1
                    try:
                        counts[future.result()] += 1
                    except (ExtractionError, OSError) as error:
                        counts["failed"] += 1
                        print(f"warning: {commit_id}: {error}", file=sys.stderr)

                if examined % 500 < len(batch):
                    print(
                        f"Progress: examined {examined}, "
                        f"extracted {counts['extracted']}"
                    )
    except ExtractionError as error:
        counts["failed"] += 1
        print(f"error: {repository}: {error}", file=sys.stderr)

    print(f"Repository: {repository_name}")
    print(f"Output: {output_root}")
    print(f"Workers: {arguments.workers}")
    print(f"Commits examined: {examined}")
    print(f"Extracted: {counts['extracted']}")
    print(f"Already present: {counts['existing']}")
    print(f"Merge commits skipped: {counts['merge']}")
    print(f"Failed: {counts['failed']}")
    return counts


def main() -> int:
    arguments = parse_arguments()
    repositories_path = arguments.repositories.expanduser().resolve()
    output_root = arguments.output.expanduser().resolve()
    try:
        repositories, batch_mode = discover_repositories(repositories_path)
    except ExtractionError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    totals: Counter[str] = Counter(extracted=0, existing=0, merge=0, failed=0)
    for repository in repositories:
        repository_output = output_root / repository.name if batch_mode else output_root
        totals.update(extract_repository(repository, repository_output, arguments))

    if batch_mode:
        print(f"Repositories processed: {len(repositories)}")
        print(f"Total extracted: {totals['extracted']}")
        print(f"Total already present: {totals['existing']}")
        print(f"Total merge commits skipped: {totals['merge']}")
        print(f"Total failed: {totals['failed']}")
    return 1 if totals["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
