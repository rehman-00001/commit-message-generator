#!/usr/bin/env python3
"""Generate a detailed aggregate report for the unified single-pass corpus."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from generate_aggregate_report import (
    METRICS,
    PERCENTILES,
    iter_records,
    markdown_table,
    nearest_rank,
    number,
    pct,
    read_json,
)


def language_label(record: dict) -> str:
    return record.get("language") or "<non-code>"


def language_combination(record: dict) -> str:
    languages = record.get("detected_languages") or []
    return "+".join(sorted(languages)) if languages else "<non-code>"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reports-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    root = args.reports_root.resolve()
    inventory = read_json(root / "corpus_inventory.json")
    summary = inventory["summary"]
    candidate_paths = sorted(root.glob("*/candidates-*.jsonl"))
    rejected_paths = sorted(root.glob("*/rejected-*.jsonl"))

    candidate_count = 0
    rejected_count = 0
    repository_candidates = Counter()
    repository_rejected = Counter()
    candidate_languages = Counter()
    candidate_domains = Counter()
    language_combinations = Counter()
    domain_language = defaultdict(Counter)
    candidate_context = Counter()
    candidate_flags = Counter()
    rejected_flags = Counter()
    rejection_reasons = Counter()
    unsupported_languages = Counter()
    body_formats = Counter()
    years = Counter()
    subject_lengths: list[int] = []
    metric_values = {metric: [] for metric in METRICS}
    metric_sums = Counter()
    earliest: datetime | None = None
    latest: datetime | None = None
    malformed_timestamps = 0

    for _, record in iter_records(candidate_paths):
        candidate_count += 1
        repository = record.get("repository", "<unknown>")
        language = language_label(record)
        domain = record.get("primary_domain", "<unknown>")
        repository_candidates[repository] += 1
        candidate_languages[language] += 1
        candidate_domains[domain] += 1
        language_combinations[language_combination(record)] += 1
        domain_language[domain][language] += 1
        candidate_context[record.get("context_bucket", "<unknown>")] += 1
        candidate_flags.update(record.get("flags") or [])
        body_formats[
            "subject_and_body" if record.get("has_body") else "subject_only"
        ] += 1
        subject_lengths.append(len(record.get("subject") or ""))

        committed_at = record.get("committed_at")
        if committed_at:
            try:
                timestamp = datetime.fromisoformat(committed_at.replace("Z", "+00:00"))
                timestamp = timestamp.astimezone(timezone.utc)
                years[timestamp.year] += 1
                earliest = (
                    timestamp if earliest is None or timestamp < earliest else earliest
                )
                latest = timestamp if latest is None or timestamp > latest else latest
            except ValueError:
                malformed_timestamps += 1

        for metric in METRICS:
            value = record.get(metric)
            if isinstance(value, int):
                metric_values[metric].append(value)
                metric_sums[metric] += value

    for _, record in iter_records(rejected_paths):
        rejected_count += 1
        repository_rejected[record.get("repository", "<unknown>")] += 1
        rejection_reasons.update(record.get("rejection_reasons") or ["<unspecified>"])
        rejected_flags.update(record.get("flags") or [])
        unsupported_languages.update(record.get("unsupported_languages") or [])

    for values in metric_values.values():
        values.sort()
    subject_lengths.sort()

    raw_count = summary["raw_samples"]
    repositories = set(repository_candidates) | set(repository_rejected)
    candidate_rate = candidate_count / raw_count
    top_two = sum(value for _, value in repository_candidates.most_common(2))
    top_five = sum(value for _, value in repository_candidates.most_common(5))

    lines = [
        "# Unified Dataset Aggregate Report",
        "",
        f"Generated on {datetime.now(timezone.utc).date().isoformat()} from `{root}`. "
        f"Inventory schema version: **{inventory.get('schema_version', 'unknown')}**; "
        f"pipeline mode: **`{inventory.get('pipeline_mode', 'unknown')}`**.",
        "",
        "## Executive Summary",
        "",
        f"The unified single-pass pipeline processed **{number(raw_count)} commits** across "
        f"**{len(repositories)} repositories**. It accepted **{number(candidate_count)} records "
        f"({pct(candidate_count, raw_count)})** and rejected **{number(rejected_count)} "
        f"({pct(rejected_count, raw_count)})**.",
        "",
        f"The **{candidate_rate:.2%} rate is an eligibility rate under a broadened policy, not a clean-candidate "
        "rate**. Unified candidates include supported code as well as documentation, configuration, "
        "CI, build/dependency, migration, and other text changes. Records that would previously have "
        "been represented as rescued candidates now share the normal candidate tier.",
        "",
        "### Key Findings",
        "",
        f"- The accepted corpus is {number(candidate_count)} records; only {number(rejected_count)} "
        f"records fail the narrowed final rejection criteria.",
        f"- Non-code records account for {number(candidate_languages['<non-code>'])} accepted samples "
        f"({pct(candidate_languages['<non-code>'], candidate_count)}).",
        f"- Supported-code records account for {number(candidate_domains['supported_code'])} accepted "
        f"samples ({pct(candidate_domains['supported_code'], candidate_count)}).",
        f"- The median accepted record changes {number(nearest_rank(metric_values['changed_lines'], 50))} "
        f"lines across {number(nearest_rank(metric_values['files_changed'], 50))} files and uses "
        f"{number(nearest_rank(metric_values['formatted_input_tokens'], 50))} formatted input tokens.",
        f"- {pct(candidate_context['0-8k'], candidate_count)} of accepted records fit in 0-8k tokens; "
        f"all accepted records fit within the 131,072-token model budget.",
        f"- The two largest repositories contribute {pct(top_two, candidate_count)} of accepted records; "
        f"the five largest contribute {pct(top_five, candidate_count)}.",
        "",
        "## What Changed in the Unified Pipeline",
        "",
    ]
    lines += markdown_table(
        ["Change", "Product impact"],
        [
            ["Combined inspection and rescue", "One workflow instead of two scripts"],
            ["Added HTML and CSS", "Expanded support from 10 to 12 target languages"],
            [
                "Classified using changed files",
                "Recovers deletion-only and previously unclassified commits",
            ],
            [
                "Accepted non-code changes",
                "Includes documentation, configuration, CI, build, and migration commits",
            ],
            [
                "Converted many rejections into flags",
                "WIP, reverts, dependency updates, lockfiles, whitespace-only changes, and empty subjects became usable",
            ],
            [
                "Narrowed final rejection criteria",
                "Rejects only unusable, duplicate, oversized, unsupported-code-heavy, generated-only, binary-only, or context-overflow records",
            ],
            [
                "Standardized output-token reserve",
                "Uses 768 tokens everywhere instead of 512/768 between stages",
            ],
            [
                "Removed separate rescued tier",
                "All usable records appear as normal candidates; clean and rescued-style strata are no longer distinguishable",
            ],
            [
                "Expanded reporting",
                "Adds language, domain, repository, rejection-reason, and quality-flag distributions",
            ],
            [
                "Added legacy-output protection",
                "Prevents old rescued shards from being mixed with unified candidates",
            ],
            [
                "Improved large-corpus performance",
                "Streams discovery and avoids rereading most smaller patches",
            ],
        ],
    )
    lines += [
        "",
        "## Eligibility Funnel",
        "",
    ]
    lines += markdown_table(
        ["Outcome", "Records", "% of raw"],
        [
            ["Raw input", number(raw_count), "100.00%"],
            [
                "Unified candidates",
                number(candidate_count),
                pct(candidate_count, raw_count),
            ],
            ["Final rejected", number(rejected_count), pct(rejected_count, raw_count)],
        ],
    )

    lines += ["", "## Repository Metrics", ""]
    repository_rows = []
    for repository in sorted(
        repositories, key=lambda item: repository_candidates[item], reverse=True
    ):
        accepted = repository_candidates[repository]
        rejected = repository_rejected[repository]
        raw = accepted + rejected
        repository_rows.append(
            [
                repository,
                number(raw),
                number(accepted),
                number(rejected),
                pct(accepted, raw),
                pct(accepted, candidate_count),
            ]
        )
    lines += markdown_table(
        [
            "Repository",
            "Raw",
            "Accepted",
            "Rejected",
            "Eligibility rate",
            "Accepted-corpus share",
        ],
        repository_rows,
    )

    lines += ["", "## Language Composition", ""]
    lines += markdown_table(
        ["Primary language", "Accepted records", "% of accepted", "% of raw"],
        [
            [key, number(value), pct(value, candidate_count), pct(value, raw_count)]
            for key, value in candidate_languages.most_common()
        ],
    )
    lines += [
        "",
        "Primary language is the extractor's single label. Multi-language combinations below use all "
        "values in `detected_languages`; `<non-code>` means the list is empty.",
        "",
        "### Detected-Language Combinations",
        "",
    ]
    lines += markdown_table(
        ["Combination", "Accepted records", "% of accepted"],
        [
            [key, number(value), pct(value, candidate_count)]
            for key, value in language_combinations.most_common()
        ],
    )

    lines += ["", "## Domain Composition", ""]
    lines += markdown_table(
        ["Primary domain", "Accepted records", "% of accepted", "% of raw"],
        [
            [key, number(value), pct(value, candidate_count), pct(value, raw_count)]
            for key, value in candidate_domains.most_common()
        ],
    )
    language_columns = [key for key, _ in candidate_languages.most_common()]
    lines += ["", "### Domain by Primary Language", ""]
    lines += markdown_table(
        ["Domain", *language_columns, "Total"],
        [
            [
                domain,
                *[
                    number(domain_language[domain][language])
                    for language in language_columns
                ],
                number(total),
            ]
            for domain, total in candidate_domains.most_common()
        ],
    )

    bucket_order = ["0-8k", "8k-32k", "32k-64k", "64k-128k", "over-128k", "<unknown>"]
    lines += ["", "## Context and Size Metrics", "", "### Accepted Context Buckets", ""]
    lines += markdown_table(
        ["Bucket", "Accepted records", "% of accepted"],
        [
            [
                bucket,
                number(candidate_context[bucket]),
                pct(candidate_context[bucket], candidate_count),
            ]
            for bucket in bucket_order
            if candidate_context[bucket]
        ],
    )
    lines += [
        "",
        "### Accepted-Corpus Distributions",
        "",
        "These are exact nearest-rank percentiles calculated from accepted candidate shards only. "
        "Totals and means are exact.",
        "",
    ]
    distribution_rows = []
    for metric in METRICS:
        values = metric_values[metric]
        distribution_rows.append(
            [
                metric,
                number(values[0]),
                number(mean(values)),
                *[
                    number(nearest_rank(values, percentile))
                    for percentile in PERCENTILES
                ],
                number(values[-1]),
                number(metric_sums[metric]),
            ]
        )
    lines += markdown_table(
        [
            "Metric",
            "Min",
            "Mean",
            "P25",
            "P50",
            "P75",
            "P90",
            "P95",
            "P99",
            "Max",
            "Total",
        ],
        distribution_rows,
    )

    lines += ["", "## Message Metrics", ""]
    lines += markdown_table(
        ["Format", "Accepted records", "% of accepted"],
        [
            [key, number(value), pct(value, candidate_count)]
            for key, value in body_formats.most_common()
        ],
    )
    lines += [
        "",
        f"Subject length: mean **{mean(subject_lengths):.2f} characters**, "
        f"P25 **{nearest_rank(subject_lengths, 25)}**, median **{nearest_rank(subject_lengths, 50)}**, "
        f"P75 **{nearest_rank(subject_lengths, 75)}**, P95 **{nearest_rank(subject_lengths, 95)}**, "
        f"maximum **{subject_lengths[-1]}**.",
        "",
        "## Accepted Quality Flags",
        "",
        "Flags are multi-label quality or provenance signals, not rejection reasons. This distinction is "
        "central to the unified policy and explains part of the higher eligibility rate.",
        "",
    ]
    lines += markdown_table(
        ["Flag", "Occurrences", "% of accepted"],
        [
            [key, number(value), pct(value, candidate_count)]
            for key, value in candidate_flags.most_common()
        ],
    )

    lines += [
        "",
        "## Final Rejection Analysis",
        "",
        "Rejection reasons can overlap, so occurrences may sum above the number of rejected records.",
        "",
    ]
    lines += markdown_table(
        ["Reason", "Occurrences", "% of rejections", "% of raw"],
        [
            [key, number(value), pct(value, rejected_count), pct(value, raw_count)]
            for key, value in rejection_reasons.most_common()
        ],
    )
    lines += ["", "### Unsupported Languages in Rejections", ""]
    lines += markdown_table(
        ["Language", "Occurrences", "% of rejections"],
        [
            [key, number(value), pct(value, rejected_count)]
            for key, value in unsupported_languages.most_common()
        ],
    )
    lines += ["", "### Flags Present on Rejected Records", ""]
    lines += markdown_table(
        ["Flag", "Occurrences", "% of rejections"],
        [
            [key, number(value), pct(value, rejected_count)]
            for key, value in rejected_flags.most_common()
        ],
    )

    lines += [
        "",
        "## Temporal Coverage",
        "",
        f"Accepted records span **{earliest.date().isoformat() if earliest else 'unknown'}** through "
        f"**{latest.date().isoformat() if latest else 'unknown'}** in UTC. "
        f"There were **{malformed_timestamps}** malformed non-empty timestamps.",
        "",
    ]
    lines += markdown_table(
        ["Year", "Accepted records", "% of accepted"],
        [
            [year, number(value), pct(value, candidate_count)]
            for year, value in sorted(years.items(), reverse=True)
        ],
    )

    expected_candidate_files = len(inventory["outputs"]["candidate_shards"])
    expected_rejected_files = len(inventory["outputs"]["rejected_shards"])
    lines += ["", "## Integrity and Inventory", ""]
    lines += markdown_table(
        ["Check", "Observed", "Expected", "Result"],
        [
            [
                "Candidate shard records",
                number(candidate_count),
                number(summary["candidate_samples"]),
                "PASS" if candidate_count == summary["candidate_samples"] else "FAIL",
            ],
            [
                "Rejected shard records",
                number(rejected_count),
                number(summary["rejected_samples"]),
                "PASS" if rejected_count == summary["rejected_samples"] else "FAIL",
            ],
            [
                "Accepted + rejected",
                number(candidate_count + rejected_count),
                number(raw_count),
                "PASS" if candidate_count + rejected_count == raw_count else "FAIL",
            ],
            [
                "Candidate shard files",
                number(len(candidate_paths)),
                number(expected_candidate_files),
                "PASS" if len(candidate_paths) == expected_candidate_files else "FAIL",
            ],
            [
                "Rejected shard files",
                number(len(rejected_paths)),
                number(expected_rejected_files),
                "PASS" if len(rejected_paths) == expected_rejected_files else "FAIL",
            ],
        ],
    )
    lines += [
        "",
        "## Interpretation and Limitations",
        "",
        "- The unified candidate label means eligible, not necessarily clean. Former clean and rescued-style records cannot be separated from the current outputs without reconstructing the old policy or adding a quality-tier field.",
        "- Comparisons with the earlier candidate rate are not apples-to-apples because non-code domains and several formerly rejected message/change patterns are now accepted and flagged.",
        "- Language and domain labels are deterministic changed-path heuristics, not semantic analysis.",
        "- A standalone `.h` change without C/C++ evidence defaults to C and is flagged `ambiguous_c_header_defaulted_to_c`.",
        "- Bot authors cannot be identified because author identity is absent from `commit.json`.",
        "- Generated/vendored, low-signal, unsupported-code, and domain detection is heuristic.",
        "- Large file and changed-line thresholds produce warnings rather than rejection by themselves.",
        "- Semantic coherence and factual commit-message quality require the later teacher/evaluation stage.",
        "- Rejected rows can omit metrics when processing stopped at an early safety check; accepted-corpus distributions avoid mixing these partial records.",
        "",
        "## Configuration Reference",
        "",
    ]
    thresholds = inventory["thresholds"]
    lines += markdown_table(
        ["Setting", "Value"],
        [
            ["Pipeline mode", inventory["pipeline_mode"]],
            ["Schema version", inventory["schema_version"]],
            ["Rescue pass required", str(inventory["rescue_pass_required"]).lower()],
            ["Supported languages", ", ".join(inventory["supported_languages"])],
            ["Tokenizer", inventory["tokenizer"]],
            ["Maximum context", number(thresholds["max_context_tokens"]) + " tokens"],
            [
                "Reserved output",
                number(thresholds["reserved_output_tokens"]) + " tokens",
            ],
            ["Maximum patch size", number(thresholds["max_patch_bytes"]) + " bytes"],
            [
                "Large file warning",
                "> " + number(thresholds["large_file_warning"]) + " files",
            ],
            [
                "Large changed-line warning",
                "> " + number(thresholds["large_changed_lines_warning"]) + " lines",
            ],
            ["Maximum noise-file ratio", thresholds["max_noise_file_ratio"]],
            ["Records per shard", number(thresholds["records_per_shard"])],
        ],
    )
    lines += [
        "",
        "Prompt system message (from the inventory): "
        f"`{inventory['prompt']['system']}`",
        "",
    ]

    args.output.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
