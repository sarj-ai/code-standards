from pathlib import Path
from textwrap import indent

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_token_opens_pull_request import WorkflowTokenOpensPullRequest
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path(".github/workflows/update.yml")
_TOKEN = "${{ github.token }}"
_BOT = "${{ steps.bot.outputs.token }}"
_CREATE = "gh pr create --fill"
_BRANCH = 'gh api --method POST "repos/$REPO/git/refs" -f ref="refs/heads/$NAME" -f sha="$SHA"'


def _count(steps: str, *, head: str = "", job: str = "", path: Path = _PATH) -> int:
    source = f"on: push\n{head}jobs:\n  update:\n{indent(job, '    ')}    steps:\n{indent(steps, '      ')}"
    return len(WorkflowTokenOpensPullRequest().check(path, source))


def _run(script: str, **environment: str) -> str:
    values = "".join(f"    {name}: {value}\n" for name, value in environment.items()) or "    CI: 1\n"
    return f"- env:\n{values}  run: |\n{indent(script, '    ')}\n"


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-token-opens-pull-request"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "steps",
    [
        _run(_CREATE, GH_TOKEN=_TOKEN),
        _run(_CREATE, GITHUB_TOKEN="${{ secrets.GITHUB_TOKEN }}"),
        _run(_CREATE, GH_TOKEN="${{ secrets.github_token }}"),
        _run(f"url=$({_CREATE})", GH_TOKEN=_TOKEN),
        _run(f"if ! {_CREATE}; then\n  exit 1\nfi", GH_TOKEN=_TOKEN),
        _run("gh pr list ||\n  gh pr create \\\n    --fill", GH_TOKEN=_TOKEN),
        _run(f'GH_TOKEN="$OWN" {_CREATE}', GH_TOKEN=_BOT, OWN=_TOKEN),
        _run(f"export GH_TOKEN=${{OWN:?}}\n{_CREATE}", OWN=_TOKEN),
        _run(f"GH_TOKEN={_TOKEN} {_CREATE}"),
        _run('gh api -X POST "repos/$REPO/pulls" -f head=update', GH_TOKEN=_TOKEN),
        _run(f'GH_TOKEN="$OWN" {_BRANCH}\n{_CREATE}', GH_TOKEN=_BOT, OWN=_TOKEN),
        _run(f"git push origin update\n{_CREATE}", GH_TOKEN=_TOKEN),
        _run('gh api "repos/$REPO/pulls" -f head=update -f base=main', GH_TOKEN=_TOKEN),
        _run('gh api "repos/$REPO/pulls" --method "POST" --input pull.json', GH_TOKEN=_TOKEN),
        _run(f"{_CREATE}\necho 'Then run gh workflow run ci.yml'\n# gh workflow run ci.yml", GH_TOKEN=_TOKEN),
        _run(f'{_CREATE}\necho "Run \\`gh workflow run ci.yml\\`"', GH_TOKEN=_TOKEN),
        _run(_CREATE, GH_TOKEN=_TOKEN) + _run("git push origin --tags"),
        "- uses: changesets/action@v2\n",
        f"- uses: changesets/action@v2\n  with: {{ github-token: '{_TOKEN}' }}\n",
        "- uses: peter-evans/create-pull-request@v8\n",
        f"- uses: peter-evans/create-pull-request@v8\n  with: {{ token: '{_TOKEN}' }}\n",
        "- uses: googleapis/release-please-action@v4\n",
        f"- uses: changesets/action@v1\n  env: {{ GITHUB_TOKEN: '{_TOKEN}' }}\n",
        "- uses: actions/github-script@v8\n  with: { script: 'await github.rest.pulls.create(pull)' }\n",
        f"- uses: speakeasy-api/sdk-generation-action@v15\n  with: {{ mode: pr, github_access_token: '{_TOKEN}' }}\n",
    ],
)
def test_reports_a_pull_request_opened_with_the_workflow_token(steps: str) -> None:
    assert _count(steps) == 1


@pytest.mark.parametrize(
    "steps",
    [
        _run(_CREATE, GH_TOKEN=_BOT),
        _run(_CREATE, GH_TOKEN=_BOT, GITHUB_TOKEN=_TOKEN),
        _run(_CREATE, GH_TOKEN="${{ secrets.BOT_TOKEN || github.token }}"),
        _run(f'GH_TOKEN="$BOT" {_CREATE}', GH_TOKEN=_TOKEN, BOT=_BOT),
        _run(f'export GH_TOKEN="$BOT"\n{_CREATE}', GH_TOKEN=_TOKEN, BOT=_BOT),
        _run("gh pr list\ngh pr comment 1 --body ok\ngh pr view 1", GH_TOKEN=_TOKEN),
        _run(f"# {_CREATE}\necho 'Run {_CREATE}'", GH_TOKEN=_TOKEN),
        _run(f"{_CREATE} --dry-run", GH_TOKEN=_TOKEN),
        _run('gh api "repos/$REPO/pulls" --jq .[0].number', GH_TOKEN=_TOKEN),
        _run('gh api -X GET "repos/$REPO/pulls" -f state=open', GH_TOKEN=_TOKEN),
        _run(f"export GH_TOKEN=$(node mint.js repo)\n{_CREATE}", GH_TOKEN=_TOKEN),
        _run(f"GH_TOKEN=$(node mint.js repo)\n{_CREATE}", GH_TOKEN=_TOKEN),
        _run(f'if [ -n "$BOT" ]; then export GH_TOKEN="$BOT"; fi\n{_CREATE}', GH_TOKEN=_TOKEN, BOT=_BOT),
        _run(f'[ -n "$BOT" ] && export GH_TOKEN="$BOT"\n{_CREATE}', GH_TOKEN=_TOKEN, BOT=_BOT),
        _run(f'export GH_TOKEN="$BOT" # the app\n{_CREATE}', GH_TOKEN=_TOKEN, BOT=_BOT),
        _run('gh api "repos/$REPO/commits/$SHA/pulls" --jq .[].number | grep -F "$N"', GH_TOKEN=_TOKEN),
        _run(f'export GH_TOKEN="$BOT" && {_CREATE}', GH_TOKEN=_TOKEN, BOT=_BOT),
        _run(f"GH_TOKEN=$(./mint a) || exit 1\n{_CREATE}", GH_TOKEN=_TOKEN),
        _run(f'{_CREATE}\ncurl -X POST "$API/actions/workflows/ci.yml/dispatches" -d "$BODY"', GH_TOKEN=_TOKEN),
        _run(_CREATE, GH_TOKEN=_TOKEN) + "- uses: benc-uk/workflow-dispatch@v1\n",
        _run(_CREATE, GH_TOKEN=_TOKEN) + _run("git push origin update && git push --tags"),
        _run(_BRANCH, GH_TOKEN=_TOKEN),
        f"- uses: changesets/action@v2\n  with: {{ github-token: '{_BOT}' }}\n",
        (
            "- uses: speakeasy-api/sdk-generation-action@v15\n"
            f"  with: {{ mode: pr, github_access_token: '{_TOKEN}', pr_creation_pat: '{_BOT}' }}\n"
        ),
        _run(_CREATE, GH_TOKEN=_TOKEN)
        + "- uses: actions/github-script@v8\n  with: { script: 'await api.createWorkflowDispatch(run)' }\n",
        _run(
            f'GH_TOKEN="$OWN" gh api -X DELETE "repos/$REPO/git/refs/heads/old"\n{_CREATE}', GH_TOKEN=_BOT, OWN=_TOKEN
        ),
        _run(f"{_CREATE}\ngh workflow run ci.yml --ref update", GH_TOKEN=_TOKEN),
        _run(_CREATE, GH_TOKEN=_TOKEN) + _run("git commit --allow-empty -m ci\ngit push"),
        f"- uses: peter-evans/create-pull-request@v8\n  with: {{ token: '{_BOT}' }}\n",
        "- uses: peter-evans/create-pull-request@v8\n  with: { draft: always-true }\n",
        "- uses: googleapis/release-please-action@v4\n  with: { skip-github-pull-request: true }\n",
        f"- uses: changesets/action@v1\n  env: {{ GITHUB_TOKEN: '{_BOT}' }}\n",
        "- uses: actions/github-script@v8\n  with: { script: 'await github.rest.pulls.list(query)' }\n",
    ],
)
def test_accepts_a_bot_or_checks_that_start_another_way(steps: str) -> None:
    assert _count(steps) == 0


@pytest.mark.parametrize(
    ("head", "job"), [(f"env: {{ GH_TOKEN: '{_TOKEN}' }}\n", ""), ("", f"env: {{ GH_TOKEN: '{_TOKEN}' }}\n")]
)
def test_reads_the_environment_of_the_workflow_and_the_job(head: str, job: str) -> None:
    assert _count(_run(_CREATE), head=head, job=job) == 1
    assert _count(_run(_CREATE, GH_TOKEN=_BOT), head=head, job=job) == 0


@pytest.mark.parametrize(
    "call",
    [
        "bash scripts/open.sh main",
        "./scripts/open.sh",
        "scripts/open.sh",
        "bash -eu ./scripts/open.sh",
        'bash "scripts/open.sh"',
        'bash "$GITHUB_WORKSPACE/scripts/open.sh"',
        "source scripts/open.sh",
        "if ./scripts/open.sh; then echo ok; fi",
        'if [ -n "$X" ]; then bash scripts/open.sh; fi',
        "BASE=main bash scripts/open.sh",
    ],
)
def test_follows_the_token_into_a_script(tmp_path: Path, call: str) -> None:
    script = tmp_path / "scripts/open.sh"
    script.parent.mkdir()
    script.write_text(f': "${{TOKEN:?}}"\nGH_TOKEN="$TOKEN" {_CREATE}\n', encoding="utf-8")

    assert _count(_run(call, TOKEN=_TOKEN), path=tmp_path / _PATH) == 1
    assert _count(_run(call, TOKEN=_BOT, GH_TOKEN=_TOKEN), path=tmp_path / _PATH) == 0


@pytest.mark.parametrize("call", ["bash scripts/missing.sh", "bash ../scripts/open.sh"])
def test_ignores_a_script_it_cannot_read(tmp_path: Path, call: str) -> None:
    assert _count(_run(call, GH_TOKEN=_TOKEN), path=tmp_path / _PATH) == 0


@pytest.mark.parametrize("source", ["jobs: [", "[]", "jobs: []", "jobs: { update: none }", ""])
def test_ignores_files_that_are_not_workflows(source: str) -> None:
    assert WorkflowTokenOpensPullRequest().check(_PATH, source) == []


def test_ignores_other_yaml_files() -> None:
    assert _count(_run(_CREATE, GH_TOKEN=_TOKEN), path=Path("config/update.yml")) == 0
