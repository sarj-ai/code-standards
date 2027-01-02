# Standards routing

Before editing a rule, state `Routing: <repository>, because <required evidence>` in your
reply, not in the pull request or a commit: it says nothing about the change.

- Use `sarj-ai/repo-standards` when a finding depends on the exact tracked Git tree: a
  filename's existence or placement, repository topology or migrations, pull-request size,
  ownership, delivery/GitHub state, or a repository-wide API/document set.
- Use `sarj-ai/code-standards` when a finding depends on source or configuration semantics in
  Python, TypeScript, SQL, Terraform/HCL, Markdown, YAML, JSON, or shell, or changes lint
  engines, presets, baselines, adoption, release, or fleet rollout.
- A path may select a semantic parser. If the path or basename alone is sufficient to emit the
  finding, the rule belongs in `repo-standards`.

Examples: banning a tracked verifier filename belongs in `repo-standards`; rejecting a
Terraform expression that derives access from `var.environment` belongs here.

For rule work, follow `plugins/sarj-skills/skills/lint-rule-generator/SKILL.md`. Run
the focused tests for the change before review; CI owns the full suites:
`make test-rule RULE=SARJ789` (code or name) runs one rule's tests in seconds (`CONTRACTS=1`
adds the cross-cutting contracts), and `make calibrate-rule RULE=SARJ789 PLATFORM=../platform`
compares findings with cached results from `BASE`. To rewrite or
speed up a TypeScript rule without changing its findings, copy the old build from
`packages/typescript/dist` to `packages/typescript/build/old-dist` (it needs the package's
`node_modules`), run `make typescript-build`, then
`SARJ_REPOS=<folder with the checkouts> node packages/typescript/scripts/oxlint/compare.ts --rules <name> --original packages/typescript/build/old-dist/index.js`.
`make verify`
and `Native make verify` are optional diagnostics, not merge gates.

Baseline fingerprints hash the finding message. When you reword a released message, add the
old text to `_FORMER_MESSAGES` in `libs/linting/analysis.py`, or consumers' baselined rows stop
matching and their upgrade fails.

Do not edit release versions, sibling pins, the bundle, the baseline's `bundleVersion`
or other version-derived files in a feature PR; `release-ready` fails one that does. Leave the
baseline's `catalogDigest` to the stamp too: no check here compares it.
The `release-stamp` workflow assigns
versions on main: it bumps each target changed since its tag, opens one stamp PR,
waits for its complete CI and merges it; `release` then publishes. To merge a
feature PR, squash-merge with `--admin` once the required checks pass; rebase only
for conflicts. The PR's text becomes the commit message. Bring it up to date first, then
merge with `--body-file "$TMPDIR/message"`:
`gh pr view N --json author,body,commits | code-standards squash-message > "$TMPDIR/message"`.
If it refuses, the pull request doesn't say what changed: write that first. Release refuses a main revision whose CI failed, so fix a red main
forward. If the workflow cannot stamp, it keeps the "Release stamp is waiting for a manual run"
issue open: run `bash .github/scripts/release-stamp-local.sh`, which stamps current main,
opens the `release/stamp` PR and merges it once its required checks pass.

Never retarget an immutable package tag. A target whose files changed after its
tag simply awaits the next stamp; it does not block other packages. To verify
the exact main checks, publication, and tags, run `make release-status COMMIT=<sha>`.
Use the rollout controller after publication and leave consumer approvals intact.
