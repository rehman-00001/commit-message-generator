#!/usr/bin/env python3
"""Clone and validate repositories used by the commit-message corpus.

The catalog keeps the original 24 repositories and adds deliberately
over-provisioned Kotlin, Rust, JavaScript, C++, HTML, and CSS pools.  Each
target has more than 90,000 commits of approximate repository history before
the downstream language and eligibility filters are applied.

Clones are full-history, default-branch-only, tag-free, and Git-LFS-light.
Re-running the script validates and skips existing clones without fetching or
changing their working trees.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Iterable, Sequence


TARGET_LANGUAGES = ("Kotlin", "Rust", "JavaScript", "C++", "HTML", "CSS")
MIN_APPROXIMATE_HISTORY = 90_000


@dataclass(frozen=True)
class Repository:
    repository: str
    clone_url: str
    local_directory: str
    cohort: str = "baseline"
    targets: tuple[str, ...] = ()
    approximate_commits: int | None = None
    tier: str = "core"
    license_paths: tuple[str, ...] = ()


def github_repository(
    repository: str,
    local_directory: str,
    *,
    cohort: str = "expansion",
    targets: Sequence[str] = (),
    approximate_commits: int | None = None,
    tier: str = "core",
    license_paths: Sequence[str] = (),
) -> Repository:
    return Repository(
        repository=repository,
        clone_url=f"https://github.com/{repository}.git",
        local_directory=local_directory,
        cohort=cohort,
        targets=tuple(targets),
        approximate_commits=approximate_commits,
        tier=tier,
        license_paths=tuple(license_paths),
    )


# The first 24 entries are the original permissively licensed catalog.  The
# remaining entries are the six-language expansion.  Approximate counts are
# snapshots of the repositories' default-branch histories on 2026-08-19;
# they are planning upper bounds, not promises of eligible language records.
REPOSITORIES: tuple[Repository, ...] = (
    github_repository("apache/kafka", "apache-kafka", cohort="baseline"),
    github_repository("apache/beam", "apache-beam", cohort="baseline"),
    github_repository("apache/flink", "apache-flink", cohort="baseline"),
    github_repository("quarkusio/quarkus", "quarkus", cohort="baseline"),
    github_repository("microsoft/vscode", "vscode", cohort="baseline"),
    github_repository("vercel/next.js", "next.js", cohort="baseline"),
    github_repository("vitejs/vite", "vite", cohort="baseline"),
    github_repository("microsoft/TypeScript", "typescript", cohort="baseline"),
    github_repository("django/django", "django", cohort="baseline"),
    github_repository(
        "scikit-learn/scikit-learn", "scikit-learn", cohort="baseline"
    ),
    github_repository("pydantic/pydantic", "pydantic", cohort="baseline"),
    github_repository(
        "huggingface/transformers", "transformers", cohort="baseline"
    ),
    github_repository(
        "prometheus/prometheus", "prometheus", cohort="baseline"
    ),
    github_repository("caddyserver/caddy", "caddy", cohort="baseline"),
    github_repository(
        "kubernetes/kubernetes", "kubernetes", cohort="baseline"
    ),
    Repository(
        repository="gitlab-org/gitlab-runner",
        clone_url="https://gitlab.com/gitlab-org/gitlab-runner.git",
        local_directory="gitlab-runner",
        cohort="baseline",
    ),
    github_repository("dotnet/runtime", "dotnet-runtime", cohort="baseline"),
    github_repository("dotnet/maui", "dotnet-maui", cohort="baseline"),
    github_repository(
        "AvaloniaUI/Avalonia", "avalonia", cohort="baseline"
    ),
    github_repository(
        "dotnet/aspnetcore", "dotnet-aspnetcore", cohort="baseline"
    ),
    github_repository("libuv/libuv", "libuv", cohort="baseline"),
    github_repository(
        "microsoft/terminal",
        "microsoft-terminal",
        cohort="baseline",
        targets=("C++",),
    ),
    github_repository(
        "tokio-rs/tokio",
        "tokio",
        cohort="baseline",
        targets=("Rust",),
    ),
    github_repository(
        "ktorio/ktor",
        "ktor",
        cohort="baseline",
        targets=("Kotlin",),
        approximate_commits=6_860,
    ),

    # Kotlin: ~60K across diverse projects, plus the compiler-history reserve.
    github_repository(
        "Kotlin/kotlinx.coroutines",
        "kotlinx-coroutines",
        targets=("Kotlin",),
        approximate_commits=3_223,
    ),
    github_repository(
        "arrow-kt/arrow",
        "arrow",
        targets=("Kotlin",),
        approximate_commits=6_226,
    ),
    github_repository(
        "detekt/detekt",
        "detekt",
        targets=("Kotlin",),
        approximate_commits=7_352,
    ),
    github_repository(
        "InsertKoinIO/koin",
        "koin",
        targets=("Kotlin",),
        approximate_commits=3_494,
    ),
    github_repository(
        "JetBrains/Exposed",
        "jetbrains-exposed",
        targets=("Kotlin",),
        approximate_commits=3_166,
    ),
    github_repository(
        "Kotlin/kotlinx.serialization",
        "kotlinx-serialization",
        targets=("Kotlin",),
        approximate_commits=1_441,
    ),
    github_repository(
        "android/nowinandroid",
        "now-in-android",
        targets=("Kotlin",),
        approximate_commits=3_039,
    ),
    github_repository(
        "lysine-dev/okhttp",
        "okhttp",
        targets=("Kotlin",),
        approximate_commits=6_421,
    ),
    github_repository(
        "JetBrains/compose-multiplatform",
        "compose-multiplatform",
        targets=("Kotlin",),
        approximate_commits=2_794,
    ),
    github_repository(
        "sqldelight/sqldelight",
        "sqldelight",
        targets=("Kotlin",),
        approximate_commits=3_788,
    ),
    github_repository(
        "apollographql/apollo-kotlin",
        "apollo-kotlin",
        targets=("Kotlin",),
        approximate_commits=4_528,
    ),
    github_repository(
        "coil-kt/coil",
        "coil",
        targets=("Kotlin",),
        approximate_commits=2_413,
    ),
    github_repository(
        "square/leakcanary",
        "leakcanary",
        targets=("Kotlin",),
        approximate_commits=2_760,
    ),
    github_repository(
        "square/moshi",
        "moshi",
        targets=("Kotlin",),
        approximate_commits=1_501,
    ),
    github_repository(
        "realm/realm-kotlin",
        "realm-kotlin",
        targets=("Kotlin",),
        approximate_commits=1_054,
    ),
    github_repository(
        "JetBrains/kotlin",
        "kotlin-compiler",
        targets=("Kotlin",),
        approximate_commits=141_494,
        tier="reserve",
    ),

    # Rust: ~79K core history plus rust-analyzer as a reserve.
    github_repository(
        "rust-lang/cargo",
        "cargo",
        targets=("Rust",),
        approximate_commits=23_051,
    ),
    github_repository(
        "bevyengine/bevy",
        "bevy",
        targets=("Rust",),
        approximate_commits=11_986,
    ),
    github_repository(
        "nushell/nushell",
        "nushell",
        targets=("Rust",),
        approximate_commits=11_771,
    ),
    github_repository(
        "clap-rs/clap",
        "clap",
        targets=("Rust",),
        approximate_commits=9_073,
    ),
    github_repository(
        "starship/starship",
        "starship",
        targets=("Rust",),
        approximate_commits=4_374,
    ),
    github_repository(
        "serde-rs/serde",
        "serde",
        targets=("Rust",),
        approximate_commits=4_363,
    ),
    github_repository(
        "BurntSushi/ripgrep",
        "ripgrep",
        targets=("Rust",),
        approximate_commits=2_287,
    ),
    github_repository(
        "swc-project/swc",
        "swc",
        targets=("Rust",),
        approximate_commits=12_072,
    ),
    github_repository(
        "rust-lang/rust-analyzer",
        "rust-analyzer",
        targets=("Rust",),
        approximate_commits=41_277,
        tier="reserve",
    ),

    # JavaScript: ~97K across eight independently maintained projects, plus
    # Node.js as a cross-language JavaScript/C++ reserve.
    github_repository(
        "eslint/eslint",
        "eslint",
        targets=("JavaScript",),
        approximate_commits=10_975,
    ),
    github_repository(
        "babel/babel",
        "babel",
        targets=("JavaScript",),
        approximate_commits=18_608,
    ),
    github_repository(
        "react/react",
        "react",
        targets=("JavaScript",),
        approximate_commits=21_639,
    ),
    github_repository(
        "webpack/webpack",
        "webpack",
        targets=("JavaScript",),
        approximate_commits=19_238,
    ),
    github_repository(
        "jquery/jquery",
        "jquery",
        targets=("JavaScript",),
        approximate_commits=6_852,
    ),
    github_repository(
        "expressjs/express",
        "express",
        targets=("JavaScript",),
        approximate_commits=6_158,
    ),
    github_repository(
        "prettier/prettier",
        "prettier",
        targets=("JavaScript",),
        approximate_commits=11_740,
    ),
    github_repository(
        "axios/axios",
        "axios",
        targets=("JavaScript",),
        approximate_commits=2_175,
    ),
    github_repository(
        "nodejs/node",
        "nodejs",
        targets=("JavaScript", "C++"),
        approximate_commits=47_921,
        tier="reserve",
    ),

    # C++: ~53K core history plus mixed-language reserves.
    github_repository(
        "fmtlib/fmt",
        "fmt",
        targets=("C++",),
        approximate_commits=7_948,
    ),
    github_repository(
        "nlohmann/json",
        "nlohmann-json",
        targets=("C++",),
        approximate_commits=5_040,
    ),
    github_repository(
        "google/googletest",
        "googletest",
        targets=("C++",),
        approximate_commits=4_659,
    ),
    github_repository(
        "catchorg/Catch2",
        "catch2",
        targets=("C++",),
        approximate_commits=4_790,
    ),
    github_repository(
        "google/flatbuffers",
        "flatbuffers",
        targets=("C++",),
        approximate_commits=3_408,
    ),
    github_repository(
        "gabime/spdlog",
        "spdlog",
        targets=("C++",),
        approximate_commits=4_498,
    ),
    github_repository(
        "capnproto/capnproto",
        "capnproto",
        targets=("C++",),
        approximate_commits=5_358,
    ),
    github_repository(
        "facebook/folly",
        "folly",
        targets=("C++",),
        approximate_commits=17_273,
    ),
    github_repository(
        "protocolbuffers/protobuf",
        "protobuf",
        targets=("C++",),
        approximate_commits=23_856,
        tier="reserve",
    ),
    github_repository(
        "microsoft/onnxruntime",
        "onnxruntime",
        targets=("C++",),
        approximate_commits=15_252,
        tier="reserve",
    ),

    # Shared HTML/CSS sources. WPT is deliberately a reserve because its
    # history is test-heavy and must be capped during balanced selection.
    github_repository(
        "h5bp/html5-boilerplate",
        "html5-boilerplate",
        targets=("HTML", "CSS"),
        approximate_commits=2_647,
    ),
    github_repository(
        "mdn/learning-area",
        "mdn-learning-area",
        targets=("HTML", "CSS"),
        approximate_commits=1_098,
    ),
    github_repository(
        "mdn/css-examples",
        "mdn-css-examples",
        targets=("HTML", "CSS"),
        approximate_commits=625,
    ),
    github_repository(
        "microsoft/Web-Dev-For-Beginners",
        "web-dev-for-beginners",
        targets=("HTML", "CSS"),
        approximate_commits=2_603,
    ),
    github_repository(
        "ColorlibHQ/AdminLTE",
        "adminlte",
        targets=("HTML", "CSS"),
        approximate_commits=2_917,
    ),
    github_repository(
        "tabler/tabler",
        "tabler",
        targets=("HTML", "CSS"),
        approximate_commits=3_317,
    ),
    github_repository(
        "mmistakes/minimal-mistakes",
        "minimal-mistakes",
        targets=("HTML", "CSS"),
        approximate_commits=2_913,
    ),
    github_repository(
        "just-the-docs/just-the-docs",
        "just-the-docs",
        targets=("HTML", "CSS"),
        approximate_commits=1_566,
    ),
    github_repository(
        "jekyll/minima",
        "jekyll-minima",
        targets=("HTML", "CSS"),
        approximate_commits=562,
    ),
    github_repository(
        "daattali/beautiful-jekyll",
        "beautiful-jekyll",
        targets=("HTML", "CSS"),
        approximate_commits=949,
    ),
    github_repository(
        "coreui/coreui-free-bootstrap-admin-template",
        "coreui-free-bootstrap-admin-template",
        targets=("HTML", "CSS"),
        approximate_commits=819,
    ),
    github_repository(
        "themesberg/flowbite",
        "flowbite",
        targets=("HTML", "CSS"),
        approximate_commits=2_789,
    ),
    github_repository(
        "web-platform-tests/wpt",
        "web-platform-tests",
        targets=("HTML", "CSS"),
        approximate_commits=74_914,
        tier="reserve",
    ),

    # Additional CSS and CSS-preprocessor ecosystems. Bootstrap, Primer,
    # Bulma, and Pico only help the CSS target if SCSS/Sass is normalized into
    # that bucket or eligible hand-written .css changes remain after filtering.
    github_repository(
        "pure-css/pure",
        "pure-css",
        targets=("CSS",),
        approximate_commits=992,
    ),
    github_repository(
        "necolas/normalize.css",
        "normalize-css",
        targets=("CSS",),
        approximate_commits=360,
    ),
    github_repository(
        "tachyons-css/tachyons",
        "tachyons",
        targets=("CSS",),
        approximate_commits=1_242,
    ),
    github_repository(
        "argyleink/open-props",
        "open-props",
        targets=("CSS",),
        approximate_commits=852,
    ),
    github_repository(
        "primer/css",
        "primer-css",
        targets=("CSS",),
        approximate_commits=6_941,
    ),
    github_repository(
        "twbs/bootstrap",
        "bootstrap",
        targets=("CSS",),
        approximate_commits=23_285,
    ),
    github_repository(
        "picocss/pico",
        "pico-css",
        targets=("CSS",),
        approximate_commits=993,
    ),
    github_repository(
        "jgthms/bulma",
        "bulma",
        targets=("CSS",),
        approximate_commits=1_946,
    ),
)


class RepositoryError(RuntimeError):
    """A repository is unavailable or does not satisfy corpus requirements."""


def run_command(
    arguments: Sequence[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    text: bool = True,
    check: bool = True,
    capture_output: bool = True,
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    completed = subprocess.run(
        list(arguments),
        cwd=cwd,
        env=env,
        check=False,
        capture_output=capture_output,
        text=text,
    )
    if check and completed.returncode != 0:
        stderr = completed.stderr.strip() if completed.stderr else ""
        detail = f": {stderr}" if stderr else ""
        raise RepositoryError(f"command failed ({' '.join(arguments)}){detail}")
    return completed


def git(
    repository_dir: Path,
    *arguments: str,
    text: bool = True,
    check: bool = True,
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    return run_command(
        ("git", "-C", str(repository_dir), *arguments),
        text=text,
        check=check,
    )


def normalize_remote_url(value: str) -> str:
    normalized = value.strip().rstrip("/")
    if normalized.endswith(".git"):
        normalized = normalized[:-4]
    return normalized.casefold()


def resolve_remote_default_branch(clone_url: str) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    completed = run_command(
        ("git", "ls-remote", "--symref", clone_url, "HEAD"),
        env=env,
        check=False,
    )
    if completed.returncode != 0:
        return ""

    for line in completed.stdout.splitlines():
        match = re.match(r"ref:\s+refs/heads/(\S+)\s+HEAD$", line)
        if match:
            return match.group(1)
    return ""


def existing_default_branch(repository_dir: Path) -> str:
    remote_head = git(
        repository_dir,
        "symbolic-ref",
        "--quiet",
        "--short",
        "refs/remotes/origin/HEAD",
        check=False,
    )
    if remote_head.returncode == 0:
        value = remote_head.stdout.strip()
        if value.startswith("origin/"):
            return value.removeprefix("origin/")

    local_head = git(
        repository_dir,
        "symbolic-ref",
        "--quiet",
        "--short",
        "HEAD",
        check=False,
    )
    return local_head.stdout.strip() if local_head.returncode == 0 else ""


LICENSE_NAME_PATTERN = re.compile(
    r"^(?:licen[cs]e|copying|copyright|unlicense)(?:[-_.].*)?$",
    re.IGNORECASE,
)


def license_sort_key(path: str) -> tuple[int, int, str]:
    basename = Path(path).name.casefold()
    if basename.startswith(("license", "licence")):
        kind_rank = 0
    elif basename.startswith("copying"):
        kind_rank = 1
    elif basename.startswith("unlicense"):
        kind_rank = 2
    else:
        kind_rank = 3
    return (path.count("/"), kind_rank, path.casefold())


def tree_names(repository_dir: Path, path: str | None = None) -> list[str]:
    arguments = ["ls-tree", "-z", "--name-only"]
    if path is not None:
        arguments.append("-r")
    arguments.append("HEAD")
    if path is not None:
        arguments.extend(("--", path))
    completed = git(repository_dir, *arguments, text=False)
    return [
        item.decode("utf-8", errors="surrogateescape")
        for item in completed.stdout.split(b"\0")
        if item
    ]


def git_object_type(repository_dir: Path, object_spec: str) -> str:
    completed = git(
        repository_dir,
        "cat-file",
        "-t",
        object_spec,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else ""


def discover_license_paths(
    repository: Repository, repository_dir: Path
) -> tuple[str, ...]:
    if repository.license_paths:
        missing = [
            path
            for path in repository.license_paths
            if git_object_type(repository_dir, f"HEAD:{path}") != "blob"
        ]
        if missing:
            raise RepositoryError(
                "expected license file(s) missing at HEAD: " + ", ".join(missing)
            )
        return repository.license_paths

    root_names = tree_names(repository_dir)
    root_license_files = sorted(
        (
            name
            for name in root_names
            if "/" not in name
            and LICENSE_NAME_PATTERN.match(name)
            and git_object_type(repository_dir, f"HEAD:{name}") == "blob"
        ),
        key=license_sort_key,
    )
    if root_license_files:
        return tuple(root_license_files)

    root_lookup = {name.casefold(): name for name in root_names}
    for directory_name in ("license", "licenses"):
        actual_directory = root_lookup.get(directory_name)
        if actual_directory is None:
            continue
        nested_names = tree_names(repository_dir, actual_directory)
        nested_licenses = sorted(
            (
                name
                for name in nested_names
                if LICENSE_NAME_PATTERN.match(Path(name).name)
                and git_object_type(repository_dir, f"HEAD:{name}") == "blob"
            ),
            key=license_sort_key,
        )
        if nested_licenses:
            return (nested_licenses[0],)

    raise RepositoryError(
        "no root license file was found; add an explicit license_paths entry"
    )


def read_git_blob(repository_dir: Path, object_spec: str) -> bytes:
    completed = git(repository_dir, "show", object_spec, text=False)
    return completed.stdout


def clone_repository(repository: Repository, destination: Path) -> str:
    default_branch = resolve_remote_default_branch(repository.clone_url)
    if not default_branch:
        raise RepositoryError("could not resolve the remote default branch")

    repository_dir = destination / repository.local_directory
    print(
        f"  Cloning full '{default_branch}' history into {repository_dir}",
        flush=True,
    )
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    completed = run_command(
        (
            "git",
            "clone",
            "--origin",
            "origin",
            "--single-branch",
            "--branch",
            default_branch,
            "--no-tags",
            "--",
            repository.clone_url,
            str(repository_dir),
        ),
        env=env,
        check=False,
        capture_output=False,
    )
    if completed.returncode != 0:
        raise RepositoryError(
            "clone failed; re-run the script to retry this repository"
        )
    return default_branch


def validate_existing_repository(
    repository: Repository, repository_dir: Path
) -> str:
    inside_work_tree = git(
        repository_dir,
        "rev-parse",
        "--is-inside-work-tree",
        check=False,
    )
    if inside_work_tree.returncode != 0 or inside_work_tree.stdout.strip() != "true":
        raise RepositoryError(
            "path exists but is not a Git working tree; leaving it untouched"
        )

    origin = git(
        repository_dir, "remote", "get-url", "origin", check=False
    )
    origin_url = origin.stdout.strip() if origin.returncode == 0 else ""
    if not origin_url or normalize_remote_url(origin_url) != normalize_remote_url(
        repository.clone_url
    ):
        raise RepositoryError(
            "origin does not match the expected repository; leaving it untouched\n"
            f"         expected: {repository.clone_url}\n"
            f"         actual:   {origin_url or '<missing>'}"
        )

    shallow = git(repository_dir, "rev-parse", "--is-shallow-repository")
    if shallow.stdout.strip() == "true":
        raise RepositoryError(
            "existing repository is shallow; complete or move it manually"
        )

    readable_head = git(
        repository_dir, "rev-parse", "--verify", "HEAD", check=False
    )
    if readable_head.returncode != 0:
        raise RepositoryError(
            "existing repository has no readable HEAD; leaving it untouched"
        )

    default_branch = existing_default_branch(repository_dir)
    if not default_branch:
        raise RepositoryError(
            "cannot determine the existing clone's default branch"
        )
    return default_branch


def build_manifest_row(
    repository: Repository,
    repository_dir: Path,
    default_branch: str,
) -> list[str]:
    license_paths = discover_license_paths(repository, repository_dir)
    head_sha = git(repository_dir, "rev-parse", "HEAD").stdout.strip()
    commit_count = git(
        repository_dir, "rev-list", "--count", "HEAD"
    ).stdout.strip()

    license_blob_shas: list[str] = []
    license_sha256s: list[str] = []
    for license_path in license_paths:
        license_blob_shas.append(
            git(repository_dir, "rev-parse", f"HEAD:{license_path}").stdout.strip()
        )
        license_sha256s.append(
            hashlib.sha256(
                read_git_blob(repository_dir, f"HEAD:{license_path}")
            ).hexdigest()
        )

    captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        repository.repository,
        repository.clone_url,
        repository.local_directory,
        default_branch,
        head_sha,
        commit_count,
        ";".join(license_paths),
        ";".join(license_blob_shas),
        ";".join(license_sha256s),
        captured_at,
    ]


def repository_history_by_language(
    repositories: Iterable[Repository],
) -> dict[str, int]:
    totals = {language: 0 for language in TARGET_LANGUAGES}
    for repository in repositories:
        if repository.approximate_commits is None:
            continue
        for target in repository.targets:
            totals[target] += repository.approximate_commits
    return totals


def validate_catalog() -> None:
    repository_ids: set[str] = set()
    local_directories: set[str] = set()
    for repository in REPOSITORIES:
        if repository.repository.casefold() in repository_ids:
            raise RuntimeError(f"duplicate repository: {repository.repository}")
        repository_ids.add(repository.repository.casefold())

        if repository.local_directory.casefold() in local_directories:
            raise RuntimeError(
                f"duplicate local directory: {repository.local_directory}"
            )
        local_directories.add(repository.local_directory.casefold())

        unknown_targets = set(repository.targets) - set(TARGET_LANGUAGES)
        if unknown_targets:
            raise RuntimeError(
                f"unknown targets for {repository.repository}: "
                + ", ".join(sorted(unknown_targets))
            )

    totals = repository_history_by_language(REPOSITORIES)
    below_target = {
        language: count
        for language, count in totals.items()
        if count < MIN_APPROXIMATE_HISTORY
    }
    if below_target:
        detail = ", ".join(
            f"{language}={count:,}" for language, count in below_target.items()
        )
        raise RuntimeError(f"catalog is below the 90K planning floor: {detail}")


LANGUAGE_ALIASES = {
    "kotlin": "Kotlin",
    "rust": "Rust",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "c++": "C++",
    "cpp": "C++",
    "html": "HTML",
    "css": "CSS",
}


def parse_language(value: str) -> str:
    canonical = LANGUAGE_ALIASES.get(value.casefold())
    if canonical is None:
        choices = ", ".join(LANGUAGE_ALIASES)
        raise argparse.ArgumentTypeError(
            f"unknown language '{value}'; choose one of: {choices}"
        )
    return canonical


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Clone full default-branch histories for the commit-message "
            "training corpus. Existing valid clones are skipped."
        )
    )
    parser.add_argument(
        "destination",
        nargs="?",
        default="./training-repositories",
        type=Path,
        help="repository destination (default: ./training-repositories)",
    )
    parser.add_argument(
        "--languages",
        nargs="+",
        type=parse_language,
        metavar="LANGUAGE",
        help=(
            "clone only repositories assigned to these targets; accepts "
            "kotlin, rust, javascript/js, cpp/c++, html, and css"
        ),
    )
    parser.add_argument(
        "--only-new",
        action="store_true",
        help="process only the newly added six-language expansion",
    )
    parser.add_argument(
        "--exclude-reserves",
        action="store_true",
        help="skip giant/test-heavy reserve repositories",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="print the selected catalog and approximate history totals, then exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show which repositories would be cloned or validated without changes",
    )
    return parser.parse_args(argv)


def select_repositories(arguments: argparse.Namespace) -> list[Repository]:
    selected_languages = set(arguments.languages or ())
    selected: list[Repository] = []
    for repository in REPOSITORIES:
        if arguments.only_new and repository.cohort != "expansion":
            continue
        if arguments.exclude_reserves and repository.tier == "reserve":
            continue
        if selected_languages and not selected_languages.intersection(
            repository.targets
        ):
            continue
        selected.append(repository)
    return selected


def print_catalog(repositories: Sequence[Repository]) -> None:
    print(f"Repositories: {len(repositories)}")
    print("Approximate raw repository history by target:")
    totals = repository_history_by_language(repositories)
    for language in TARGET_LANGUAGES:
        print(f"  {language:10} {totals[language]:>9,}")
    print()
    for repository in repositories:
        targets = ",".join(repository.targets) if repository.targets else "baseline"
        commits = (
            f"~{repository.approximate_commits:,}"
            if repository.approximate_commits is not None
            else "unspecified"
        )
        print(
            f"{repository.repository:48} "
            f"targets={targets:15} tier={repository.tier:7} history={commits}"
        )


MANIFEST_HEADER = (
    "repository",
    "remote_url",
    "local_directory",
    "default_branch",
    "head_sha",
    "commits_reachable",
    "license_path",
    "license_blob_sha",
    "license_sha256",
    "captured_at_utc",
)


def write_manifest(
    destination: Path, rows: Sequence[Sequence[str]], partial: bool
) -> Path:
    manifest_path = destination / (
        "repository_manifest.partial.tsv" if partial else "repository_manifest.tsv"
    )
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination,
        prefix=".repository_manifest.",
        suffix=".tsv",
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(MANIFEST_HEADER)
            writer.writerows(rows)
        os.replace(temporary_path, manifest_path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise
    return manifest_path


def read_complete_manifest(destination: Path) -> list[list[str]]:
    manifest_path = destination / "repository_manifest.tsv"
    if not manifest_path.is_file():
        return []

    with manifest_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        rows = list(reader)
    if not rows:
        return []
    if tuple(rows[0]) != MANIFEST_HEADER:
        raise RepositoryError(
            f"existing manifest has an unexpected schema: {manifest_path}"
        )
    return [row for row in rows[1:] if len(row) == len(MANIFEST_HEADER)]


def merge_manifest_rows(
    existing_rows: Sequence[Sequence[str]],
    new_rows: Sequence[Sequence[str]],
) -> list[list[str]]:
    rows_by_repository = {
        row[0].casefold(): list(row) for row in existing_rows if row
    }
    for row in new_rows:
        rows_by_repository[row[0].casefold()] = list(row)

    catalog_order = {
        repository.repository.casefold(): index
        for index, repository in enumerate(REPOSITORIES)
    }
    return sorted(
        rows_by_repository.values(),
        key=lambda row: (
            catalog_order.get(row[0].casefold(), len(catalog_order)),
            row[0].casefold(),
        ),
    )


def process_repositories(
    destination: Path,
    repositories: Sequence[Repository],
    *,
    merge_existing_manifest: bool = False,
) -> int:
    destination.mkdir(parents=True, exist_ok=True)
    successful_rows: list[list[str]] = []
    failures: list[str] = []
    downloaded_count = 0
    skipped_count = 0

    print(f"Destination: {destination}")
    print(f"Repositories: {len(repositories)}")
    print("Mode: full default-branch history, no tags, no Git LFS payloads")

    for repository in repositories:
        print(f"\n[{repository.repository}]")
        repository_dir = destination / repository.local_directory
        try:
            if repository_dir.exists():
                default_branch = validate_existing_repository(
                    repository, repository_dir
                )
                skipped_count += 1
                print(
                    "  Already present; skipping download and leaving the "
                    "checkout unchanged"
                )
            else:
                default_branch = clone_repository(repository, destination)
                downloaded_count += 1

            row = build_manifest_row(repository, repository_dir, default_branch)
            successful_rows.append(row)
            print(f"  Ready: {int(row[5]):,} commits at {row[4]}")
        except RepositoryError as error:
            failures.append(repository.repository)
            print(f"  ERROR: {error}", file=sys.stderr)

    manifest_rows: Sequence[Sequence[str]] = successful_rows
    if merge_existing_manifest and not failures:
        try:
            manifest_rows = merge_manifest_rows(
                read_complete_manifest(destination), successful_rows
            )
        except RepositoryError as error:
            failures.append("repository_manifest.tsv")
            print(f"  ERROR: {error}", file=sys.stderr)

    manifest_path = write_manifest(
        destination, manifest_rows, partial=bool(failures)
    )
    print(f"\nManifest: {manifest_path}")
    print(f"Successful: {len(successful_rows)} / {len(repositories)}")
    print(f"Newly cloned: {downloaded_count}")
    print(f"Skipped existing: {skipped_count}")

    if failures:
        print("Failed or invalid repositories:", file=sys.stderr)
        for repository_id in failures:
            print(f"  - {repository_id}", file=sys.stderr)
        print(
            "Correct the reported issue and re-run the same command.",
            file=sys.stderr,
        )
        return 1

    print("All repositories are ready.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    validate_catalog()
    arguments = parse_arguments(argv if argv is not None else sys.argv[1:])
    repositories = select_repositories(arguments)
    if not repositories:
        print("No repositories match the selected filters.", file=sys.stderr)
        return 2

    if arguments.list:
        print_catalog(repositories)
        return 0

    if shutil.which("git") is None:
        print("Error: git is required but was not found in PATH.", file=sys.stderr)
        return 1

    if arguments.dry_run:
        print_catalog(repositories)
        print(f"\nDestination: {arguments.destination}")
        for repository in repositories:
            repository_dir = arguments.destination / repository.local_directory
            action = "validate and skip" if repository_dir.exists() else "clone"
            print(f"  {action:17} {repository.repository} -> {repository_dir}")
        return 0

    return process_repositories(
        arguments.destination,
        repositories,
        merge_existing_manifest=len(repositories) != len(REPOSITORIES),
    )


if __name__ == "__main__":
    raise SystemExit(main())
