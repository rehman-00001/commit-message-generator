#!/usr/bin/env python3
"""Inspect and deterministically filter extracted Git commit samples once.

Expected input layout (repository nesting may vary):

    RAW_ROOT/**/<commit-sha>/
        commit.json
        diff.patch

The script never modifies or copies raw samples. It writes:

    OUTPUT_DIR/corpus_inventory.json
    OUTPUT_DIR/<repository>/candidates-00001.jsonl
    OUTPUT_DIR/<repository>/rejected-00001.jsonl

This is the canonical eligibility pass.  It subsumes the former
``audit_rejected_commits.py`` rescue pass: supported source code, build and
dependency files, CI/CD, configuration, documentation, migrations, and other
readable text are classified directly from the patch.  Low-signal-but-usable
samples are retained with flags.  Only mechanically unusable, duplicate,
unsupported-code-dominated, generated/vendor-only, or over-context samples are
rejected.

Size filtering uses the exact target-model tokenizer over the complete chat
prompt. File and changed-line counts are retained as warning flags only.
"""

from __future__ import annotations

import argparse
import codecs
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import Any, TextIO

SUPPORTED_LANGUAGES = (
    "Java",
    "TypeScript",
    "JavaScript",
    "Python",
    "Go",
    "C#",
    "C",
    "C++",
    "Rust",
    "Kotlin",
    "HTML",
    "CSS",
)

LANGUAGE_EXTENSIONS: dict[str, frozenset[str]] = {
    "Java": frozenset({".java"}),
    "TypeScript": frozenset({".ts", ".tsx", ".mts", ".cts"}),
    "JavaScript": frozenset({".js", ".jsx", ".mjs", ".cjs"}),
    "Python": frozenset({".py", ".pyi", ".pyx"}),
    "Go": frozenset({".go"}),
    "C#": frozenset({".cs"}),
    "C": frozenset({".c"}),
    "C++": frozenset(
        {
            ".cc",
            ".cpp",
            ".cxx",
            ".c++",
            ".hh",
            ".hpp",
            ".hxx",
            ".h++",
            ".ipp",
            ".tpp",
            ".inl",
            ".ixx",
            ".cppm",
        }
    ),
    "Rust": frozenset({".rs"}),
    "Kotlin": frozenset({".kt", ".kts"}),
    "HTML": frozenset({".cshtml", ".htm", ".html", ".jsp", ".razor", ".xhtml"}),
    "CSS": frozenset({".css", ".scss", ".sass", ".less", ".pcss"}),
}

# These are code files, but not part of the twelve-language MVP.  Detecting
# them prevents a documentation/configuration file in the same commit from
# disguising a primarily unsupported-code change.
UNSUPPORTED_LANGUAGE_EXTENSIONS: dict[str, frozenset[str]] = {
    "Scala": frozenset({".scala", ".sc"}),
    "Shell": frozenset({".sh", ".bash", ".zsh", ".fish", ".ksh"}),
    "Objective-C": frozenset({".m"}),
    "Objective-C++": frozenset({".mm"}),
    "Dart": frozenset({".dart"}),
    "Ruby": frozenset({".rb"}),
    "PHP": frozenset({".php"}),
    "Swift": frozenset({".swift"}),
    "Groovy": frozenset({".groovy"}),
    "Lua": frozenset({".lua"}),
    "R": frozenset({".r"}),
    "Perl": frozenset({".pl", ".pm"}),
    "Haskell": frozenset({".hs", ".lhs"}),
    "Clojure": frozenset({".clj", ".cljs", ".cljc", ".edn"}),
    "Elixir": frozenset({".ex", ".exs"}),
    "Erlang": frozenset({".erl", ".hrl"}),
    "F#": frozenset({".fs", ".fsx", ".fsi"}),
    "Visual Basic": frozenset({".vb"}),
    "Julia": frozenset({".jl"}),
    "Solidity": frozenset({".sol"}),
    "Vue": frozenset({".vue"}),
    "Svelte": frozenset({".svelte"}),
}

SUPPORTED_LANGUAGE_BY_EXTENSION = {
    extension: language
    for language, extensions in LANGUAGE_EXTENSIONS.items()
    for extension in extensions
}
UNSUPPORTED_LANGUAGE_BY_EXTENSION = {
    extension: language
    for language, extensions in UNSUPPORTED_LANGUAGE_EXTENSIONS.items()
    for extension in extensions
}

LOCKFILE_NAMES = {
    "bun.lock",
    "bun.lockb",
    "cargo.lock",
    "composer.lock",
    "gemfile.lock",
    "go.sum",
    "npm-shrinkwrap.json",
    "package-lock.json",
    "packages.lock.json",
    "pipfile.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "yarn.lock",
}

# Directory names treated as artifact/vendor evidence by default. Repository-
# specific authored-source exceptions are applied narrowly below.
HARD_NOISE_DIRECTORIES = {
    ".next",
    "bazel-out",
    "build",
    "coverage",
    "dist",
    "external",
    "generated",
    "node_modules",
    "out",
    "third-party",
    "third_party",
    "vendor",
}

SNAPSHOT_OR_GOLDEN_DIRECTORIES = {
    "__snapshots__",
    "baseline",
    "baselines",
    "golden",
    "goldens",
    "snapshots",
}
HARD_NOISE_SUFFIXES = (".min.js", ".min.css", ".map")
GENERATED_NAME_MARKERS = (".generated.", ".designer.", ".g.cs")

# Some repositories intentionally keep authored source below a directory whose
# name is normally artifact evidence. Keep these overrides repository- and
# prefix-specific rather than weakening the corpus-wide rule.
REPOSITORY_AUTHORED_PATH_PREFIXES = {
    "colorlibhq/adminlte": (
        "build/js/",
        "build/scss/",
    ),
}

BUILD_FILE_NAMES = {
    "build.gradle",
    "build.gradle.kts",
    "cargo.lock",
    "cargo.toml",
    "cmakelists.txt",
    "composer.json",
    "composer.lock",
    "dockerfile",
    "gemfile",
    "gemfile.lock",
    "go.mod",
    "go.sum",
    "gradle.properties",
    "makefile",
    "meson.build",
    "package-lock.json",
    "package.json",
    "packages.lock.json",
    "pipfile",
    "pipfile.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pom.xml",
    "pyproject.toml",
    "requirements.txt",
    "settings.gradle",
    "settings.gradle.kts",
    "yarn.lock",
}

BUILD_EXTENSIONS = {
    ".csproj",
    ".fsproj",
    ".gradle",
    ".props",
    ".sln",
    ".targets",
    ".vcxproj",
}

CONFIG_EXTENSIONS = {
    ".cfg",
    ".conf",
    ".config",
    ".env",
    ".ini",
    ".json",
    ".json5",
    ".properties",
    ".toml",
    ".xml",
    ".yaml",
    ".yml",
}

DOCUMENT_EXTENSIONS = {".adoc", ".asciidoc", ".md", ".mdx", ".rst"}
DATABASE_EXTENSIONS = {".sql"}

LOW_SIGNAL_SUBJECT_PATTERNS = (
    ("merge_commit_message", re.compile(r"^merge\b", re.IGNORECASE)),
    ("revert_commit", re.compile(r"^revert\b", re.IGNORECASE)),
    ("fixup_or_squash", re.compile(r"^(?:fixup|squash)!", re.IGNORECASE)),
    (
        "work_in_progress",
        re.compile(r"^(?:wip|work in progress|checkpoint|tmp)\b", re.IGNORECASE),
    ),
    (
        "release_commit",
        re.compile(r"^(?:prepare\s+)?release(?:\s+v?\d|\s*$)", re.IGNORECASE),
    ),
    (
        "dependency_automation",
        re.compile(
            r"^(?:chore\(deps(?:-dev)?\)|deps?|dependencies):|"
            r"^bump\s+\S+\s+from\s+\S+\s+to\s+\S+|"
            r"\b(?:dependabot|renovate)\b",
            re.IGNORECASE,
        ),
    ),
)

SUBJECT_REASON_FLAGS = {
    "merge_commit_message": "merge_like_message",
    "revert_commit": "revert_message",
    "fixup_or_squash": "fixup_or_squash",
    "work_in_progress": "work_in_progress_message",
    "release_commit": "release_message",
    "dependency_automation": "dependency_update",
}

DEPENDENCY_SUBJECT_PATTERN = re.compile(
    r"\b(?:dependabot|renovate)\b|"
    r"^(?:chore\(deps(?:-dev)?\)|deps?|dependencies):|"
    r"\b(?:bump|update|updating|upgrade|upgrading)\b.*"
    r"\b(?:dependency|dependencies|package|version|to\s+v?\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Settings:
    raw_root: Path
    supported_languages: frozenset[str]
    max_patch_bytes: int
    max_context_tokens: int
    reserved_output_tokens: int
    large_file_warning: int
    large_changed_lines_warning: int
    max_noise_file_ratio: float


@dataclass
class Inspection:
    record: dict[str, Any]
    rejection_reasons: list[str]
    patch_hash: str | None
    patch_path: Path | None
    diff_text: str | None = None


SYSTEM_PROMPT = (
    "You write high-quality Git commit messages from diffs. "
    "Return only the commit message."
)
USER_PROMPT_PREFIX = "Generate a commit message for this Git diff:\n\n"
PATCH_TEXT_CACHE_LIMIT = 2_097_152


def repository_folder(record: dict[str, Any]) -> str:
    sample_path = record.get("sample_path")
    if isinstance(sample_path, str):
        parts = PurePosixPath(sample_path).parts
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-f]{40}", parts[-1]):
            return parts[-2]

    repository = record.get("repository")
    name = repository.rsplit("/", maxsplit=1)[-1] if isinstance(repository, str) else ""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-") or "unknown"


class ShardedManifestWriter:
    """Stage bounded JSONL shards and publish them after a successful run."""

    def __init__(
        self,
        output_dir: Path,
        prefix: str,
        records_per_shard: int,
        overwrite: bool,
    ) -> None:
        self.output_dir = output_dir
        self.prefix = prefix
        self.records_per_shard = records_per_shard
        self.overwrite = overwrite
        self.states: dict[str, dict[str, Any]] = {}
        self.shards: list[dict[str, Any]] = []
        self.staged_paths: list[tuple[Path, Path]] = []

    def write(self, record: dict[str, Any]) -> None:
        repository = repository_folder(record)
        state: dict[str, Any] = self.states.setdefault(
            repository,
            {"index": 0, "records": 0, "file": None, "shard": None},
        )
        if state["file"] is None or state["records"] >= self.records_per_shard:
            self._finish_current(state)
            state["index"] += 1
            final_path = (
                self.output_dir
                / repository
                / f"{self.prefix}-{state['index']:05d}.jsonl"
            )
            output_file, temporary_path = prepare_output(final_path, self.overwrite)
            shard = {
                "repository_directory": repository,
                "path": str(final_path),
                "records": 0,
            }
            state.update(file=output_file, records=0, shard=shard)
            self.shards.append(shard)
            self.staged_paths.append((temporary_path, final_path))

        output_file: TextIO | None = state["file"]
        shard: dict[str, Any] | None = state["shard"]
        assert output_file is not None and shard is not None
        output_file.write(json_line(record))
        state["records"] += 1
        shard["records"] += 1

    def _finish_current(self, state: dict[str, Any]) -> None:
        output_file: TextIO | None = state["file"]
        if output_file is None:
            return
        output_file.flush()
        os.fsync(output_file.fileno())
        output_file.close()
        state["file"] = None

    def finish(self) -> None:
        for state in self.states.values():
            self._finish_current(state)

    def publish(self) -> None:
        for temporary_path, final_path in self.staged_paths:
            os.replace(temporary_path, final_path)
        self.staged_paths.clear()

    def abort(self) -> None:
        for state in self.states.values():
            output_file = state["file"]
            if output_file is not None:
                output_file.close()
                state["file"] = None
        for temporary_path, _ in self.staged_paths:
            temporary_path.unlink(missing_ok=True)
        self.staged_paths.clear()


def remove_stale_shards(
    output_dir: Path,
    writers: Sequence[ShardedManifestWriter],
) -> None:
    current_paths = {
        Path(shard["path"]) for writer in writers for shard in writer.shards
    }
    if not output_dir.is_dir():
        return
    for repository_dir in output_dir.iterdir():
        if not repository_dir.is_dir():
            continue
        for pattern in ("candidates-*.jsonl", "rejected-*.jsonl"):
            for path in repository_dir.glob(pattern):
                if path not in current_paths:
                    path.unlink()


class InspectionFailure(RuntimeError):
    """Raised for a sample that cannot be inspected safely."""


class ExactTokenCounter:
    """Count diff and fully formatted prompt tokens with one loaded tokenizer."""

    def __init__(
        self,
        tokenizer_name: str,
        local_files_only: bool,
        trust_remote_code: bool,
    ) -> None:
        try:
            from transformers import AutoTokenizer
        except ImportError as error:
            raise InspectionFailure(
                "exact token counting requires transformers; install it with "
                "`python -m pip install transformers tokenizers`"
            ) from error

        try:
            self.tokenizer = AutoTokenizer.from_pretrained(
                tokenizer_name,
                use_fast=True,
                local_files_only=local_files_only,
                trust_remote_code=trust_remote_code,
            )
        except Exception as error:
            raise InspectionFailure(
                f"cannot load tokenizer {tokenizer_name!r}: {error}"
            ) from error
        self.tokenizer_name = tokenizer_name

    def count_batch(self, diff_texts: Sequence[str]) -> list[tuple[int, int]]:
        rendered_prompts: list[str] = []
        try:
            for diff_text in diff_texts:
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": USER_PROMPT_PREFIX + diff_text,
                    },
                ]
                rendered = self.tokenizer.apply_chat_template(
                    messages,
                    tokenize=False,
                    add_generation_prompt=True,
                )
                if not isinstance(rendered, str):
                    raise TypeError("chat template did not return text")
                rendered_prompts.append(rendered)

            diff_encodings = self.tokenizer(
                list(diff_texts),
                add_special_tokens=False,
                padding=False,
                truncation=False,
                return_attention_mask=False,
                verbose=False,
            )["input_ids"]
            prompt_encodings = self.tokenizer(
                rendered_prompts,
                add_special_tokens=False,
                padding=False,
                truncation=False,
                return_attention_mask=False,
                verbose=False,
            )["input_ids"]
        except Exception as error:
            raise InspectionFailure(
                f"tokenizer failed while counting: {error}"
            ) from error

        return [
            (len(diff_ids), len(prompt_ids))
            for diff_ids, prompt_ids in zip(
                diff_encodings, prompt_encodings, strict=True
            )
        ]


def context_bucket(token_budget: int) -> str:
    if token_budget <= 8_192:
        return "0-8k"
    if token_budget <= 32_768:
        return "8k-32k"
    if token_budget <= 65_536:
        return "32k-64k"
    if token_budget <= 131_072:
        return "64k-128k"
    return "over-128k"


def relative_posix(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def parse_patch_path(raw_value: bytes, expected_prefix: bytes | None) -> str | None:
    """Parse a path from ---, +++, rename-to, or copy-to metadata."""
    value = raw_value.rstrip(b"\r\n").split(b"\t", maxsplit=1)[0]
    if value == b"/dev/null":
        return None

    if value.startswith(b'"') and value.endswith(b'"') and len(value) >= 2:
        try:
            unescaped = codecs.escape_decode(value[1:-1])[0]
            decoded = unescaped.decode("utf-8", errors="replace")
        except (ValueError, UnicodeError):
            return None
    else:
        decoded = value.decode("utf-8", errors="replace")

    if expected_prefix is not None:
        prefix = expected_prefix.decode("ascii")
        if decoded.startswith(prefix):
            return decoded[len(prefix) :]
    return decoded


def parse_diff_header_destination(line: bytes) -> str | None:
    """Extract the destination path from a ``diff --git`` header.

    Git C-quotes unusual paths.  Plain paths are split at the final `` b/``
    marker so a normal path containing spaces is not truncated at its first
    whitespace character.
    """
    payload = line.rstrip(b"\r\n")
    prefix = b"diff --git "
    if not payload.startswith(prefix):
        return None
    payload = payload[len(prefix) :]

    if payload.startswith(b'"'):
        tokens: list[bytes] = []
        position = 0
        while position < len(payload) and len(tokens) < 2:
            while position < len(payload) and payload[position : position + 1] == b" ":
                position += 1
            if position >= len(payload) or payload[position : position + 1] != b'"':
                return None
            start = position
            position += 1
            escaped = False
            while position < len(payload):
                byte = payload[position]
                if escaped:
                    escaped = False
                elif byte == 0x5C:  # backslash
                    escaped = True
                elif byte == 0x22:  # double quote
                    position += 1
                    tokens.append(payload[start:position])
                    break
                position += 1
            else:
                return None
        if len(tokens) != 2:
            return None
        return parse_patch_path(tokens[1], b"b/")

    marker = b" b/"
    split_at = payload.rfind(marker)
    if split_at < 0:
        return None
    return parse_patch_path(payload[split_at + 1 :], b"b/")


def normalize_changed_line(content: bytes) -> bytes:
    # Only ignore leading/trailing whitespace. Removing all whitespace would
    # incorrectly equate tokenization changes such as `return x` -> `returnx`.
    return content.strip()


def hunk_is_whitespace_only(added: list[bytes], deleted: list[bytes]) -> bool:
    """Return true only for paired, ordered indentation/trailing-space edits."""
    return bool(added) and bool(deleted) and added == deleted


def is_lockfile(path: str) -> bool:
    return PurePosixPath(path).name.lower() in LOCKFILE_NAMES


def repository_authored_path_override(
    repository: object,
    path: str,
) -> str | None:
    """Return the matched repository/path override identifier, if any."""
    if not isinstance(repository, str):
        return None
    normalized_repository = repository.strip().lower()
    normalized_path = path.replace("\\", "/").lower().removeprefix("./")
    for prefix in REPOSITORY_AUTHORED_PATH_PREFIXES.get(
        normalized_repository, ()
    ):
        if normalized_path.startswith(prefix):
            return f"{normalized_repository}:{prefix.rstrip('/')}"
    return None


def generated_or_vendored_categories(
    path: str,
    repository: object = None,
) -> set[str]:
    """Return artifact/vendor evidence after narrow repository overrides."""
    normalized = path.replace("\\", "/").lower()
    pure = PurePosixPath(normalized)
    parts = set(pure.parts)
    name = pure.name
    hard_directories = parts & HARD_NOISE_DIRECTORIES
    if repository_authored_path_override(repository, path) is not None:
        # The override exempts only the ambiguous build-directory signal.
        # Minified files, source maps, dist paths, and other hard evidence still
        # reject normally even inside an allowlisted authored-source prefix.
        hard_directories.discard("build")
    categories = {
        f"directory:{directory}"
        for directory in sorted(hard_directories)
    }
    for suffix in HARD_NOISE_SUFFIXES:
        if name.endswith(suffix):
            categories.add(f"suffix:{suffix}")
    for marker in GENERATED_NAME_MARKERS:
        if marker in name:
            categories.add(f"name_marker:{marker}")
    return categories


def ambiguous_artifact_categories(path: str) -> set[str]:
    """Return ambiguous path evidence that must flag, never reject, a sample."""
    normalized = path.replace("\\", "/").lower()
    pure = PurePosixPath(normalized)
    parts = set(pure.parts)
    categories: set[str] = set()
    if parts & SNAPSHOT_OR_GOLDEN_DIRECTORIES or pure.name.endswith(".snap"):
        categories.add("snapshot_or_golden")
    return categories


def is_generated_or_vendored(path: str) -> bool:
    """Compatibility helper for callers that need only the hard-noise result."""
    return bool(generated_or_vendored_categories(path))


def inspect_patch(
    path: Path,
    byte_count: int,
    collect_whitespace_evidence: bool,
    repository: object = None,
) -> dict[str, Any]:
    digest = hashlib.sha256()
    changed_paths: list[str] = []
    additions = 0
    deletions = 0
    binary_patch = False
    whitespace_hunks: list[bool] = []
    current_added: list[bytes] | None = None
    current_deleted: list[bytes] | None = None
    pending_deleted_path: str | None = None
    in_hunk = False
    captured_patch = bytearray() if byte_count <= PATCH_TEXT_CACHE_LIMIT else None

    def finish_change_cluster() -> None:
        nonlocal current_added, current_deleted
        if current_added is not None and current_deleted is not None:
            if current_added or current_deleted:
                whitespace_hunks.append(
                    hunk_is_whitespace_only(current_added, current_deleted)
                )
            current_added = []
            current_deleted = []

    def finish_hunk() -> None:
        nonlocal current_added, current_deleted
        finish_change_cluster()
        current_added = None
        current_deleted = None

    try:
        with path.open("rb") as patch_file:
            for line in patch_file:
                digest.update(line)
                if captured_patch is not None:
                    captured_patch.extend(line)

                if line.startswith(b"diff --git "):
                    finish_hunk()
                    pending_deleted_path = None
                    in_hunk = False
                    destination = parse_diff_header_destination(line)
                    if destination is not None:
                        changed_paths.append(destination)
                    continue

                if not in_hunk:
                    if line.startswith(b"--- "):
                        pending_deleted_path = parse_patch_path(line[4:], b"a/")
                        continue
                    if line.startswith(b"+++ "):
                        destination = parse_patch_path(line[4:], b"b/")
                        selected_path = destination or pending_deleted_path
                        if selected_path is not None:
                            changed_paths.append(selected_path)
                        pending_deleted_path = None
                        continue
                    if line.startswith(b"rename to "):
                        destination = parse_patch_path(line[10:], None)
                        if destination is not None:
                            changed_paths.append(destination)
                        continue
                    if line.startswith(b"copy to "):
                        destination = parse_patch_path(line[8:], None)
                        if destination is not None:
                            changed_paths.append(destination)
                        continue

                if line.startswith((b"GIT binary patch", b"Binary files ")):
                    binary_patch = True

                if line.startswith(b"@@"):
                    in_hunk = True
                    if collect_whitespace_evidence:
                        finish_hunk()
                        current_added = []
                        current_deleted = []
                    continue

                if not in_hunk:
                    continue

                if line.startswith(b" ") and current_added is not None:
                    # Context separates independent edit clusters. This keeps
                    # a deletion in one location plus an identical addition in
                    # another from being mistaken for whitespace-only work.
                    finish_change_cluster()
                elif line.startswith(b"+"):
                    additions += 1
                    if current_added is not None:
                        current_added.append(normalize_changed_line(line[1:]))
                elif line.startswith(b"-"):
                    deletions += 1
                    if current_deleted is not None:
                        current_deleted.append(normalize_changed_line(line[1:]))
    except OSError as error:
        raise InspectionFailure(f"cannot read diff.patch: {error}") from error

    finish_hunk()

    changed_paths = list(dict.fromkeys(changed_paths))
    files_changed = len(changed_paths)
    lockfile_count = sum(is_lockfile(item) for item in changed_paths)
    hard_noise_categories: Counter[str] = Counter()
    ambiguous_categories: Counter[str] = Counter()
    repository_source_overrides: Counter[str] = Counter()
    noise_file_count = 0
    ambiguous_artifact_file_count = 0
    repository_source_override_file_count = 0
    for changed_path in changed_paths:
        source_override = repository_authored_path_override(repository, changed_path)
        hard_categories = generated_or_vendored_categories(changed_path, repository)
        ambiguous = ambiguous_artifact_categories(changed_path)
        if hard_categories:
            noise_file_count += 1
            hard_noise_categories.update(hard_categories)
        if ambiguous:
            ambiguous_artifact_file_count += 1
            ambiguous_categories.update(ambiguous)
        if source_override is not None:
            repository_source_override_file_count += 1
            repository_source_overrides[source_override] += 1
    changed_lines = additions + deletions
    whitespace_only = bool(whitespace_hunks) and all(whitespace_hunks)

    return {
        "diff_bytes": byte_count,
        "estimated_diff_tokens": math.ceil(byte_count / 4),
        "diff_sha256": digest.hexdigest(),
        "files_changed": files_changed,
        "additions": additions,
        "deletions": deletions,
        "changed_lines": changed_lines,
        "binary_patch": binary_patch,
        "whitespace_only": whitespace_only,
        "lockfile_count": lockfile_count,
        "generated_or_vendored_file_count": noise_file_count,
        "generated_or_vendored_categories": dict(
            sorted(hard_noise_categories.items())
        ),
        "ambiguous_artifact_file_count": ambiguous_artifact_file_count,
        "ambiguous_artifact_categories": dict(sorted(ambiguous_categories.items())),
        "repository_source_override_file_count": (
            repository_source_override_file_count
        ),
        "repository_source_overrides": dict(
            sorted(repository_source_overrides.items())
        ),
        "changed_paths": changed_paths,
        "_diff_text": (
            captured_patch.decode("utf-8", errors="replace")
            if captured_patch is not None
            else None
        ),
    }


def supported_language_for_path(path: str) -> str | None:
    suffix = PurePosixPath(path.lower()).suffix
    if suffix == ".h":
        return None
    return SUPPORTED_LANGUAGE_BY_EXTENSION.get(suffix)


def unsupported_language_for_path(path: str) -> str | None:
    suffix = PurePosixPath(path.lower()).suffix
    return UNSUPPORTED_LANGUAGE_BY_EXTENSION.get(suffix)


def path_domain(path: str) -> str:
    normalized = path.replace("\\", "/").lower()
    pure = PurePosixPath(normalized)
    name = pure.name
    parts = pure.parts
    suffix = pure.suffix

    if (
        (".github" in parts and "workflows" in parts)
        or ".circleci" in parts
        or name in {".gitlab-ci.yml", "azure-pipelines.yml", "jenkinsfile"}
        or "buildkite" in parts
    ):
        return "ci_workflow"

    if (
        name in BUILD_FILE_NAMES
        or suffix in BUILD_EXTENSIONS
        or (name.startswith("requirements") and name.endswith(".txt"))
        or name.startswith("dockerfile")
    ):
        return "build_dependency"

    if suffix in DOCUMENT_EXTENSIONS or name.startswith(
        ("readme", "changelog", "contributing", "license")
    ):
        return "documentation"

    if suffix in DATABASE_EXTENSIONS or any(
        part in {"migration", "migrations", "schema"} for part in parts
    ):
        return "database_migration"

    if suffix in CONFIG_EXTENSIONS or name in {
        ".editorconfig",
        ".gitattributes",
        ".gitignore",
        ".npmrc",
        ".prettierignore",
        ".prettierrc",
        ".stylelintrc",
        "codeowners",
    }:
        return "configuration"

    if suffix == ".h" or supported_language_for_path(path) is not None:
        return "supported_code"
    if unsupported_language_for_path(path) is not None:
        return "unsupported_code"
    return "other_text"


def classify_paths(
    changed_paths: Sequence[str],
    original_language: object,
) -> dict[str, Any]:
    supported_counts: Counter[str] = Counter()
    unsupported_counts: Counter[str] = Counter()
    domain_counts: Counter[str] = Counter()
    ambiguous_headers = 0

    for path in changed_paths:
        domain_counts[path_domain(path)] += 1
        suffix = PurePosixPath(path.lower()).suffix
        if suffix == ".h":
            ambiguous_headers += 1
            continue
        supported = supported_language_for_path(path)
        unsupported = unsupported_language_for_path(path)
        if supported is not None:
            supported_counts[supported] += 1
        elif unsupported is not None:
            unsupported_counts[unsupported] += 1

    ambiguous_header_defaulted = False
    if ambiguous_headers:
        if supported_counts["C++"] > supported_counts["C"]:
            header_language = "C++"
        elif supported_counts["C"] > supported_counts["C++"]:
            header_language = "C"
        elif original_language in {"C", "C++"}:
            header_language = str(original_language)
        else:
            # A .h file alone is genuinely ambiguous.  Preserve the rescue
            # pass's deterministic C default, but expose that decision as a
            # flag so it can be audited or reweighted downstream.
            header_language = "C"
            ambiguous_header_defaulted = True
        supported_counts[header_language] += ambiguous_headers

    detected_languages = [
        language for language in SUPPORTED_LANGUAGES if supported_counts[language]
    ]
    primary_language: str | None = None
    if detected_languages:
        highest_count = max(supported_counts[language] for language in detected_languages)
        tied = [
            language
            for language in detected_languages
            if supported_counts[language] == highest_count
        ]
        if isinstance(original_language, str) and original_language in tied:
            primary_language = original_language
        else:
            primary_language = min(tied, key=SUPPORTED_LANGUAGES.index)

    supported_code_files = domain_counts["supported_code"]
    unsupported_code_files = sum(unsupported_counts.values())
    unsupported_dominates = unsupported_code_files > 0 and (
        supported_code_files == 0 or unsupported_code_files >= supported_code_files
    )

    if supported_code_files:
        primary_domain = "supported_code"
    elif unsupported_code_files:
        primary_domain = "unsupported_code"
    elif domain_counts:
        domain_priority = (
            "build_dependency",
            "ci_workflow",
            "configuration",
            "documentation",
            "database_migration",
            "other_text",
        )
        primary_domain = max(
            domain_priority,
            key=lambda domain: (domain_counts[domain], -domain_priority.index(domain)),
        )
    else:
        primary_domain = "unknown"

    return {
        "primary_language": primary_language,
        "detected_languages": detected_languages,
        "unsupported_languages": sorted(unsupported_counts),
        "primary_domain": primary_domain,
        "unsupported_dominates": unsupported_dominates,
        "ambiguous_header_defaulted": ambiguous_header_defaulted,
    }


def load_metadata(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as metadata_file:
            value = json.load(metadata_file)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise InspectionFailure(f"cannot read commit.json: {error}") from error
    if not isinstance(value, dict):
        raise InspectionFailure("commit.json must contain a JSON object")
    return value


def classify_subject(subject: str) -> str | None:
    for reason, pattern in LOW_SIGNAL_SUBJECT_PATTERNS:
        if pattern.search(subject.strip()):
            return reason
    return None


def record_flags(
    subject: object,
    original_language: object,
    metrics: dict[str, Any],
    classification: dict[str, Any],
    settings: Settings,
) -> list[str]:
    flags: set[str] = set()
    if isinstance(subject, str) and subject.strip():
        subject_reason = classify_subject(subject)
        if subject_reason is not None:
            flags.add(SUBJECT_REASON_FLAGS[subject_reason])
        if DEPENDENCY_SUBJECT_PATTERN.search(subject.strip()):
            flags.add("dependency_update")
    else:
        flags.add("empty_original_subject")

    if bool(metrics["whitespace_only"]):
        flags.add("whitespace_only")
    if metrics["files_changed"] and (
        metrics["lockfile_count"] == metrics["files_changed"]
    ):
        flags.add("lockfile_only")
    if metrics["files_changed"] > settings.large_file_warning:
        flags.add("large_file_count")
    if metrics["changed_lines"] > settings.large_changed_lines_warning:
        flags.add("large_changed_line_count")
    if classification["unsupported_languages"]:
        flags.add("contains_unsupported_code")
    if classification["primary_domain"] == "other_text":
        flags.add("unclassified_text_change")
    if classification["ambiguous_header_defaulted"]:
        flags.add("ambiguous_c_header_defaulted_to_c")

    ambiguous_categories = metrics["ambiguous_artifact_categories"]
    if ambiguous_categories.get("snapshot_or_golden"):
        flags.add("contains_snapshot_or_golden_changes")
    if metrics["repository_source_override_file_count"]:
        flags.add("repository_source_path_override")

    primary_language = classification["primary_language"]
    if original_language != primary_language and (
        isinstance(original_language, str) or primary_language is not None
    ):
        flags.add("language_reclassified")

    noise_count = int(metrics["generated_or_vendored_file_count"])
    files_changed = int(metrics["files_changed"])
    if files_changed and 0 < noise_count < files_changed:
        if noise_count / files_changed >= settings.max_noise_file_ratio:
            flags.add("generated_or_vendored_dominated")
    return sorted(flags)


def output_record(
    source: dict[str, Any],
    metrics: dict[str, Any],
    classification: dict[str, Any],
    flags: list[str],
) -> dict[str, Any]:
    changed_paths = metrics["changed_paths"]
    record = {
        "sample_path": source.get("sample_path"),
        "repository": source.get("repository"),
        "commit_id": source.get("commit_id"),
        "language": classification["primary_language"],
        "committed_at": source.get("committed_at"),
        "subject": source.get("subject"),
        "has_body": bool(source.get("has_body")),
        "diff_bytes": metrics["diff_bytes"],
        "estimated_diff_tokens": metrics["estimated_diff_tokens"],
        "diff_sha256": metrics["diff_sha256"],
        "files_changed": metrics["files_changed"],
        "additions": metrics["additions"],
        "deletions": metrics["deletions"],
        "changed_lines": metrics["changed_lines"],
        "binary_patch": metrics["binary_patch"],
        "whitespace_only": metrics["whitespace_only"],
        "lockfile_count": metrics["lockfile_count"],
        "generated_or_vendored_file_count": metrics[
            "generated_or_vendored_file_count"
        ],
        "ambiguous_artifact_file_count": metrics[
            "ambiguous_artifact_file_count"
        ],
        "repository_source_override_file_count": metrics[
            "repository_source_override_file_count"
        ],
        "flags": flags,
        "example_changed_paths": changed_paths[:10],
        "primary_domain": classification["primary_domain"],
        "detected_languages": classification["detected_languages"],
    }
    if classification["unsupported_languages"]:
        record["unsupported_languages"] = classification["unsupported_languages"]
    if metrics["generated_or_vendored_categories"]:
        record["generated_or_vendored_categories"] = metrics[
            "generated_or_vendored_categories"
        ]
    if metrics["ambiguous_artifact_categories"]:
        record["ambiguous_artifact_categories"] = metrics[
            "ambiguous_artifact_categories"
        ]
    if metrics["repository_source_overrides"]:
        record["repository_source_overrides"] = metrics[
            "repository_source_overrides"
        ]
    return record


def inspect_sample(metadata_path: Path, settings: Settings) -> Inspection:
    sample_directory = metadata_path.parent
    sample_path = relative_posix(sample_directory, settings.raw_root)
    base_record: dict[str, Any] = {"sample_path": sample_path}
    patch_path = sample_directory / "diff.patch"

    if metadata_path.is_symlink():
        base_record["error"] = "commit.json must not be a symlink"
        return Inspection(base_record, ["unsafe_sample_file"], None, None)

    try:
        metadata = load_metadata(metadata_path)
    except InspectionFailure as error:
        base_record["error"] = str(error)
        return Inspection(base_record, ["invalid_metadata"], None, None)

    repository = metadata.get("repository")
    commit_id = metadata.get("commit_id")
    language = metadata.get("language")
    committed_at = metadata.get("committed_at")
    subject = metadata.get("subject")
    body = metadata.get("body")
    base_record.update(
        {
            "repository": repository,
            "commit_id": commit_id,
            "committed_at": committed_at,
            "subject": subject,
            "has_body": isinstance(body, str) and bool(body.strip()),
        }
    )

    metadata_reasons: list[str] = []
    if not isinstance(repository, str) or not repository.strip():
        metadata_reasons.append("missing_repository")
    if not isinstance(commit_id, str) or not re.fullmatch(r"[0-9a-f]{40}", commit_id):
        metadata_reasons.append("invalid_commit_id")
    elif sample_directory.name != commit_id:
        metadata_reasons.append("commit_id_folder_mismatch")
    if not isinstance(committed_at, str) or not committed_at.strip():
        metadata_reasons.append("missing_committed_at")
    try:
        if patch_path.is_symlink():
            metadata_reasons.append("unsafe_sample_file")
            return Inspection(base_record, metadata_reasons, None, None)
        if not patch_path.is_file():
            metadata_reasons.append("missing_patch")
            return Inspection(base_record, metadata_reasons, None, None)
        patch_size = patch_path.stat().st_size
        if patch_size > settings.max_patch_bytes:
            base_record.update(
                {
                    "diff_bytes": patch_size,
                    "estimated_diff_tokens": math.ceil(patch_size / 4),
                }
            )
            return Inspection(
                base_record,
                metadata_reasons + ["patch_exceeds_safety_byte_limit"],
                None,
                patch_path,
            )
        patch_metrics = inspect_patch(
            patch_path,
            byte_count=patch_size,
            collect_whitespace_evidence=True,
            repository=repository,
        )
    except (InspectionFailure, OSError) as error:
        base_record["error"] = str(error)
        return Inspection(
            base_record,
            metadata_reasons + ["unreadable_patch"],
            None,
            None,
        )

    diff_text = patch_metrics.pop("_diff_text")
    changed_paths = patch_metrics["changed_paths"]
    classification = classify_paths(changed_paths, language)
    flags = record_flags(subject, language, patch_metrics, classification, settings)
    base_record = output_record(base_record, patch_metrics, classification, flags)
    reasons = list(metadata_reasons)
    diff_bytes = int(patch_metrics["diff_bytes"])
    files_changed = int(patch_metrics["files_changed"])
    changed_lines = int(patch_metrics["changed_lines"])
    noise_count = int(patch_metrics["generated_or_vendored_file_count"])

    if diff_bytes == 0 or files_changed == 0:
        reasons.append("empty_patch")
    if bool(patch_metrics["binary_patch"]) and changed_lines == 0:
        reasons.append("binary_only_patch")
    if files_changed and noise_count == files_changed:
        reasons.append("generated_or_vendored_only")
    if classification["unsupported_dominates"]:
        reasons.append("unsupported_code_language")
    primary_language = classification["primary_language"]
    if (
        primary_language is not None
        and primary_language not in settings.supported_languages
    ):
        reasons.append("language_not_selected")

    return Inspection(
        base_record,
        sorted(set(reasons)),
        str(patch_metrics["diff_sha256"]),
        patch_path,
        diff_text,
    )


def batched(values: Iterable[Path], size: int) -> Iterator[list[Path]]:
    batch: list[Path] = []
    for value in values:
        batch.append(value)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def percentile(values: list[int], probability: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(probability * len(ordered)) - 1)
    return ordered[index]


def percentiles(values: list[int]) -> dict[str, int | None]:
    return {
        "min": min(values) if values else None,
        "p25": percentile(values, 0.25),
        "p50": percentile(values, 0.50),
        "p75": percentile(values, 0.75),
        "p90": percentile(values, 0.90),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "max": max(values) if values else None,
    }


def json_line(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"


def prepare_output(path: Path, overwrite: bool) -> tuple[TextIO, Path]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not overwrite:
        raise InspectionFailure(
            f"output already exists: {path}; pass --overwrite to replace it"
        )
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    return os.fdopen(descriptor, "w", encoding="utf-8"), Path(temporary_name)


def discover_sample_metadata(raw_root: Path) -> Iterator[Path]:
    """Yield complete and incomplete samples without retaining every path."""

    def raise_walk_error(error: OSError) -> None:
        raise InspectionFailure(f"cannot traverse raw corpus: {error}") from error

    for directory, directory_names, filenames in os.walk(
        raw_root,
        topdown=True,
        onerror=raise_walk_error,
        followlinks=False,
    ):
        current = Path(directory)
        directory_names[:] = sorted(
            name
            for name in directory_names
            if not (current / name).is_symlink()
        )
        names = set(filenames)
        if "commit.json" in names or "diff.patch" in names:
            yield current / "commit.json"


def ordered_counter(counter: Counter[str]) -> dict[str, int]:
    return dict(sorted(counter.items(), key=lambda item: (-item[1], item[0])))


def inspect_corpus(
    metadata_paths: Iterable[Path],
    settings: Settings,
    token_counter: ExactTokenCounter,
    candidates_writer: ShardedManifestWriter,
    rejected_writer: ShardedManifestWriter,
    workers: int,
    token_batch_size: int,
    progress_every: int,
) -> dict[str, Any]:
    raw_by_repository: Counter[str] = Counter()
    raw_by_language: Counter[str] = Counter()
    raw_by_domain: Counter[str] = Counter()
    candidates_by_repository: Counter[str] = Counter()
    candidates_by_language: Counter[str] = Counter()
    candidates_by_domain: Counter[str] = Counter()
    rejected_by_repository: Counter[str] = Counter()
    rejection_reasons: Counter[str] = Counter()
    warning_flags: Counter[str] = Counter()
    generated_or_vendored_categories: Counter[str] = Counter()
    ambiguous_artifact_categories: Counter[str] = Counter()
    repository_source_overrides: Counter[str] = Counter()
    context_buckets: Counter[str] = Counter()
    message_formats: Counter[str] = Counter()
    diff_sizes: list[int] = []
    changed_file_counts: list[int] = []
    changed_line_counts: list[int] = []
    diff_token_counts: list[int] = []
    formatted_input_token_counts: list[int] = []
    total_budget_token_counts: list[int] = []
    seen_candidate_patches: dict[str, str] = {}
    pending_tokenization: list[Inspection] = []
    accepted = 0
    rejected = 0
    processed = 0

    def write_rejected(inspection: Inspection, reasons: Sequence[str]) -> None:
        nonlocal rejected
        record = inspection.record
        rejected += 1
        record["rejection_reasons"] = sorted(set(reasons))
        for reason in record["rejection_reasons"]:
            rejection_reasons[reason] += 1
        repository = record.get("repository")
        rejected_by_repository[
            str(repository) if repository else "<unknown>"
        ] += 1
        rejected_writer.write(record)

    def write_candidate(inspection: Inspection) -> None:
        nonlocal accepted
        record = inspection.record
        accepted += 1
        candidates_writer.write(record)
        candidates_by_repository[str(record.get("repository"))] += 1
        language = record.get("language")
        domain = record.get("primary_domain")
        candidates_by_language[
            str(language) if language else "<non-code>"
        ] += 1
        candidates_by_domain[str(domain) if domain else "unknown"] += 1

    def tokenize_pending() -> None:
        if not pending_tokenization:
            return

        readable: list[Inspection] = []
        diff_texts: list[str] = []
        for inspection in pending_tokenization:
            patch_path = inspection.patch_path
            assert patch_path is not None
            try:
                if patch_path.is_symlink():
                    raise OSError("diff.patch became a symlink during inspection")
                diff_text = (
                    inspection.diff_text
                    if inspection.diff_text is not None
                    else patch_path.read_bytes().decode("utf-8", errors="replace")
                )
            except OSError as error:
                inspection.record["error"] = f"cannot reread diff.patch: {error}"
                write_rejected(inspection, ["unreadable_patch"])
                continue
            readable.append(inspection)
            # This is the exact text supplied to the model at training/runtime.
            diff_texts.append(diff_text)

        if readable:
            token_counts = token_counter.count_batch(diff_texts)
            for inspection, (diff_tokens, formatted_input_tokens) in zip(
                readable, token_counts, strict=True
            ):
                record = inspection.record
                total_budget_tokens = (
                    formatted_input_tokens + settings.reserved_output_tokens
                )
                bucket = context_bucket(total_budget_tokens)
                record.update(
                    {
                        "diff_tokens": diff_tokens,
                        "formatted_input_tokens": formatted_input_tokens,
                        "reserved_output_tokens": settings.reserved_output_tokens,
                        "total_budget_tokens": total_budget_tokens,
                        "context_bucket": bucket,
                    }
                )
                diff_token_counts.append(diff_tokens)
                formatted_input_token_counts.append(formatted_input_tokens)
                total_budget_token_counts.append(total_budget_tokens)
                context_buckets[bucket] += 1

                if total_budget_tokens > settings.max_context_tokens:
                    write_rejected(inspection, ["context_limit_exceeded"])
                else:
                    write_candidate(inspection)

        pending_tokenization.clear()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        for batch in batched(metadata_paths, workers * 8):
            # executor.map returns results in input order, making duplicate
            # selection deterministic even though inspections run concurrently.
            results = executor.map(lambda path: inspect_sample(path, settings), batch)
            for inspection in results:
                processed += 1
                record = inspection.record
                repository = record.get("repository")
                language = record.get("language")
                domain = record.get("primary_domain")
                raw_by_repository[str(repository) if repository else "<unknown>"] += 1
                raw_by_language[
                    str(language) if language else "<non-code-or-unknown>"
                ] += 1
                raw_by_domain[str(domain) if domain else "unknown"] += 1
                message_formats[
                    "subject_and_body" if record.get("has_body") else "subject_only"
                ] += 1

                if isinstance(record.get("diff_bytes"), int):
                    diff_sizes.append(record["diff_bytes"])
                if isinstance(record.get("files_changed"), int):
                    changed_file_counts.append(record["files_changed"])
                if isinstance(record.get("changed_lines"), int):
                    changed_line_counts.append(record["changed_lines"])
                for flag in record.get("flags", []):
                    warning_flags[str(flag)] += 1
                for category, count in record.get(
                    "generated_or_vendored_categories", {}
                ).items():
                    generated_or_vendored_categories[str(category)] += int(count)
                for category, count in record.get(
                    "ambiguous_artifact_categories", {}
                ).items():
                    ambiguous_artifact_categories[str(category)] += int(count)
                for override, count in record.get(
                    "repository_source_overrides", {}
                ).items():
                    repository_source_overrides[str(override)] += int(count)

                reasons = list(inspection.rejection_reasons)
                patch_hash = inspection.patch_hash
                if not reasons and patch_hash is not None:
                    original_path = seen_candidate_patches.get(patch_hash)
                    if original_path is not None:
                        reasons.append("duplicate_patch")
                        record["duplicate_of"] = original_path
                    else:
                        seen_candidate_patches[patch_hash] = str(record["sample_path"])

                if reasons:
                    write_rejected(inspection, reasons)
                else:
                    pending_tokenization.append(inspection)
                    if len(pending_tokenization) >= token_batch_size:
                        tokenize_pending()

                if progress_every and processed % progress_every == 0:
                    print(
                        f"Progress: inspected {processed:,}; "
                        f"accepted {accepted:,}; rejected {rejected:,}",
                        file=sys.stderr,
                    )

        tokenize_pending()

    return {
        "raw_samples": processed,
        "candidate_samples": accepted,
        "rejected_samples": rejected,
        "candidate_rate": round(accepted / processed, 6) if processed else 0.0,
        "raw_by_repository": ordered_counter(raw_by_repository),
        "raw_by_language": ordered_counter(raw_by_language),
        "raw_by_primary_domain": ordered_counter(raw_by_domain),
        "candidates_by_repository": ordered_counter(candidates_by_repository),
        "candidates_by_language": ordered_counter(candidates_by_language),
        "candidates_by_primary_domain": ordered_counter(candidates_by_domain),
        "rejected_by_repository": ordered_counter(rejected_by_repository),
        "message_format": ordered_counter(message_formats),
        "rejection_reasons": ordered_counter(rejection_reasons),
        "warning_flags": ordered_counter(warning_flags),
        "generated_or_vendored_categories": ordered_counter(
            generated_or_vendored_categories
        ),
        "ambiguous_artifact_categories": ordered_counter(
            ambiguous_artifact_categories
        ),
        "repository_source_overrides": ordered_counter(
            repository_source_overrides
        ),
        "context_buckets": ordered_counter(context_buckets),
        "distributions": {
            "diff_bytes": percentiles(diff_sizes),
            "files_changed": percentiles(changed_file_counts),
            "changed_lines": percentiles(changed_line_counts),
            "diff_tokens": percentiles(diff_token_counts),
            "formatted_input_tokens": percentiles(formatted_input_token_counts),
            "total_budget_tokens": percentiles(total_budget_token_counts),
        },
        "exact_unique_patches_after_cheap_filters": len(seen_candidate_patches),
    }


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Classify and deterministically filter raw commit samples in one "
            "canonical pass without modifying them."
        )
    )
    parser.add_argument(
        "raw_root", type=Path, help="Root containing extracted commit folders"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("dataset/inspection"),
        help="Directory for the report and manifests (default: ./dataset/inspection)",
    )
    parser.add_argument(
        "--languages",
        nargs="+",
        default=list(SUPPORTED_LANGUAGES),
        help="Accepted code-language labels (default: the twelve-language set)",
    )
    parser.add_argument(
        "--max-patch-bytes",
        "--max-diff-bytes",
        dest="max_patch_bytes",
        type=int,
        default=16_777_216,
        help=(
            "Emergency safety rejection for unusually large patch files; this is "
            "not the model context limit (default: 16777216)"
        ),
    )
    parser.add_argument(
        "--tokenizer",
        default="unsloth/Qwen3.5-2B",
        help="Target tokenizer name or local path (default: unsloth/Qwen3.5-2B)",
    )
    parser.add_argument(
        "--tokenizer-local-files-only",
        action="store_true",
        help="Do not download tokenizer files; require them in the local cache/path",
    )
    parser.add_argument(
        "--trust-remote-code",
        action="store_true",
        help="Allow custom tokenizer code from the selected model repository",
    )
    parser.add_argument(
        "--max-context-tokens",
        type=int,
        default=131_072,
        help="Maximum input plus reserved output token budget (default: 131072)",
    )
    parser.add_argument(
        "--reserved-output-tokens",
        type=int,
        default=768,
        help="Context reserved for the generated commit message (default: 768)",
    )
    parser.add_argument(
        "--large-file-warning",
        "--max-files",
        dest="large_file_warning",
        type=int,
        default=25,
        help="Flag, but do not reject, commits above this file count (default: 25)",
    )
    parser.add_argument(
        "--large-changed-lines-warning",
        "--max-changed-lines",
        dest="large_changed_lines_warning",
        type=int,
        default=1_500,
        help=(
            "Flag, but do not reject, commits above this changed-line count "
            "(default: 1500)"
        ),
    )
    parser.add_argument(
        "--max-noise-file-ratio",
        type=float,
        default=0.80,
        help=(
            "Flag mixed commits when generated/vendored files reach this ratio; "
            "all-noise commits are rejected (default: 0.80)"
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=min(16, os.cpu_count() or 1),
        help="Concurrent inspection workers (default: min(16, CPU count))",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=1_000,
        help="Print progress after this many samples; 0 disables it (default: 1000)",
    )
    parser.add_argument(
        "--records-per-shard",
        type=int,
        default=10_000,
        help="Maximum JSONL records in each repository shard (default: 10000)",
    )
    parser.add_argument(
        "--token-batch-size",
        type=int,
        default=32,
        help="Number of otherwise-eligible diffs tokenized together (default: 32)",
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="Replace existing report/manifests"
    )
    parser.add_argument(
        "--allow-legacy-rescue-shards",
        action="store_true",
        help=(
            "Allow rescued-*.jsonl files below the output directory. Normally "
            "these are blocked because they duplicate unified candidates."
        ),
    )
    arguments = parser.parse_args()

    unknown_languages = sorted(set(arguments.languages) - set(SUPPORTED_LANGUAGES))
    if unknown_languages:
        parser.error("unknown --languages values: " + ", ".join(unknown_languages))
    arguments.languages = list(dict.fromkeys(arguments.languages))

    if arguments.max_patch_bytes < 1:
        parser.error("--max-patch-bytes must be at least 1")
    if arguments.max_context_tokens < 2:
        parser.error("--max-context-tokens must be at least 2")
    if not 0 < arguments.reserved_output_tokens < arguments.max_context_tokens:
        parser.error(
            "--reserved-output-tokens must be greater than 0 and smaller than "
            "--max-context-tokens"
        )
    if arguments.large_file_warning < 1:
        parser.error("--large-file-warning must be at least 1")
    if arguments.large_changed_lines_warning < 1:
        parser.error("--large-changed-lines-warning must be at least 1")
    if not 0 < arguments.max_noise_file_ratio <= 1:
        parser.error("--max-noise-file-ratio must be greater than 0 and at most 1")
    if arguments.workers < 1:
        parser.error("--workers must be at least 1")
    if arguments.progress_every < 0:
        parser.error("--progress-every cannot be negative")
    if arguments.records_per_shard < 1:
        parser.error("--records-per-shard must be at least 1")
    if arguments.token_batch_size < 1:
        parser.error("--token-batch-size must be at least 1")
    return arguments


def main() -> int:
    arguments = parse_arguments()
    raw_root = arguments.raw_root.expanduser().resolve()
    output_dir = arguments.output_dir.expanduser().resolve()
    if not raw_root.is_dir():
        print(f"error: raw root is not a directory: {raw_root}", file=sys.stderr)
        return 2

    metadata_iterator = discover_sample_metadata(raw_root)
    try:
        first_metadata_path = next(metadata_iterator)
    except StopIteration:
        print(f"error: no commit samples found below {raw_root}", file=sys.stderr)
        return 2
    except InspectionFailure as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    metadata_paths = chain((first_metadata_path,), metadata_iterator)

    settings = Settings(
        raw_root=raw_root,
        supported_languages=frozenset(arguments.languages),
        max_patch_bytes=arguments.max_patch_bytes,
        max_context_tokens=arguments.max_context_tokens,
        reserved_output_tokens=arguments.reserved_output_tokens,
        large_file_warning=arguments.large_file_warning,
        large_changed_lines_warning=arguments.large_changed_lines_warning,
        max_noise_file_ratio=arguments.max_noise_file_ratio,
    )
    report_path = output_dir / "corpus_inventory.json"
    legacy_paths = (
        output_dir / "candidate_manifest.jsonl",
        output_dir / "rejected_manifest.jsonl",
    )
    legacy_rescue_shard = (
        next(output_dir.rglob("rescued-*.jsonl"), None)
        if output_dir.is_dir()
        else None
    )
    if legacy_rescue_shard is not None and not arguments.allow_legacy_rescue_shards:
        print(
            "error: legacy rescued shards exist below the output directory and "
            "would duplicate unified candidates: "
            f"{legacy_rescue_shard}; use a clean output directory or pass "
            "--allow-legacy-rescue-shards only if downstream discovery excludes them",
            file=sys.stderr,
        )
        return 1
    if not arguments.overwrite:
        existing_outputs = [
            str(path) for path in (report_path, *legacy_paths) if path.exists()
        ]
        if output_dir.is_dir():
            existing_shard = next(
                (
                    path
                    for pattern in ("candidates-*.jsonl", "rejected-*.jsonl")
                    for path in output_dir.rglob(pattern)
                ),
                None,
            )
            if existing_shard is not None:
                existing_outputs.append(str(existing_shard))
        if existing_outputs:
            print(
                "error: output already exists; pass --overwrite to replace it: "
                + ", ".join(existing_outputs),
                file=sys.stderr,
            )
            return 1

    try:
        token_counter = ExactTokenCounter(
            arguments.tokenizer,
            local_files_only=arguments.tokenizer_local_files_only,
            trust_remote_code=arguments.trust_remote_code,
        )
    except InspectionFailure as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    candidates_writer = ShardedManifestWriter(
        output_dir,
        "candidates",
        arguments.records_per_shard,
        arguments.overwrite,
    )
    rejected_writer = ShardedManifestWriter(
        output_dir,
        "rejected",
        arguments.records_per_shard,
        arguments.overwrite,
    )
    report_file: TextIO | None = None
    report_temporary: Path | None = None
    try:
        report_file, report_temporary = prepare_output(report_path, arguments.overwrite)
        summary = inspect_corpus(
            metadata_paths,
            settings,
            token_counter,
            candidates_writer,
            rejected_writer,
            arguments.workers,
            arguments.token_batch_size,
            arguments.progress_every,
        )
        report = {
            "schema_version": 6,
            "pipeline_mode": "unified_single_pass",
            "rescue_pass_required": False,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "raw_root": str(raw_root),
            "supported_languages": list(arguments.languages),
            "tokenizer": arguments.tokenizer,
            "prompt": {
                "system": SYSTEM_PROMPT,
                "user_prefix": USER_PROMPT_PREFIX,
                "add_generation_prompt": True,
            },
            "thresholds": {
                "max_patch_bytes": arguments.max_patch_bytes,
                "max_context_tokens": arguments.max_context_tokens,
                "reserved_output_tokens": arguments.reserved_output_tokens,
                "large_file_warning": arguments.large_file_warning,
                "large_changed_lines_warning": arguments.large_changed_lines_warning,
                "max_noise_file_ratio": arguments.max_noise_file_ratio,
                "records_per_shard": arguments.records_per_shard,
                "token_batch_size": arguments.token_batch_size,
            },
            "summary": summary,
            "outputs": {
                "candidate_shards": candidates_writer.shards,
                "rejected_shards": rejected_writer.shards,
            },
            "limitations": [
                (
                    "Language and domain labels are inferred from changed paths; "
                    "they are deterministic heuristics, not semantic analysis."
                ),
                (
                    "A standalone .h change with no C/C++ evidence defaults to C "
                    "and is flagged ambiguous_c_header_defaulted_to_c."
                ),
                (
                    "Bot authors cannot be detected because author identity is "
                    "not stored in commit.json."
                ),
                (
                    "Generated/vendored and low-signal detection is path/message "
                    "heuristic based."
                ),
                (
                    "Generated/vendor directory rules remain corpus-wide by "
                    "default; narrowly allowlisted repository source prefixes "
                    "are exempted only from their matching directory rule and "
                    "are exposed as repository_source_path_override flags."
                ),
                (
                    "Snapshot, baseline, and golden paths remain eligible but "
                    "are exposed as audit flags."
                ),
                (
                    "estimated_diff_tokens is retained for comparison; diff_tokens "
                    "and formatted_input_tokens use the exact target tokenizer."
                ),
                (
                    "File and changed-line thresholds produce warning flags, not "
                    "rejection reasons."
                ),
                (
                    "Semantic coherence and factual message quality require the "
                    "later teacher stage."
                ),
            ],
        }
        json.dump(report, report_file, ensure_ascii=False, indent=2, sort_keys=True)
        report_file.write("\n")

        # Fully write and fsync every staged output before publishing. The
        # inventory is renamed last and acts as the run-completion marker.
        candidates_writer.finish()
        rejected_writer.finish()
        report_file.flush()
        os.fsync(report_file.fileno())
        report_file.close()
        report_file = None

        candidates_writer.publish()
        rejected_writer.publish()
        if arguments.overwrite:
            remove_stale_shards(output_dir, (candidates_writer, rejected_writer))
            for legacy_path in legacy_paths:
                legacy_path.unlink(missing_ok=True)
        os.replace(report_temporary, report_path)
        report_temporary = None
    except (InspectionFailure, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        candidates_writer.abort()
        rejected_writer.abort()
        if report_file is not None:
            report_file.close()
        if report_temporary is not None:
            report_temporary.unlink(missing_ok=True)

    print(f"Inspected: {summary['raw_samples']:,}")
    print(f"Candidates: {summary['candidate_samples']:,}")
    print(f"Rejected: {summary['rejected_samples']:,}")
    print(f"Report: {report_path}")
    print(f"Candidate shards: {len(candidates_writer.shards):,}")
    print(f"Rejected shards: {len(rejected_writer.shards):,}")
    print("Separate rescue pass required: no")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
