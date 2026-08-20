# Dataset Specification — `training-pool-v1`

**Location:** `dataset-preparation/outputs/training-pool-v1/`
**Scale:** 400,000 selected records; 89 repositories; 1,836,991,623 total diff-tokens
**Last updated:** 2026-08-20

This is the **400K-commit pool** built by pipeline stages 01–03. It is the
source of inputs for the Teacher LLM synthesis (see `TEACHER_LLM_DESIGN.md`).
The Teacher reads from this pool (read-only) and never mutates it.

> **Rule: stream, never load all into memory.** The pool is ~1.84B diff-tokens.
> Always iterate line-by-line over the JSONL shards. See §9.

---

## 1. File inventory

```
training-pool-v1/
├── selection-index.jsonl      # 400,000 lines — one per selected commit
├── allocation-plan.jsonl      # 16,273 lines — per-cell allocation
├── exclusion-index.jsonl      # 920,971 lines — not-selected records + reasons
├── selection-summary.json     # authoritative aggregate counts
├── reports/                   # 89 repo dirs → candidate-NNNNN.jsonl (RICHEST)
│   └── <RepoSlug>/
│       └── candidate-00001.jsonl   # 1,000 records per shard
└── raw/                       # 89 repo dirs (short-slug) → per-commit dirs
    └── <short-slug>/
        └── <commit_id>/
            ├── commit.json       # ground-truth message metadata
            └── diff.patch        # the diff (SHA-256 verified)
```

| File | Lines | Role |
|---|---:|---|
| `selection-index.jsonl` | 400,000 | One record per selected commit. Join + selection metadata. |
| `reports/<RepoSlug>/candidate-NNNNN.jsonl` | 400,000 total | **RICHEST record. PRIMARY INPUT for the Teacher.** |
| `raw/<short-slug>/<commit_id>/commit.json` | per commit | Ground truth: `repository`, `commit_id`, `language`, `committed_at`, `subject`, `body`. |
| `raw/<short-slug>/<commit_id>/diff.patch` | per commit | The diff, SHA-256-verified against the candidate's `diff_sha256`. |
| `allocation-plan.jsonl` | 16,273 | Per-cell (language×repo×tier×bucket×year×domain×format) allocation. |
| `exclusion-index.jsonl` | 920,971 | Records NOT selected, with reasons. |
| `selection-summary.json` | — | Authoritative aggregate counts (source of every number in §5–§8). |

---

## 2. `selection-index.jsonl` (400K lines)

One line per selected commit. Has the **join key** and selection metadata.
**No subject.**

**Verbatim sample (first 2 lines):**

```json
{"repository":"AvaloniaUI/Avalonia","sample_path":"avalonia/05878ba74683550e815607cf65effc80683eadaa","language":"C","quality_tier":"contains_unsupported","context_bucket":"0-8k","year_bucket":"2015-2019","primary_domain":"supported_code","message_format":"subject_only","total_budget_tokens":2868,"source_shard":"avalonia/candidates-00001.jsonl","source_line":406,"selection_rank":"3cea696c2337408627a677aed0e87bd7"}
{"repository":"AvaloniaUI/Avalonia","sample_path":"avalonia/986d2e4d84168bf161d493618845273f65990ba2","language":"C","quality_tier":"contains_unsupported","context_bucket":"0-8k","year_bucket":"2015-2019","primary_domain":"supported_code","message_format":"subject_only","total_budget_tokens":3831,"source_shard":"avalonia/candidates-00002.jsonl","source_line":545,"selection_rank":"5d2fd5bd5306dc7f10baca4c14356e3b"}
```

**Schema:**

| Field | Type | Notes |
|---|---|---|
| `repository` | string | `owner/name`. |
| `sample_path` | string | **JOIN KEY.** `<short-slug>/<commit_id>`. |
| `language` | string | Primary language (or `non-code`). |
| `quality_tier` | string | `standard`, `dependency`, `large_change`, … |
| `context_bucket` | string | `0-8k`, `8k-32k`, `32k-64k`. |
| `year_bucket` | string | `pre-2015`, `2015-2019`, `2020-2022`, `2023+`. |
| `primary_domain` | string | `supported_code`, `documentation`, … |
| `message_format` | string | `subject_only` \| `subject_and_body` (the *input* commit's own type). |
| `total_budget_tokens` | int | Budgeted token total for the record. |
| `source_shard` | string | `<short-slug>/candidates-NNNNN.jsonl`. |
| `source_line` | int | Line number in the source shard. |
| `selection_rank` | string | Deterministic rank (hex). |

---

## 3. `reports/<RepoSlug>/candidate-NNNNN.jsonl` (400K total) — PRIMARY INPUT

The **richest record**. The Teacher's primary input. 89 repo dirs, 1,000-record
shards.

**Verbatim sample (first 2 lines of `reports/AvaloniaUI-Avalonia/candidate-00001.jsonl`):**

```json
{"sample_path":"avalonia/0dd628ffb70336bfa5246ee552c4114407058f11","repository":"AvaloniaUI/Avalonia","commit_id":"0dd628ffb70336bfa5246ee552c4114407058f11","language":"C#","committed_at":"2025-01-02T09:42:21Z","subject":"Added Binding.Delay feature (#16805)","has_body":false,"diff_bytes":16113,"estimated_diff_tokens":4029,"diff_sha256":"11da85e776d94b5a1d746b0a471811e869bae691b0487e7e36f5c615e274d429","files_changed":6,"additions":235,"deletions":5,"changed_lines":240,"binary_patch":false,"whitespace_only":false,"lockfile_count":0,"generated_or_vendored_file_count":0,"ambiguous_artifact_file_count":0,"repository_source_override_file_count":0,"flags":[],"example_changed_paths":["src/Avalonia.Base/Data/Core/BindingExpression.cs","src/Markup/Avalonia.Markup.Xaml/MarkupExtensions/CompiledBindingExtension.cs","src/Markup/Avalonia.Markup.Xaml/MarkupExtensions/ReflectionBindingExtension.cs","src/Markup/Avalonia.Markup/Data/Binding.cs","src/Markup/Avalonia.Markup/Data/BindingBase.cs","tests/Avalonia.Markup.UnitTests/Data/BindingTests_Delay.cs"],"primary_domain":"supported_code","detected_languages":["C#"],"diff_tokens":4474,"formatted_input_tokens":4516,"reserved_output_tokens":768,"total_budget_tokens":5284,"context_bucket":"0-8k"}
{"sample_path":"avalonia/0119cf1af16b18e426b727e5e5d665c20e4e4ce5","repository":"AvaloniaUI/Avalonia","commit_id":"0119cf1af16b18e426b727e5e5d665c20e4e4ce5","language":"C#","committed_at":"2022-07-19T23:00:24+02:00","subject":"Fix a couple of inheritance bugs.","has_body":true,"diff_bytes":8130,"estimated_diff_tokens":2033,"diff_sha256":"d29702b484887c58e99f530d86c434f7d8d8ff2cd3cb692df888f339440c5c16","files_changed":4,"additions":100,"deletions":24,"changed_lines":124,"binary_patch":false,"whitespace_only":false,"lockfile_count":0,"generated_or_vendored_file_count":0,"ambiguous_artifact_file_count":0,"repository_source_override_file_count":0,"flags":[],"example_changed_paths":["src/Avalonia.Base/PropertyStore/EffectiveValue`1.cs","src/Avalonia.Base/PropertyStore/ValueStore.cs","tests/Avalonia.Base.UnitTests/AvaloniaObjectTests_Inheritance.cs","tests/Avalonia.Base.UnitTests/PropertyStore/ValueStoreTests_Inheritance.cs"],"primary_domain":"supported_code","detected_languages":["C#"],"diff_tokens":2222,"formatted_input_tokens":2264,"reserved_output_tokens":768,"total_budget_tokens":3032,"context_bucket":"0-8k"}
```

**Schema:**

| Field | Type | Notes / use |
|---|---|---|
| `sample_path` | string | **JOIN KEY.** `<short-slug>/<commit_id>`. |
| `repository` | string | `owner/name`. |
| `commit_id` | string | Full SHA. |
| `language` | string | Primary language. |
| `committed_at` | string | ISO timestamp. |
| `subject` | string | **The human-written subject.** Untrusted context for the Teacher. |
| `has_body` | bool | Whether the human commit had a body. Input-type signal (tiebreaker for D16). |
| `diff_bytes` | int | Raw byte length of the diff. Basis for D5 token estimate. |
| `estimated_diff_tokens` | int | Inspector's own estimate (for reference). |
| `diff_sha256` | string | Verify `raw/.../diff.patch` integrity. |
| `files_changed` | int | D16 size-rule input. |
| `additions` | int | Lines added. |
| `deletions` | int | Lines removed. |
| `changed_lines` | int | **D16 size-rule input** (`additions + deletions`-ish). |
| `binary_patch` | bool | D7 guard: +2048 tokens if true. |
| `whitespace_only` | bool | Quality flag. |
| `lockfile_count` | int | D7 guard signal. **Multi-ecosystem** — 13 filenames: JS/TS npm/yarn/pnpm/bun, Go `go.sum`, Rust `cargo.lock`, Python poetry/pipfile, Ruby `gemfile`, PHP `composer` (see D28). The type-rule override (D16) uses the `lockfile_only` flag = `lockfile_count == files_changed`, **not** `lockfile_count > 0`. |
| `generated_or_vendored_file_count` | int | D7 guard signal (generated/minified paths). |
| `ambiguous_artifact_file_count` | int | Quality flag. |
| `repository_source_override_file_count` | int | Quality flag. |
| `flags` | list[str] | Quality flags. |
| `example_changed_paths` | list[str] | Sample of changed file paths (D7 guard regex matching). |
| `primary_domain` | string | `supported_code`, `documentation`, … |
| `detected_languages` | list[str] | All detected languages. |
| `diff_tokens` | int | **Primary token count** (D5/D6 gate uses this / `diff_bytes`). |
| `formatted_input_tokens` | int | Tokens after formatting. |
| `reserved_output_tokens` | int | Reserved output budget (768). |
| `total_budget_tokens` | int | Full budget. |
| `context_bucket` | string | `0-8k`, `8k-32k`, `32k-64k`. |

---

## 4. `raw/<short-slug>/<commit_id>/`

### 4.1 `commit.json`

**Verbatim sample (`raw/adminlte/0001af48.../commit.json`):**

```json
{
  "repository": "ColorlibHQ/AdminLTE",
  "commit_id": "0001af48c714c6b4bcc78f1cb6e3b588ef5d5a91",
  "language": null,
  "committed_at": "2021-12-15T00:05:48+05:30",
  "subject": "Fix gulp readme typo (#4133)",
  "body": null
}
```

**Schema:** `repository`, `commit_id`, `language` (nullable), `committed_at`,
`subject`, `body` (nullable). The Teacher reads `subject` + `body` as the
untrusted human context.

### 4.2 `diff.patch`

The raw unified git diff. **Verbatim sample (first lines of
`raw/adminlte/0001af48.../diff.patch`):**

```diff
diff --git a/README.md b/README.md
index 99df5ac98dc65eccf3d4297c82abc349d2e..774af53b4db604802d45cb9d79c6b93f4173f7c8 100644
--- a/README.md
+++ b/README.md
@@ -28,7 +28,7 @@ To compile the dist files you need Node.js/npm, clone/download the repo then:
 1. `npm install` (install npm deps)
 2. `npm install gulp-cli -g` (install gulp-cli globally)
 3. _Optional:_ `gulp` (developer mode, autocompile with browsersync support for live demo)
-4. `gulp build` (compile css/js files)
+4. `gulp compile` (compile css/js files)
```

**Integrity:** the Teacher MUST verify
`sha256(diff.patch bytes) == candidate.diff_sha256` before use (the throwaway
9B script does exactly this — carry it forward).

---

## 5. Format distribution (EXACT — from `selection-summary.json`)

This is the **input** commit's own `message_format`. Used only as the D16
tiebreaker (gray-zone records, 18–27 `changed_lines`), NOT as the label's size.
The D16 type rule (LOCKED) is a composite deterministic rule: lockfile-only
(`lockfile_count == files_changed`, the `lockfile_only` flag) or binary patches
force subject-only; `changed_lines > 27` → body; `< 18` → subject-only; the
18–27 gray zone falls back to this input `has_body` value. See D16 / D28 in
`DECISIONS_LOG.md`.

| `message_format` | Count | Share |
|---|---:|---:|
| `subject_only` | 195,103 | 48.8% |
| `subject_and_body` | 204,897 | 51.2% |
| **Total** | **400,000** | 100% |

---

## 6. Diff size distribution (EXACT — from `selection-summary.json`)

| `context_bucket` | Count | Share |
|---|---:|---:|
| `0-8k` | 352,000 | 88.0% |
| `8k-32k` | 40,000 | 10.0% |
| `32k-64k` | 8,000 | 2.0% |
| `64k-128k` | 0 | hard-excluded |

| Statistic | Value |
|---|---:|
| Effective per-record cap | **65,530 tokens** (`max_context_tokens: 65536`) |
| Mean | **4,592 tokens** |
| Total | **1,836,991,623 tokens** |

> **Key consequence:** no individual commit exceeds the 65,530-token cap, so
> **no single commit exceeds the 90K Teacher gate.** The batch path is only
> relevant for multi-commit batching (see `TEACHER_LLM_DESIGN.md` §5.4).

---

## 7. Supported languages (LOCKED — D26)

The 12 supported languages, with per-language counts in the 400K pool:

| Language | Pool count |
|---|---:|
| C | 30,499 |
| C# | 30,499 |
| C++ | 30,499 |
| Go | 30,499 |
| HTML | 30,499 |
| Java | 30,499 |
| JavaScript | 30,499 |
| Kotlin | 30,499 |
| Python | 30,499 |
| Rust | 30,499 |
| TypeScript | 30,499 |
| CSS | 16,510 |
| **non-code** (NOT a supported language) | 48,000 |

Notes:

- The canonical list is defined in
  `04_build_balanced_training_pool.py` (`DEFAULT_LANGUAGES`).
- The `language` field is **clean**: 1:1 mapping, no case issues, no nulls
  (in the candidate records).
- **non-code** is present in the pool but is **not** a supported language; it
  is excluded from the 236,510-label target (D25).

---

## 8. Style distribution (ESTIMATED — from a ~130-record sample)

The exact 400K count is **PENDING** (a streaming regex pass using the
conventions-doc `commit_message_conventions_support.md` §13.3 regexes).
See `OPEN_ITEMS.md` §2.

| Style | Estimated share |
|---|---:|
| plain | ~47–53% |
| conventional | ~25–35% |
| ticket-prefix | ~6–10% |
| "other"/ambiguous | ~10–18% |

> The "other/ambiguous" bucket is why we do not mirror format (see
> `TEACHER_LLM_DESIGN.md` §8, Decision D13).

---

## 9. Join key, sharding, and read pattern

### 9.1 Join key

`sample_path` = `<short-slug>/<commit_id>` (e.g., `avalonia/05878ba7...`).

- Present in `selection-index.jsonl` and every `candidate-*.jsonl` record.
- Maps directly to the raw directory: `raw/<short-slug>/<commit_id>/`.

Note the **slug difference**:
- `reports/` dirs use `RepoSlug` (e.g., `AvaloniaUI-Avalonia`, `tokio-rs-tokio`).
- `raw/` dirs use `short-slug` (e.g., `avalonia`, `tokio`).
- `sample_path` uses the `short-slug`. Always join on `sample_path`, not on the
  directory name.

### 9.2 Sharding

`reports/<RepoSlug>/` is sharded by repo slug, then into **1,000-record**
`candidate-NNNNN.jsonl` shards. 89 repo dirs, 400,000 records total.

### 9.3 Balance axes (from `selection-summary.json`)

- **Primary balance axis:** `language` (within `primary_domain`).
- **Secondary axes:** repository (fair within language, global cap),
  quality tier, year bucket, context bucket, primary domain, and message_format
  (within primary domain) — all balanced globally within
  `language × repository`.
- **Hard caps:** `max_repository_share: 0.05` (largest repo = web-platform-tests/wpt
  at 20,000 records), `max_language_share: 0.12`, `min_repository_records: 100`,
  `max_context_tokens: 65536`.
- **Allocation engine:** `sqlite-row-number-per-cell` (12,980 allocation cells).

### 9.4 Read pattern for the Teacher script

```
for each file in reports/**/candidate-*.jsonl:      # stream, never glob-load
    for each line in file:
        rec = json.loads(line)                        # the rich candidate record
        sp  = rec["sample_path"]                      # <short-slug>/<commit_id>
        commit = load_json(raw / sp / "commit.json")  # subject + body (untrusted)
        diff   = read_bytes(raw / sp / "diff.patch")  # the diff
        assert sha256(diff) == rec["diff_sha256"]     # integrity check
        # gate (D5–D7), assign format (D15/D16), call Teacher (Prompt B / A)
        # write synthesized label to the SEPARATE output file
```

- **Never** load all 400K records into memory.
- **Never** mutate the pool. Write labels to a separate output.
- **Resume-friendly:** key output by `sample_path`; skip already-done records.

---

## 10. Other files

### 10.1 `allocation-plan.jsonl` (16,273 lines)

Per-cell allocation. Verbatim sample (first line):

```json
{"language":"C","repository":"AvaloniaUI/Avalonia","quality_tier":"contains_unsupported","context_bucket":"0-8k","year_bucket":"2015-2019","primary_domain":"supported_code","message_format":"subject_only","available":7,"selected":7,"dropped":0}
```

### 10.2 `exclusion-index.jsonl` (920,971 lines)

Not-selected records with reasons. Verbatim sample (first line):

```json
{"repository":"AvaloniaUI/Avalonia","sample_path":"avalonia/00167d61e25d221eee0efcbcb322410eec138e04","selection_exclusion_reasons":["not_selected_by_quota"],"source_shard":"avalonia/candidates-00001.jsonl","source_line":5}
```

### 10.3 `selection-summary.json`

Authoritative aggregate counts. The source of every number in §5, §6, §7, and §9.3.
Key fields: `selected_total: 400000`, `unique_inventory_records: 1320971`,
`repository_count: 89`, `max_context_tokens: 65536`, `selected_token_budget`
(`max: 65530`, `mean: 4592.48`, `total: 1836991623`), plus per-language,
per-repo, per-quality-tier, per-year, per-context-bucket, and per-primary-domain
breakdowns.
