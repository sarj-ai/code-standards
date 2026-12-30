from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.no_pull_request_voice_in_docs import NoPullRequestVoiceInDocs
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_BAD = "Metrics are out of scope for this PR.\n"


def _lines(source: str, path: str | Path = "docs/reports.md") -> list[int]:
    return [finding.line for finding in NoPullRequestVoiceInDocs().check(Path(path), source)]


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:no-pull-request-voice-in-docs"))
    verify_examples(selected_rule.spec.examples, selected_rule.analyze)


def test_message_quotes_the_phrase_and_says_what_to_write() -> None:
    [finding] = NoPullRequestVoiceInDocs().check(Path("README.md"), "Nothing is applied by this\npull request yet.\n")
    assert finding.line == 1
    assert finding.message == (
        '"this pull request" means nothing after the merge. State the current behavior in the present tense, and '
        "delete what only the reviewer needed."
    )


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        (_BAD, [1]),
        ("These are future steps, not actions performed by this pull request.\n", [1]),
        ("This merge request creates no compute resource.\n", [1]),
        ("## What this PR and build do\n", [1]),
        ("- Kept as is (THIS PR)\n", [1]),
        ("PR/deployment preparation goes on.\n\n## What this PR does\n", [3]),
        ("No state has been applied\nby this PR; inspect the state.\n", [2]),
        ("This PR adds one job. This PR adds one alert.\n", [1]),
        ("Not in this PR.\n\nAlso not in this PR.\n", [1, 3]),
        ("Serving PR #499 is merged.\n\nNo resource is created by this PR.\n", [3]),
        ("See [the fix](https://github.com/a/b/pull/2).\n\nNo resource is created by this PR.\n", [3]),
        ("No job is added by this PR; the next PR adds it.\n", [1]),
        ("This change is prepared for review only.\n", [1]),
        ("Checks remain. This change is not deployed.\n", [1]),
        ("Checks remain; this change is not yet merged\n", [1]),
        ("The policies stay. This change\nprepares a reviewable PR.\n", [1]),
    ],
)
def test_reports_a_document_that_speaks_as_its_pull_request(source: str, lines: list[int]) -> None:
    assert _lines(source) == lines


@pytest.mark.parametrize(
    "source",
    [
        "Before making this change, run the tests.\n",
        "Set the minimum and apply. This change does not restart running instances.\n",
        "A customer can move an order. This change adds a delivery fee.\n",
        "Amounts are strings. This change introduces one new error.\n",
        "Move the record. This change is not released to caches until the old TTL ends.\n",
        "Rename the key. This change prepares the table for the import.\n",
        "If this PR adds a table, link the migration.\n",
        "Does this pull request change the schema?\n",
        "The owner must approve this pull request.\n",
        "Merge this PR and watch the deployment.\n",
        "Use this PR template.\n",
        "The charter is in this pull request: read it first.\n",
        "The charter is in this PR #12.\n",
        "The charter is in this PR (https://example.com/1).\n",
        "Open a pull request with your name. This PR copies the template.\n",
        "Open a PR.\n\n## Next\n\nThis PR copies the template.\n",
        "Vercel builds every pull request.\n\nOpen the preview for this pull request.\n",
        "The workflow opens a release pull request. After this pull request is merged, the tag is created.\n",
        "Create a new pull\nrequest. When this pull request is merged, CI publishes.\n",
        "GitLab builds one merge request. The URL of this merge request is in the log.\n",
        "If this change is not deployed, roll back.\n",
        "Large PRs are slow to review.\n\nNobody reads this PR.\n",
        "PR #12 replaced the parser: this PR also removed the cache.\n",
        "https://github.com/a/b/pull/12 replaced the parser, and this PR removed the cache.\n",
        f"```\n{_BAD}```\n",
        "The label `this PR` is generated.\n",
        'Comments such as "this PR" belong elsewhere.\n',
        "Comments such as “this PR” belong elsewhere.\n",
        f"> {_BAD}",
        f"<!--\n{_BAD}-->\n",
        "The jobs export no metrics. <!-- out of scope for this PR -->\n",
        "The bot answers:\n\n- *This PR has no preview.*\n- ***This PR is ready.***\n",
        "See [this PR](https://example.com/1) and [this PR][ref].\n",
        "See [the notes](<https://example.com/this PR>).\n",
        "The jobs export no metrics.\n",
        "This printer has no queue.\n",
    ],
)
def test_accepts_instructions_references_and_quotations(source: str) -> None:
    assert _lines(source) == []


@pytest.mark.parametrize(
    "path",
    [
        "CHANGELOG.md",
        "docs/changelog/v1.md",
        "docs/release-notes.md",
        "docs/releases/2.4.md",
        "docs/upgrading/v2.md",
        "UPDATING.md",
        "2026-05-08.md",
        "docs/meeting-notes/may.md",
        "docs/weekly-notes.md",
        "docs/archive/plan.md",
        "docs/blog/launch.md",
        ".github/pull_request_template.md",
        ".claude/rules/style.md",
        "CONTRIBUTING.md",
        "docs/contributing/tests.md",
        "review/rules/tests.md",
        "AGENTS.md",
        "CLAUDE.md",
        "plugins/review/SKILL.md",
        "plugins/skills/review/format.md",
        "plugins/commands/ship.md",
        "prompts/reviewer.md",
        "docs/adr/0001-queue.md",
        "docs/adr-001.md",
        "docs/decisions/0007-queue.md",
        "docs/decision-records/0007-queue.md",
        "keps/1-queue.md",
        "docs/sip/queue.md",
        "docs/specs/queue.md",
        "docs/queue-spec.md",
        "RELEASE_CHECKLIST.md",
        "factory-skills/review/format.md",
        "docs/pull_request_template.md",
        "docs/rfcs/queue.md",
        "rfc/queue.md",
        "rfd/0143-queue.md",
        "docs/rfds/queue.md",
        "docs/queue_rfc.md",
        "docs/proposals/queue.md",
        "eval/experiments/one.md",
        "tests/testdata/comment.md",
        "docs/reports.txt",
    ],
)
def test_out_of_scope_paths(path: str) -> None:
    assert _lines(_BAD, path) == []


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "docs/a.mdx",
        "image/release/voice/README.md",
        "docs/releases.d/a.md",
        "docs/upgrade-node-pools.md",
        "docs/quadrant.md",
        "docs/rfdetr/queue.md",
        "docs/decisions.md",
    ],
)
def test_maintained_paths(path: str) -> None:
    assert _lines(_BAD, path) == [1]


def test_directories_above_the_repository_do_not_count(tmp_path: Path) -> None:
    repository = tmp_path / ".claude/worktrees/reports"
    (repository / ".git").mkdir(parents=True)
    assert _lines(_BAD, repository / "docs/reports.md") == [1]
    assert _lines(_BAD, repository / "proposals/reports.md") == []
