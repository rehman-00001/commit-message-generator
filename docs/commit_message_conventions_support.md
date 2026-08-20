# Commit-message conventions support for a diff-to-message model

Status: Design proposal  
Target model: Approximately 2B parameters  
Primary task: Generate a useful Git commit message from a Git diff  
Audience: Dataset builders, model trainers, CLI/plugin developers, and open-source contributors

## 1. Purpose

This document defines the commit-message conventions that an open-source diff-to-message model should support. The goal is not to impose one convention on every project. The goal is to let the same model describe a change accurately while respecting the convention selected by a user or detected from an existing repository.

The system should work across personal projects, enterprise repositories, GitHub and GitLab projects, Jira-connected workflows, Conventional Commits, subsystem-oriented projects, Gerrit repositories, and projects that use custom templates.

The central design decision is:

> Separate understanding the change from formatting the message.

A diff contains evidence about what changed. It normally does not contain the repository's formatting policy, ticket number, issue number, reviewer identity, sign-off identity, Gerrit Change-Id, or preferred subject-length limit. These values must come from repository history, configuration, branch metadata, or explicit user input.

## 2. Goals

The system should:

- Generate a concise and semantically accurate summary of a diff.
- Support the major commit-message convention families without retraining.
- Preserve repository-specific type names, scopes, capitalization, and length rules.
- Support both subject-only and subject-plus-body output.
- Accept external work-item identifiers without inventing them.
- Detect a repository's dominant style from recent accepted commits.
- Allow explicit user configuration to override automatic detection.
- Support custom templates for conventions not represented in the training corpus.
- Avoid learning merge messages, work-in-progress messages, and automation noise as desirable outputs.
- Keep convention variants of the same underlying change in the same dataset split.

## 3. Non-goals

The model should not:

- Invent Jira, GitHub, GitLab, Azure Boards, Bugzilla, CVE, or internal ticket identifiers.
- Invent author, reviewer, co-author, or sign-off identities.
- Generate Gerrit Change-Ids; Gerrit's hook should generate them.
- Generate merge-commit boilerplate unless a separate merge-message mode is intentionally implemented.
- Treat patch-email metadata such as `[PATCH v3 2/7]` as part of an ordinary stored commit subject.
- Reconstruct context that is absent from both the diff and supplied metadata.
- Copy a repository's raw convention distribution without balancing; large repositories would dominate the model.

## 4. Anatomy of a commit message

A complete commit message may contain four logical parts:

```text
<subject>

<optional explanatory body>

<optional trailers>
```

The subject can itself contain several fields:

```text
<work-item prefix><type><scope><separator><summary><work-item suffix>
```

For example:

```text
[PAY-1428] fix(auth): refresh expired access tokens (#4821)

Unauthorized requests were retried with the same expired token. Refresh
the token before retrying the request.

Fixes: PAY-1428
```

Not every repository uses every field. The implementation should represent these fields separately rather than treating the entire subject as one opaque string.

## 5. Shared writing conventions

These rules appear across multiple convention families and should be learned independently from surface formatting.

### 5.1 Imperative mood

The subject usually describes what applying the commit does:

```text
Add retry support for failed uploads
Fix stale cache entries after logout
Remove the deprecated authentication endpoint
```

Avoid treating these as the preferred form:

```text
Added retry support
Fixing stale cache entries
I removed the deprecated endpoint
```

Git's own contribution guidance recommends imperative mood, a short first line, and no final period.

### 5.2 Concise subject

Repositories commonly prefer subjects in the approximate range of 50–72 characters, although limits vary. The profile must therefore contain a configurable soft or hard limit instead of enforcing one universal number.

The subject should generally:

- State the main behavioral or structural change.
- Avoid implementation trivia unless it distinguishes the change.
- Avoid a trailing period.
- Avoid repeating information already expressed by a type or scope.
- Avoid generic phrases such as `Update code`, `Fix issue`, or `Minor changes`.

### 5.3 Explanatory body

When a body is requested, it should explain why the change was necessary, the important behavior before and after the change, and non-obvious constraints. It should not merely narrate every changed line.

Good:

```text
Requests could retain an expired access token after the first retry. Refresh
the token before retrying so subsequent requests use valid credentials.
```

Weak:

```text
Changed TokenService.java and added an if statement.
```

The body-width preference should be configurable. Traditional Git projects often wrap around 72–75 columns, while many web-hosted projects do not enforce manual wrapping.

## 6. Convention families to support

### 6.1 Plain imperative

Pattern:

```text
<imperative summary>
```

Examples:

```text
Add retry support for failed uploads
Prevent stale cache entries after logout
Use monotonic time for request deadlines
```

Required controls:

- Subject casing: sentence case or lower case.
- Subject-length limit.
- Final-period policy.
- Body mode: none, short, or detailed.

This should be a core training style because it remains common and provides a convention-neutral fallback.

### 6.2 Conventional Commits

Canonical pattern:

```text
<type>[optional scope][optional !]: <description>

[optional body]

[optional trailers]
```

Examples:

```text
feat(auth): add access-token refresh
fix(cache): prevent stale entries after logout
refactor(parser): separate tokenization from validation
perf(storage): batch metadata lookups
docs(api): document pagination limits
test(router): cover wildcard precedence
```

Breaking-change forms:

```text
feat(api)!: remove the legacy authentication endpoint
```

```text
feat(api): replace the authentication endpoint

BREAKING CHANGE: clients must now provide an OAuth token.
```

Common types include:

| Type | Typical meaning |
| --- | --- |
| `feat` | New user-visible capability |
| `fix` | Bug fix |
| `refactor` | Structural change without intended behavior change |
| `perf` | Performance improvement |
| `test` | Test-only change |
| `docs` | Documentation-only change |
| `build` | Build system or dependency change |
| `ci` | Continuous-integration change |
| `chore` | Maintenance that does not fit another type |
| `style` | Formatting or presentation without behavioral change |
| `revert` | Reversal of an earlier change |

The official specification requires `feat` and `fix` semantics but permits additional types. Projects commonly add custom types such as:

```text
security
deps
infra
release
i18n
a11y
ux
cleanup
api
database
config
```

The system must not assume one fixed type vocabulary. The repository profile should provide allowed types and observed frequencies.

Required controls:

- Allowed type vocabulary.
- Scope policy: required, optional, forbidden, or auto.
- Allowed scope vocabulary when available.
- Breaking-change marker policy.
- Description casing.
- Body and footer policy.

### 6.3 Component or subsystem prefix

Pattern:

```text
<component>: <summary>
```

Examples:

```text
auth: refresh expired access tokens
net/http: stop reusing connections after timeout
compiler/checker: improve union narrowing
storage/cache: evict expired entries during lookup
githooks.txt: clarify the introductory example
```

Common variations:

```text
[auth] Refresh expired access tokens
Auth: Refresh expired access tokens
auth - Refresh expired access tokens
CORE/API: Refresh expired access tokens
```

This resembles a Conventional Commit scope, but the prefix identifies the affected area rather than the semantic kind of change.

Required controls:

- Component vocabulary inferred from history or paths.
- Separator: colon, brackets, dash, or slash hierarchy.
- Component casing.
- Summary casing.
- Whether one or multiple components are allowed.

For automatic scope/component inference, directory names and recent history are useful evidence, but history should take precedence over raw path names. A repository may call a component `compiler` even when the changed path is `src/checker/`.

### 6.4 Work-item and ticket references

Work-item identifiers are metadata. The model can place them correctly, but it must not invent them.

#### Jira-style identifiers

Common forms:

```text
[PAY-1428] Refresh expired access tokens
PAY-1428: Refresh expired access tokens
PAY-1428 Refresh expired access tokens
[PAY-1428]: Refresh expired access tokens
Refresh expired access tokens [PAY-1428]
Refresh expired access tokens (PAY-1428)
```

Multiple-ticket forms also exist:

```text
[PAY-1428][SEC-231] Refresh expired access tokens
PAY-1428, SEC-231: Refresh expired access tokens
```

The broad identifier shape is usually similar to:

```regex
[A-Z][A-Z0-9_]*-[0-9]+
```

The actual project-key policy should be learned from repository history or supplied in configuration.

#### GitHub references

Common forms:

```text
Refresh expired access tokens (#4821)
#4821 Refresh expired access tokens
GH-4821: Refresh expired access tokens
```

Closing references commonly appear in the body or trailers:

```text
Fixes #4821
Closes #4821
Resolves owner/repository#4821
```

GitHub recognizes closing keywords in commit messages when the referenced work reaches the default branch.

#### GitLab references

GitLab commonly uses:

```text
#123                     issue
!456                     merge request
group/project#123        cross-project issue
group/project!456        cross-project merge request
```

Examples:

```text
Refresh expired access tokens (!456)
Fixes #123
Closes group/project#123
```

GitLab also recognizes Jira-like uppercase identifiers when a Jira integration is enabled.

#### Azure Boards references

Azure Boards uses the `AB#<id>` form:

```text
Refresh expired access tokens AB#4821
Fixes AB#4821
```

#### Other tracker styles

The renderer should support configurable templates for other ecosystems:

```text
Bug 4821: Refresh expired access tokens
bug #4821: Refresh expired access tokens
Issue 4821: Refresh expired access tokens
CVE-2026-1234: Prevent token disclosure in logs
```

Tracker controls:

- Tracker kind.
- Identifier value.
- Prefix, suffix, or trailer placement.
- Bracket/parenthesis style.
- Separator.
- Closing keyword.
- Multiple-identifier policy.

### 6.5 Bracketed or uppercase category

Patterns:

```text
[<category>] <summary>
<CATEGORY>: <summary>
```

Examples:

```text
[Fix] Refresh expired access tokens
[Security] Redact tokens from request logs
FIX: Refresh expired access tokens
DOCS: Clarify authentication setup
```

Categories may behave like Conventional Commit types but are not necessarily SemVer-oriented. They require a configurable vocabulary and casing policy.

### 6.6 Gitmoji

The Gitmoji specification describes a message as an intention emoji, optional scope, and message:

```text
<intention> [optional scope][optional colon] <message>
```

Examples:

```text
🐛 Fix expired-token handling
✨ Add access-token refresh
⚡️ Lazy-load dashboard images
♻️ (auth): Extract token refresh service
:bug: Fix expired-token handling
```

Projects also combine Gitmoji with Conventional Commits:

```text
🐛 fix(auth): refresh expired access tokens
✨ feat(api): add cursor pagination
```

Gitmoji should be implemented primarily as a rendering profile. The semantic intention can be mapped from the normalized change type. Repositories may customize the emoji mapping, so user configuration must be able to override the default.

### 6.7 Hybrid formats

Enterprise repositories frequently combine multiple convention families:

```text
[PAY-1428] fix(auth): refresh expired access tokens
fix(auth): refresh expired access tokens [PAY-1428]
PAY-1428 fix(auth): refresh expired access tokens
fix(auth): refresh expired access tokens (#4821)
🐛 [PAY-1428] fix(auth): refresh expired access tokens (#4821)
```

Hybrid support should be compositional. The system should not require a separately trained style for every possible combination of ticket, type, scope, emoji, and issue suffix.

### 6.8 Subject plus body

Some repositories expect only a subject. Others expect an explanatory body for non-trivial changes.

Example:

```text
fix(auth): refresh expired access tokens before retrying

Unauthorized requests were retried using the original expired token. Refresh
the token before issuing the retry so subsequent requests use valid
credentials.
```

Body modes:

| Mode | Behavior |
| --- | --- |
| `none` | Generate only the subject. |
| `auto` | Generate a body only when the diff contains important non-obvious behavior. |
| `short` | Generate one compact explanatory paragraph. |
| `detailed` | Generate motivation, behavior, and notable constraints. |

For a 2B model, `none` and `short` should be the primary modes. Detailed bodies require stronger semantic understanding and should be evaluated separately.

### 6.9 Trailers

Git trailers are structured lines at the end of a commit message. Common examples include:

```text
Fixes: PAY-1428
Refs: PAY-1428
Closes: #4821
Signed-off-by: Name <email@example.com>
Co-authored-by: Name <email@example.com>
Reviewed-by: Name <email@example.com>
Acked-by: Name <email@example.com>
Tested-by: Name <email@example.com>
Change-Id: I8c7319c30e...
BREAKING CHANGE: clients must provide an OAuth token.
```

Trailer responsibilities should be divided as follows:

| Trailer | Responsible component |
| --- | --- |
| `BREAKING CHANGE` | Model proposes; user or policy may confirm. |
| `Fixes`, `Refs`, `Closes` | Renderer inserts from supplied work-item metadata. |
| `Signed-off-by` | Git/client tooling inserts from verified author identity. |
| `Co-authored-by` | Client inserts from explicit user-provided identities. |
| `Reviewed-by`, `Acked-by`, `Tested-by` | Review/CI tooling inserts from authoritative workflow data. |
| `Change-Id` | Gerrit hook inserts. |

The model must never hallucinate people, email addresses, review results, test results, or Change-Ids.

### 6.10 Gerrit

Gerrit uses a `Change-Id` footer to associate amended or rebased commits with the same review:

```text
Improve token refresh behavior

Refresh the token before retrying unauthorized requests.

Change-Id: I8c7319c30e1234567890abcdef1234567890abcd
```

The semantic subject and body are model responsibilities. The Change-Id is not. Gerrit's `commit-msg` hook should insert it after generation.

### 6.11 Linux/kernel-style patch subjects

Email-based patch workflows may show subjects such as:

```text
[PATCH v3 2/7] net: prevent connection reuse after timeout
```

The `[PATCH v3 2/7]` portion is patch-series transport metadata generated by `git format-patch` or supplied during submission. The permanent commit subject is generally the semantic portion:

```text
net: prevent connection reuse after timeout
```

The dataset should not teach the model to prepend `[PATCH ...]` in ordinary commit-generation mode. A future patch-email mode may render it from series metadata.

Kernel-style trailers may include:

```text
Fixes: c742e623e941 ("mwifiex: sdio card reset enhancement")
Signed-off-by: Name <email@example.com>
Reviewed-by: Name <email@example.com>
Tested-by: Name <email@example.com>
```

Again, authoritative workflow tooling should provide identities and commit references.

## 7. Special commit categories

These categories are valid but should not be mixed indiscriminately with ordinary change-description examples.

### 7.1 Reverts

Examples:

```text
Revert "Add asynchronous token refresh"
revert(auth): remove asynchronous token refresh
```

Reverts should use a dedicated mode because the target should identify the reverted behavior or commit. The required original commit metadata is not always present in the inverse diff.

### 7.2 Backports and cherry-picks

Examples:

```text
[Backport 1.8] Fix expired-token handling
Backport #4821 to release/1.8
```

Backport metadata should come from the source commit and target branch. Ordinary generation mode should not infer it from the diff.

### 7.3 Releases and version bumps

Examples:

```text
release: prepare 4.2.1
chore(release): publish 4.2.1
Bump version to 4.2.1
```

These are often generated by release tooling. Keep them out of the main semantic dataset or place them in a distinct release mode.

### 7.4 Dependency updates

Examples:

```text
build(deps): bump jackson-core from 2.17.0 to 2.17.1
Bump lodash from 4.17.20 to 4.17.21
```

Automated dependency messages are highly repetitive and can overwhelm a corpus. Exclude bot-generated examples from the general dataset. A dedicated dependency-update formatter can generate them deterministically from package metadata.

### 7.5 Security fixes

Examples:

```text
security(auth): redact tokens from debug logs
CVE-2026-1234: Prevent token disclosure in debug logs
```

The model may classify a security-relevant change, but it must not invent a CVE identifier or disclose sensitive exploit detail. Security identifiers and disclosure policy must be supplied externally.

## 8. Outputs that should be rejected from the main dataset

Reject or quarantine these patterns:

```text
Merge pull request #4821
Merge branch 'main' into feature/token-refresh
fixup! Add token refresh
squash! Add token refresh
amend! Add token refresh
WIP
wip
Address review comments
Fix tests
Minor fixes
Small changes
Update files
Changes
Initial commit
```

Also reject or separately classify:

- Octopus and ordinary merge commits.
- Commits whose useful message is generated solely from a PR title when a cleaner squash commit is available.
- Bot-authored dependency, release, formatting, and synchronization commits.
- Mass-generated code and snapshot updates.
- Commits with only trailers and no meaningful subject.
- Messages containing secrets, credentials, customer identifiers, or unnecessary personal data.
- Diffs that are too large or heterogeneous for one accurate message.
- Commits touching separately licensed or excluded source trees.

`Initial commit` may be valid for users, but it contributes little to diff-understanding training and should not occupy meaningful corpus capacity.

## 9. Required support matrix

| Feature | Model generates | Renderer formats | External/tooling input | Main dataset |
| --- | ---: | ---: | ---: | ---: |
| Semantic summary | Yes | No | No | Yes |
| Change type | Yes | Uses it | Optional override | Yes |
| Scope/component | Yes | Uses it | Optional override/history | Yes |
| Plain subject | Yes | Yes | Style profile | Yes |
| Conventional Commit | Semantic fields | Yes | Type/scope policy | Yes |
| Jira prefix/suffix | No identifier invention | Yes | Ticket ID | Yes, with redacted/normalized IDs if needed |
| GitHub/GitLab reference | No identifier invention | Yes | Issue/MR number | Yes |
| Azure `AB#` reference | No identifier invention | Yes | Work-item ID | Yes |
| Gitmoji | Intention/type | Yes | Emoji mapping | Yes, capped |
| Breaking-change claim | Proposes | Yes | Optional confirmation | Yes, carefully reviewed |
| Explanatory body | Yes | Wraps it | Body mode | Yes |
| Closing trailer | No identifier invention | Yes | Work-item metadata | Yes |
| DCO/reviewer trailers | No | Yes | Authoritative identities | No as generation targets |
| Gerrit Change-Id | No | No | Gerrit hook | No as generation target |
| Patch-series prefix | No | Future patch renderer | Series metadata | No in ordinary mode |
| Merge message | No in ordinary mode | Optional special renderer | Branch/PR metadata | Exclude |

## 10. Recommended architecture

### 10.1 Semantic intermediate representation

The preferred model target is a structured representation:

```json
{
  "kind": "fix",
  "scope": "auth",
  "summary": "refresh expired access tokens before retrying requests",
  "body": "Unauthorized requests were retried with the original expired token.",
  "breaking": false,
  "confidence": "high"
}
```

The renderer then creates the requested message.

Plain:

```text
Refresh expired access tokens before retrying requests
```

Conventional:

```text
fix(auth): refresh expired access tokens before retrying requests
```

Jira plus Conventional:

```text
[PAY-1428] fix(auth): refresh expired access tokens before retrying requests
```

Gitmoji plus PR suffix:

```text
🐛 fix(auth): refresh expired access tokens before retrying requests (#4821)
```

This approach lets users define new formats without fine-tuning the model again.

### 10.2 Why rendering should be deterministic

Convention is mostly syntax. A deterministic renderer provides:

- Exact placement of ticket and issue identifiers.
- Reliable punctuation, brackets, casing, and separators.
- Enforced subject-length limits.
- No hallucinated identities or Change-Ids.
- User-defined templates.
- Consistent behavior from a small model.
- Easier unit testing than free-form generation.

The model should spend its limited capacity understanding code changes, not memorizing every permutation of brackets and colons.

### 10.3 Optional direct-message objective

The training run may include a secondary task:

```text
diff + convention profile + metadata -> fully rendered message
```

This can improve instruction following and provide a standalone model experience. It should not replace the structured objective. A reasonable starting mixture is:

- 70–80% structured semantic output.
- 20–30% convention-conditioned rendered output.

Measure whether the secondary objective harms semantic accuracy before increasing its weight.

## 11. Convention profile

An inference profile should resemble:

```yaml
style: conventional
types:
  - feat
  - fix
  - refactor
  - perf
  - test
  - docs
  - build
  - ci
  - chore
scope:
  policy: optional
  source: history_then_paths
ticket:
  kind: jira
  value: PAY-1428
  placement: prefix
  template: "[{ticket}] "
issue:
  kind: github
  value: 4821
  placement: none
subject:
  case: lower
  imperative: true
  final_period: false
  soft_limit: 72
body:
  mode: short
  wrap: 72
trailers:
  closing_keyword: "Fixes"
breaking_change:
  marker: bang_and_footer
```

User configuration must override automatic detection. If a field is unknown, prefer a safe neutral default rather than guessing an organization-specific value.

## 12. Dataset record

Keep the raw message, parsed fields, convention labels, and provenance:

```json
{
  "repository": "example/project",
  "commit": "0123456789abcdef",
  "parent": "fedcba9876543210",
  "diff": "...",
  "raw_message": "[PAY-1428] fix(auth): refresh expired tokens",
  "subject": "[PAY-1428] fix(auth): refresh expired tokens",
  "body": null,
  "style": "ticket+conventional",
  "kind": "fix",
  "scope": "auth",
  "summary": "refresh expired tokens",
  "ticket_kind": "jira",
  "ticket_value": "PAY-1428",
  "ticket_placement": "prefix",
  "issue_reference": null,
  "breaking": false,
  "trailers": [],
  "is_merge": false,
  "is_bot": false,
  "quality_score": 0.93,
  "license_spdx": "Apache-2.0",
  "license_blob_sha": "...",
  "collected_at": "2026-08-17T00:00:00Z"
}
```

If the public dataset should not expose real internal-looking identifiers, preserve the pattern while normalizing the value consistently within the example:

```text
PAY-1428 -> PROJ-123
```

Do not normalize identifiers when the exact reference is necessary for reproducible public-source provenance unless the release policy explicitly requires it.

## 13. Convention detection

### 13.1 Input history

Inspect approximately 50–200 recent accepted, non-merge commits. Exclude bots and obvious automation before detecting the style.

Measure:

- Conventional Commit usage rate.
- Observed type vocabulary.
- Observed scope vocabulary.
- Component-prefix usage rate.
- Jira/ticket patterns and placement.
- GitHub/GitLab issue or PR suffix rate.
- Gitmoji usage rate.
- Subject casing and final-period rate.
- Subject-length percentiles.
- Body frequency and average length.
- Common trailer keys.

### 13.2 Classification order

Order matters because formats overlap. A recommended order is:

1. Detect and exclude merge/autosquash/automation patterns.
2. Extract trailers from the end of the message.
3. Extract work-item prefixes and suffixes.
4. Extract emoji or Gitmoji shortcode.
5. Detect Conventional Commits.
6. Detect component/subsystem prefixes.
7. Detect bracketed or uppercase categories.
8. Classify the remaining subject as plain.

### 13.3 Starting regular expressions

These are seed patterns, not a complete parser.

Conventional Commit:

```regex
^(?<type>[a-zA-Z][a-zA-Z0-9_-]*)(\((?<scope>[^)]+)\))?(?<breaking>!)?:\s+(?<summary>.+)$
```

Jira-like prefix:

```regex
^\[?(?<ticket>[A-Z][A-Z0-9_]*-[0-9]+)\]?(?::|\s+-)?\s+(?<rest>.+)$
```

GitHub/GitLab numeric suffix:

```regex
^(?<summary>.+?)\s+\((?<reference>[#!][0-9]+)\)$
```

Gitmoji Unicode or shortcode should be parsed using a maintained emoji mapping rather than a single broad regular expression.

Component prefix:

```regex
^(?<component>[a-zA-Z0-9_.\/-]+):\s+(?<summary>.+)$
```

Run Conventional Commit detection before component detection, because `fix(auth): ...` otherwise resembles a component prefix.

Merge/autosquash exclusions:

```regex
^(Merge |merge |fixup! |squash! |amend! |WIP\b|wip\b)
```

Detection should produce probabilities and a profile summary, not pretend every repository follows one style perfectly. For example:

```json
{
  "dominant_style": "component",
  "confidence": 0.82,
  "component_rate": 0.78,
  "plain_rate": 0.17,
  "other_rate": 0.05
}
```

## 14. Training-data construction

### 14.1 Diff alignment

For an ordinary single-parent commit, pair the message with the diff against its parent. Exclude merge commits from the primary dataset because multi-parent semantics and generic merge messages make the label ambiguous.

For root commits, either diff against the empty tree or exclude them from the initial corpus. They are rarely useful for this task.

### 14.2 Quality filters

Reject examples when:

- The subject is empty, generic, or template-only.
- The message describes only review activity rather than the code change.
- The diff is dominated by generated files, lockfiles, snapshots, formatting, or vendored code.
- The changed code is separately licensed or excluded by policy.
- The diff is too large for the model context window.
- The change contains multiple unrelated concerns.
- The message and diff disagree.
- The message contains secrets or unnecessary personal information.
- The commit is bot-generated or an automated sync.

Prefer examples where:

- The subject identifies the main behavior or structure changed.
- The message is specific enough to distinguish the diff.
- The diff is focused and reviewable.
- The type and scope can be justified from the diff.
- A body, when present, explains motivation or behavior rather than restating file changes.

### 14.3 Balancing by convention

Do not preserve the raw corpus distribution. A few large projects could dominate both language and style.

A reasonable initial target is:

| Convention group | Suggested share |
| --- | ---: |
| Plain imperative | 30% |
| Conventional Commits | 25% |
| Component/subsystem | 15% |
| Ticket-based | 15% |
| GitHub/GitLab/Azure issue-reference formats | 10% |
| Gitmoji, category, and hybrid formats | 5% |

These percentages are starting points. Adjust them after measuring evaluation performance and real user demand.

Balance across:

- Programming language.
- Repository.
- Change type.
- Diff size.
- Subject-only versus subject-plus-body.
- Bug fix, feature, refactor, test, docs, build, CI, and performance work.

Cap examples per repository so repository-specific phrasing does not become the model's default voice.

### 14.4 Multi-render augmentation

One normalized semantic example can be rendered into several styles:

```text
Refresh expired access tokens before retrying requests
fix(auth): refresh expired access tokens before retrying requests
auth: refresh expired access tokens before retrying requests
[PROJ-123] Refresh expired access tokens before retrying requests
🐛 fix(auth): refresh expired access tokens before retrying requests
```

This is useful for teaching style control, but it does not add new semantic evidence. Limit augmented variants so they do not overwhelm naturally occurring messages.

All variants derived from the same diff must stay in the same train, validation, or test split.

### 14.5 Split policy

Use repository-aware and time-aware splits:

- Keep later commits for validation and test.
- Prevent the same or near-duplicate patch from appearing across splits.
- Keep backports and cherry-picks with their original change.
- Keep all rendered variants of one semantic example together.
- Include a repository-held-out evaluation set to measure adaptation to unseen styles.

## 15. Inference workflow

Recommended sequence:

1. Read explicit user or repository configuration.
2. If configuration is absent, analyze recent accepted commits.
3. Extract ticket or work-item metadata from explicit arguments, branch name, or integrated tracker.
4. Build the convention profile.
5. Send the diff and semantic constraints to the model.
6. Validate the structured output.
7. Render the message deterministically.
8. Enforce length, required fields, and prohibited trailers.
9. Show the result for user confirmation before committing unless the user has explicitly enabled automatic commits.

Suggested model input:

```text
Task: Describe the supplied Git diff as structured commit semantics.

Allowed types: feat, fix, refactor, perf, test, docs, build, ci, chore
Scope policy: optional
Body mode: short
Do not invent issue identifiers, people, test results, or breaking changes.

Git diff:
<diff>
```

The formatter receives the model result plus profile and external metadata. This keeps the model prompt focused on code understanding.

## 16. Evaluation

Evaluate semantic accuracy and convention compliance separately.

### 16.1 Semantic metrics

- Does the message identify the main change?
- Is every factual claim supported by the diff?
- Does it avoid missing an important behavior change?
- Is the inferred type defensible?
- Is the inferred scope relevant?
- Is a breaking-change claim justified?
- Does the body explain motivation or behavior rather than narrating lines?

Exact string matching is insufficient because multiple messages can correctly describe the same diff. Use human review or a carefully validated rubric-based judge for semantic quality.

### 16.2 Convention metrics

Convention compliance can be measured deterministically:

- Type is in the allowed vocabulary.
- Scope obeys required/optional/forbidden policy.
- Ticket and issue identifiers match supplied metadata exactly.
- Prefix, suffix, brackets, emoji, and separators match the profile.
- Subject length stays within policy.
- Casing and final-period policy are respected.
- Required body or trailers are present.
- Forbidden or hallucinated trailers are absent.
- Conventional Commit syntax parses successfully when requested.

### 16.3 Test suites

Maintain at least these evaluation slices:

- Plain imperative subjects.
- Conventional Commits with and without scopes.
- Component-prefix subjects.
- Jira prefix and suffix variants.
- GitHub and GitLab issue-reference variants.
- Azure `AB#` references.
- Gitmoji and hybrid rendering.
- Subject-plus-body output.
- Breaking changes.
- No-ticket inputs that test identifier hallucination.
- No-person inputs that test identity hallucination.
- Unseen repositories and custom templates.
- Long or multi-file diffs near the supported context limit.

## 17. Suggested implementation phases

### Phase 1: Core semantic generator

- Train `diff -> structured semantics`.
- Support plain and Conventional Commit rendering.
- Support subject-only and short-body modes.
- Exclude merges, bots, generated changes, and low-quality subjects.

### Phase 2: Repository adaptation

- Detect type, scope, component, casing, and length policies from history.
- Add Jira, GitHub, GitLab, and Azure work-item placement.
- Add configurable templates.

### Phase 3: Extended conventions

- Add Gitmoji and bracketed categories.
- Add hybrid template composition.
- Add Gerrit/DCO integration while keeping authoritative trailers outside the model.
- Add optional revert, backport, dependency, release, and patch-email modes.

### Phase 4: Open-source hardening

- Publish the convention-profile schema.
- Provide a profile detector and explain its confidence.
- Provide a linter and deterministic renderer.
- Publish convention-specific evaluation sets.
- Document dataset provenance, license evidence, filtering, removal, and regeneration procedures.

## 18. Acceptance criteria for the first public version

The first release is ready when it can:

- Generate an accurate normalized summary from a focused diff.
- Render plain, Conventional Commit, component, Jira, GitHub/GitLab reference, Azure `AB#`, and at least one hybrid style.
- Infer a dominant style from recent repository history.
- Accept a user-defined template that overrides inferred style.
- Preserve supplied identifiers exactly and invent none.
- Avoid generating identities, Change-Ids, or review/test claims.
- Reject or warn on merge commits, autosquash messages, huge diffs, and low-confidence semantic output.
- Pass held-out semantic evaluations and deterministic convention validators.

## 19. References

- [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)
- [Git: Submitting Patches](https://git-scm.com/docs/SubmittingPatches)
- [Git: `git interpret-trailers`](https://git-scm.com/docs/git-interpret-trailers)
- [GitHub: Linking a pull request to an issue](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue)
- [GitLab: Managing and automatically closing issues](https://docs.gitlab.com/user/project/issues/managing_issues/)
- [GitLab Flavored Markdown references](https://docs.gitlab.com/user/markdown/)
- [GitLab Jira issue integration](https://docs.gitlab.com/integration/jira/issues/)
- [Azure Boards and GitHub work-item references](https://learn.microsoft.com/en-us/azure/devops/release-notes/2019/sprint-149-update)
- [Gitmoji specification](https://gitmoji.dev/specification)
- [Gerrit `commit-msg` hook](https://gerrit-review.googlesource.com/Documentation/cmd-hook-commit-msg.html)
- [Gerrit Change-Ids](https://gerrit-review.googlesource.com/Documentation/user-changeid.html)
- [Linux kernel: Submitting patches](https://www.kernel.org/doc/html/latest/process/submitting-patches.html)

