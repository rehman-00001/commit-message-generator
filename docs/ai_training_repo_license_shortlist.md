# Source repositories for a PR-summary training dataset

Audit date: 17 August 2026

## Bottom line

I did **not** find a mature, high-PR GitHub or GitLab repository whose license literally says that third parties may use its source code to train AI models.

The repositories below instead use established permissive software licenses—MIT, Apache-2.0, or BSD-3-Clause—that grant broad rights to use, copy, modify, and redistribute the code. Those grants make them substantially safer training candidates than unlicensed, custom-licensed, noncommercial, GPL, or AGPL repositories, but calling them “explicit AI-training consent” would overstate what their licenses say.

This distinction matters:

- If your standard is **literal AI-specific permission**, none of the repositories below passes without a separate written grant from the owner.
- If your standard is **a permissive copyright license broad enough to support cloning and computational use**, these are strong candidates, subject to attribution, notice, per-file license checks, platform terms, and legal review before public/commercial release.

The [MIT license](https://opensource.org/license/mit) permits unrestricted dealing in the software, including use, copying, modification, publication, distribution, sublicensing, and sale, subject to preserving the notice. [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) grants rights to reproduce, prepare derivative works, sublicense, and distribute, with license/notice obligations and an express patent grant. [BSD-3-Clause](https://spdx.org/licenses/BSD-3-Clause.html) permits source and binary use and redistribution with notice and non-endorsement conditions.

GitHub also states that content added to a repository containing a license is licensed under the same terms, unless a separate contributor agreement supersedes it. This strengthens the “inbound equals outbound” position for contributed code. It does not turn the repository license into an AI-specific license, and it should not be treated as an automatic blanket clearance for every issue comment, attachment, linked ticket, or third-party snippet. See [GitHub Terms, Contributions Under Repository License](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#6-contributions-under-repository-license).

## Recommended repository pool

The merged-PR figures are approximate GitHub search totals observed on the audit date. They are availability figures, not the number of examples that should survive filtering. The 19 GitHub repositories provide about **386,761 merged PRs** in aggregate before filtering.

| Tier | Repository | Primary language | Root license | Approx. merged PRs | Dataset note |
| --- | --- | --- | --- | ---: | --- |
| A | [apache/kafka](https://github.com/apache/kafka) | Java | [Apache-2.0](https://github.com/apache/kafka/blob/trunk/LICENSE) | 13,810 | Strong PR bodies and frequent Jira-style issue references; remove generated protocol/docs-only changes as needed. |
| A | [apache/beam](https://github.com/apache/beam) | Java, with Python/Go subtrees | [Apache-2.0](https://github.com/apache/beam/blob/master/LICENSE) | 22,321 | Rich descriptions and issue links; filter by language/path to avoid mixing SDKs unintentionally. |
| A | [apache/flink](https://github.com/apache/flink) | Java | [Apache-2.0](https://github.com/apache/flink/blob/master/LICENSE) | 11,905 | Strong issue-linked change descriptions; retain Apache NOTICE provenance. |
| B | [quarkusio/quarkus](https://github.com/quarkusio/quarkus) | Java | [Apache-2.0](https://github.com/quarkusio/quarkus/blob/main/LICENSE) | 27,127 | High volume, but recent samples contained more dependency/automation noise; apply strict filters. |
| A | [microsoft/vscode](https://github.com/microsoft/vscode) | TypeScript | [MIT](https://github.com/microsoft/vscode/blob/main/LICENSE.txt) | 51,913 | Excellent real-world frontend/editor code and useful PR bodies. Use repository source only; Microsoft’s downloadable VS Code product has different terms. |
| A | [vercel/next.js](https://github.com/vercel/next.js) | JavaScript/TypeScript | [MIT](https://github.com/vercel/next.js/blob/canary/license.md) | 28,127 | High volume and detailed PR templates; exclude large generated fixtures, lockfiles, and mass test snapshots. |
| A | [vitejs/vite](https://github.com/vitejs/vite) | TypeScript | [MIT](https://github.com/vitejs/vite/blob/main/LICENSE) | 6,572 | Clean, focused changes and good issue references; useful for frontend tooling coverage. |
| B | [microsoft/TypeScript](https://github.com/microsoft/TypeScript) | TypeScript | [Apache-2.0](https://github.com/microsoft/TypeScript/blob/main/LICENSE.txt) | 14,796 | Valuable compiler/code-intelligence changes; filter generated baselines and test-output updates. |
| A | [django/django](https://github.com/django/django) | Python | [BSD-3-Clause](https://github.com/django/django/blob/main/LICENSE) | 10,640 | Very high description and issue-reference quality; good conventional backend changes. |
| A | [scikit-learn/scikit-learn](https://github.com/scikit-learn/scikit-learn) | Python | [BSD-3-Clause](https://github.com/scikit-learn/scikit-learn/blob/main/COPYING) | 14,596 | Strong PR bodies and no bot noise in the recent sample; exclude vendored/generated scientific assets. |
| A | [pydantic/pydantic](https://github.com/pydantic/pydantic) | Python/Rust | [MIT](https://github.com/pydantic/pydantic/blob/main/LICENSE) | 4,066 | Excellent issue linkage and focused diffs; path-filter if you want Python-only examples. |
| B | [huggingface/transformers](https://github.com/huggingface/transformers) | Python | [Apache-2.0](https://github.com/huggingface/transformers/blob/main/LICENSE) | 20,164 | Large, well-described pool, but model-addition PRs can bias the dataset; cap and stratify aggressively. |
| A | [prometheus/prometheus](https://github.com/prometheus/prometheus) | Go | [Apache-2.0](https://github.com/prometheus/prometheus/blob/main/LICENSE) | 8,781 | Strong descriptions and conventional backend/system changes; good primary Go source. |
| A | [caddyserver/caddy](https://github.com/caddyserver/caddy) | Go | [Apache-2.0](https://github.com/caddyserver/caddy/blob/master/LICENSE) | 2,372 | Smaller but clean PR pool with strong issue references and little recent bot noise. |
| B | [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes) | Go | [Apache-2.0](https://github.com/kubernetes/kubernetes/blob/master/LICENSE) | 65,181 | Enormous pool, but heavy automation, dependency, generated, vendor, and release-cherry-pick noise requires aggressive filtering. |
| A | [gitlab-org/gitlab-runner](https://gitlab.com/gitlab-org/gitlab-runner) | Go | [MIT](https://gitlab.com/gitlab-org/gitlab-runner/-/blob/main/LICENSE) | At least 2,700 visible merged MRs | Strong structured MR templates; GitLab says MIT-code contributions are subject to its DCO. Requires a separate GitLab MR collector. |
| A | [dotnet/runtime](https://github.com/dotnet/runtime) | C# | [MIT](https://github.com/dotnet/runtime/blob/main/LICENSE.TXT) | 47,262 | Large, varied, well-described pool; exclude native external code and honor THIRD-PARTY-NOTICES. |
| A | [dotnet/maui](https://github.com/dotnet/maui) | C# | [MIT](https://github.com/dotnet/maui/blob/main/LICENSE.txt) | 11,359 | Good application/framework diversity and detailed PR bodies; filter generated platform assets. |
| A | [AvaloniaUI/Avalonia](https://github.com/AvaloniaUI/Avalonia) | C# | [MIT](https://github.com/AvaloniaUI/Avalonia/blob/main/licence.md) | 6,023 | Clean recent sample and valuable UI/application changes; useful counterweight to .NET internals. |
| B | [dotnet/aspnetcore](https://github.com/dotnet/aspnetcore) | C# | [MIT](https://github.com/dotnet/aspnetcore/blob/main/LICENSE.txt) | 19,746 | High-value web/backend code, but recent samples contained more bot/sync traffic; filter authors and labels. |

Tier A means “seed the first collection.” Tier B means “include after stronger path, author, and change-type filtering.” It is not a legal-risk ranking; every row still needs the same provenance controls.

## Explicit anti-AI opt-out audit

As of **17 August 2026**, I found **no explicit repository-wide statement prohibiting AI/ML training** in the current public policy surface of any of the 20 candidates. The audit checked each default branch's root license and notice material, README and contribution guidance, root `.gitattributes` where present, recursively visible filenames for common AI/opt-out policy markers, and any AI-specific policy or instruction files discovered during that scan. GitLab Runner's current LICENSE, README, and CONTRIBUTING files were checked separately on GitLab.

The AI-named files that did appear are not training opt-outs:

- [Quarkus `AI_POLICY.md`](https://github.com/quarkusio/quarkus/blob/main/AI_POLICY.md) regulates AI-assisted community contributions, welcomes AI tools with human oversight, and expressly says it is not about banning AI.
- Kafka, TypeScript, Pydantic, Transformers, Caddy, and Avalonia have contribution rules for disclosing or supervising AI-assisted pull requests; none states that the repository source may not be used for training.
- Transformers' `.ai/` directory and [.NET MAUI's `README-AI.md`](https://github.com/dotnet/maui/blob/main/.github/README-AI.md) contain coding-agent instructions, not restrictions on training reuse.
- No root `.ai_exclude`, `AI.txt`, `NOAI` file, or repository-level `robots.txt` opt-out marker was found in the 19 GitHub candidates. Test-fixture `robots.txt` files are unrelated application fixtures, not repository policies.
- [GitLab Runner's current MIT license](https://gitlab.com/gitlab-org/gitlab-runner/-/raw/main/LICENSE), README, and contribution terms contain no explicit AI-training prohibition.

This is a dated negative-policy check, not a permanent guarantee or a legal conclusion. Maintainers can change policies, an unusual per-file notice may supersede the repository default, and absence of a prohibition is not the same as literal AI-training consent. The collector must therefore repeat this check and fail closed before every ingestion run.

## Suggested first collection

Do not ingest all 386,000 available PRs. Start with approximately 500–1,000 accepted examples from each language family, sampled from Tier A projects and capped per repository. For a first 5,000-example public-source pool:

| Language family | Initial repositories | Target accepted examples |
| --- | --- | ---: |
| Java | Kafka, Beam, Flink | 1,000 |
| TypeScript/JavaScript | VS Code, Next.js, Vite | 1,000 |
| Python | Django, scikit-learn, Pydantic | 1,000 |
| Go | Prometheus, Caddy, GitLab Runner | 1,000 |
| C# | .NET Runtime, MAUI, Avalonia | 1,000 |

Add Tier B repositories only to fill measurable gaps such as larger multi-file changes, compiler changes, infrastructure changes, or underrepresented frameworks.

## Mandatory collection controls

1. **Pin the rights evidence at collection time.** Record repository URL, platform, PR/MR number, merge commit SHA, base SHA, license SPDX ID, license path, license blob SHA, license text hash, default branch, collection timestamp, and collector version.
2. **Check the historical revision, not only today’s main branch.** A project can relicense. Resolve the license and NOTICE files at the PR’s merge commit or relevant base commit.
3. **Apply an explicit anti-AI veto.** Reject a repository—or the affected subtree/file—if any LICENSE, NOTICE, README, CONTRIBUTING, AI policy, terms document, repository metadata, opt-out marker, `.gitattributes` rule, or per-file header says the material must not be used for AI/ML training, training-data or dataset creation, model improvement, embeddings, automated text/data mining, or a materially equivalent purpose. A contribution-only rule is not a training veto unless its wording reaches reuse of the source.
4. **Fail closed on ambiguity and re-scan.** Run the veto scan immediately before every collection, inspect both the current default branch and the historical merge/base revision, hash the policy evidence, and send unclear language to manual review. Do not ingest while the review is unresolved.
5. **Reject other ambiguous repositories and files.** Exclude missing/custom/research-only/noncommercial licenses, forks, archived repos, submodules, and files with conflicting SPDX headers.
6. **Exclude separately licensed trees.** At minimum reject `vendor/`, `third_party/`, `external/`, `node_modules/`, generated code, distributions, build outputs, coverage, fixtures copied from upstream, snapshots, minified files, maps, and lockfiles unless a per-file audit explicitly approves them.
7. **Remove low-signal changes.** Exclude bots, dependency bumps, version-only changes, release merges/cherry-picks, bulk formatting, mass renames, translation-only changes, and generated baseline updates.
8. **Use PR/MR title and body, not discussions.** Do not ingest review comments, general issue discussions, usernames, avatars, reactions, screenshots, or external attachments. Redact emails, handles, URLs, IPs, secrets, tokens, and customer identifiers.
9. **Require meaningful supervision.** Keep examples only when the description explains intent or behavior and agrees with the final merged diff. Reject empty/template-only bodies and descriptions that refer only to inaccessible tickets.
10. **Preserve notices.** Keep Apache NOTICE data and MIT/BSD copyright notices in a source ledger. If distributing source excerpts or patches, ship an attribution/notices bundle and retain per-example provenance.
11. **Split by repository and time.** Never randomly split PRs from the same repository across train and test without a time boundary; otherwise style and near-duplicate leakage will inflate evaluation.
12. **Support removal.** Maintain a source ledger that can delete every example derived from a repository, PR, commit, author, or file path if the owner requests removal or a license problem is discovered.

## PR-description licensing caveat

Your input code/diff and your target PR description are different copyrighted materials.

- The diff is composed of repository source code and is governed by the applicable code license, including any per-file exceptions.
- GitHub’s current Terms say content added to a licensed repository is contributed under that repository’s license unless another agreement supersedes it. This is helpful evidence for PR contributions.
- It remains prudent to exclude general issue comments, review conversations, externally linked Jira tickets, screenshots, and attachments because their licensing and personal-data status can differ from the repository code.
- GitLab states that contributions to its MIT-licensed code are subject to the DCO, which strengthens provenance for GitLab Runner’s code. Treat MR prose conservatively unless your legal review confirms its scope.

For the lowest-risk public release, keep the extracted dataset private and publish only the collector, source manifest, filtering rules, and reconstruction instructions. If you later publish patches, PR text, or a trained adapter, perform a separate license review, memorization/regurgitation testing, attribution review, secret/PII rescan, and takedown-readiness check.

## Repositories intentionally not prioritized

- Repositories with no license: public visibility permits viewing/forking through the platform, but GitHub warns that default copyright otherwise reserves reproduction, distribution, and derivative-work rights. See [GitHub’s licensing guidance](https://docs.github.com/articles/licensing-a-repository).
- GPL/AGPL/copyleft repositories: excluded from the initial pool to avoid unresolved output/derivative-work questions and more complex distribution obligations.
- Custom “no AI,” noncommercial, research-only, or source-available licenses: rejected.
- `spring-projects/spring-boot`: excellent Java source, but GitHub search returned only about 200 merged PRs at audit time, so it is a poor source for this specific PR-description dataset despite its popularity.
- Multi-license or vendored subtrees: rejected at the file level even when the repository root is permissive.

## Decision

Use the 20-repository list as a **permissively licensed candidate pool with no explicit anti-training restriction found in the dated audit**, not as proof of explicit AI-training consent. Begin with Tier A, enforce the anti-AI veto at collection time, keep raw extracted data private, retain commit-level license and policy evidence, and publish no raw dataset or adapter until the release-specific review is complete.

This is a technical licensing-risk screen, not legal advice.
