# Project Overview — commit-message-generator

**Status:** Active — dataset preprocessing / label synthesis phase
**Last updated:** 2026-08-20

## 1. What this project is

**commit-message-generator** is an ML system that generates conventional-style
commit messages from code diffs. It trains an **encoder-decoder model** that,
given a git diff as input, predicts a high-quality commit message as output.

The end goal is a model small enough (~2B parameters, per the conventions doc)
to run locally, that can describe an arbitrary diff accurately while respecting
the commit-message convention the user or repository chooses.

The project has two separable concerns (the central design decision, carried over
from the conventions doc):

> **Separate understanding the change from formatting the message.**

A diff is *evidence* about what changed. It does not contain the repository's
formatting policy, ticket number, or preferred style. The model learns the
semantics; formatting is applied deterministically.

## 2. Current phase

We are in the **dataset preprocessing / synthesis** phase.

- A **400K-commit pool** (`training-pool-v1`) has already been built and
  balanced. See `DATASET_SPEC.md`.
- The work now is to produce **high-quality training labels** for those commits.
  Human-written commit messages are noisy, low-quality, and format-inconsistent,
  so we are building a **Teacher LLM synthesis pipeline** to generate
  accurate, training-worthy commit messages.

The Teacher LLM design is the subject of `TEACHER_LLM_DESIGN.md` (the most
important doc). All design decisions are tracked in `DECISIONS_LOG.md`.

## 3. Tech stack

| Concern | Choice |
|---|---|
| Model target | Encoder-decoder, ~2B parameters (per conventions doc) |
| Teacher LLM (label synthesis) | **Qwen 3.8 27B Q6**, 150K+ token context |
| Working token threshold | 90K tokens (safety margin under the 150K window) |
| Corpus language | Python 3.12 |
| Training framework (present in venv) | Hugging Face `transformers`, `torch` |
| Token estimation for gating | `utf8_bytes / 3.6` (no real tokenizer — see below) |
| Corpus scale | 400,000 selected records; 1,320,971 unique inventory records |

> Note: a Python virtualenv with `transformers`/`torch` is checked in under
> `dataset-preparation/scripts/.venv/`. That is the tooling environment for the
> dataset scripts, not a project dependency manifest.

## 4. Pipeline stages

The full system is five stages. Stages 01–03 and 04 are implemented; the
**current work is the new real Stage 05**.

| Stage | Name | Status | Notes |
|---|---|---|---|
| 01 | Collect repositories | Done (existing) | Clone full-history, default-branch repos |
| 02 | Parse/extract commits | Done (existing) | Extract per-commit `diff.patch` + `commit.json` |
| 03 | Build balanced training pool | Done (existing) | Quality-filter + balance to 400K (`training-pool-v1`) |
| 04 | Model training (encoder-decoder) | Planned | Batching allocator; trains on synthesized labels |
| 05a | **Teacher LLM label synthesis** | **IN PROGRESS (designing now)** | Synthesize accurate commit messages (Qwen 3.8 27B Q6) |
| 05b | 9B-model eval experiment | **THROWAWAY — discard in a couple days** | Two-stage "summary → message" eval, NOT production |

### The existing throwaway 9B experiment (05b)

`scripts/generate_9b_commit_messages.py` is a small (261-line) OpenAI-compatible
API client that runs a **two-stage** experiment (summary → message) against a
Qwen 9B model over a 10-sample draw. **This is NOT production.** It will be
discarded in a couple of days. One detail worth carrying forward into the real
Teacher pipeline: it uses a *"do not add an issue/ticket ID"* instruction, which
is **correct for the primary objective** and should be preserved.

## 5. Directory structure

```
commit-message-generator/
├── .gitignore                     # ignores dataset-preparation/outputs
├── docs/                          # <-- THIS documentation set
│   ├── PROJECT_OVERVIEW.md        # this file
│   ├── TEACHER_LLM_DESIGN.md      # the new Stage 05 design (most important)
│   ├── DECISIONS_LOG.md           # every design decision + rationale
│   ├── DATASET_SPEC.md            # full training-pool-v1 dataset spec
│   ├── OPEN_ITEMS.md              # pending/undecided items
│   ├── CONTEXT.md                 # short resume file (<20 lines)
│   ├── commit_message_conventions_support.md   # PRE-EXISTING — conventions spec
│   └── ai_training_repo_license_shortlist.md   # PRE-EXISTING — license audit
└── dataset-preparation/
    ├── scripts/
    │   ├── 01_clone_training_repositories.py
    │   ├── 02_extract_commits.py
    │   ├── 03_inspect_raw_commits.py
    │   ├── 04_build_balanced_training_pool.py
    │   ├── 05_generate_unified_aggregate_report.py
    │   ├── generate_9b_commit_messages.py      # throwaway 05b experiment
    │   └── .venv/                             # python env (transformers/torch)
    ├── reports/                     # per-repo candidate/rejected shards (old)
    ├── reports-unified/             # schema-6 unified candidate shards (source for pool)
    ├── repositories/                # cloned source repositories
    └── outputs/
        ├── qwen3.5-9b-commit-message-eval-10.jsonl   # throwaway 05b output
        ├── raw/                     # per-commit raw/ (commit.json + diff.patch)
        └── training-pool-v1/        # THE 400K POOL (see DATASET_SPEC.md)
```

## 6. How to navigate the codebase

- **To understand the conventions the model must support**, read
  `docs/commit_message_conventions_support.md`. It defines the 3+ style
  families (plain, conventional, component/ticket, Gitmoji, hybrid), the
  "separate understanding from formatting" principle, and the rejection rules.
  The Teacher synthesis design builds directly on this.

- **To understand what data is available and how to read it**, read
  `docs/DATASET_SPEC.md`. It documents every file in `training-pool-v1`, the
  schemas, the join key, and the streaming read pattern (never load all 400K
  into memory).

- **To understand the Teacher synthesis design**, read
  `docs/TEACHER_LLM_DESIGN.md`. This is the active design.

- **To understand why each choice was made**, read `docs/DECISIONS_LOG.md`.

- **To see what is still open**, read `docs/OPEN_ITEMS.md`.

- **For a one-line orientation on a fresh session**, read `docs/CONTEXT.md`.

## 7. Key invariants

1. **The dataset is read-only for the Teacher script.** It joins
   `reports/**/candidate-*.jsonl` (the richest record) to
   `raw/<slug>/<commit_id>/` (ground-truth `commit.json` + `diff.patch`,
   SHA-256-verified). It never mutates the pool.
2. **We control the output format.** The Teacher does not mirror the input
   commit's format. We assign exactly one format per commit deterministically
   (3 styles × 2 sizes). No 3× duplication.
3. **The human-written commit message is untrusted context.** The Teacher must
   treat it as a hint to correct, never the source of truth.
4. **Never invent identifiers.** No ticket/issue IDs, no people, no Change-Ids.
5. **Streaming, not batch-load.** The 400K pool is ~1.8B diff-tokens; always
   stream.

## 8. Engineering constraints

1. **Playwright is DISABLED (D27).** All scripts must be written to disk and
   executed in shell (bash) — **never** in a browser. This is a standing
   constraint for all work on this project.

## 9. Reference documents (pre-existing, not duplicated here)

- `docs/commit_message_conventions_support.md` — the conventions specification
  (19 sections). Referenced throughout the Teacher design for the style families,
  rejection rules (§8), detection regexes (§13.3), and dataset construction rules
  (§14).
- `docs/ai_training_repo_license_shortlist.md` — the dated licensing audit of the
  20 source repositories (permissive licenses, no explicit anti-AI opt-out found
  as of 2026-08-17).
