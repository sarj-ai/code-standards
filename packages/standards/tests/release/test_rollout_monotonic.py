from __future__ import annotations

import base64
from dataclasses import replace
import json
from pathlib import Path

import pytest

from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.release import rollout

from .fakes import FakeRolloutRunner


def consumer() -> rollout.Consumer:
    return rollout.Consumer("Consumer", "example/consumer", "main", ("true",), auto_merge=True)


def pull_payload(markers: str, *, head_sha: str = "a" * 40, described_head_sha: str | None = None) -> str:
    return json.dumps(
        [
            {
                "state": "OPEN",
                "mergedAt": None,
                "url": "https://github.com/example/consumer/pull/1",
                "headRefName": "standards-rollout/current",
                "headRefOid": head_sha,
                "baseRefName": "main",
                "body": (
                    f"{rollout.pr_marker(consumer(), '8.2.1')}\n{markers}\nHead: `{described_head_sha or head_sha}`."
                ),
            }
        ]
    )


def branch_runner(version: str) -> FakeRolloutRunner:
    head_sha, parent_sha, tree_sha = "a" * 40, "b" * 40, "c" * 40
    message = rollout.managed_commit_message("8.2.1", tree_sha).replace("8.2.1", version, 1)
    return FakeRolloutRunner(
        [
            (0, f"{head_sha}\trefs/heads/standards-rollout/current"),
            (0, ""),
            (0, message),
            (0, f"{head_sha} {parent_sha}"),
            (0, tree_sha),
            (0, ""),
            (0, ""),
        ]
    )


@pytest.mark.parametrize(
    ("requested", "desired"),
    [("8.2.1", "8.2.2"), ("8.9.0", "8.10.0"), ("8.2.1rc1", "8.2.1")],
)
def test_newer_managed_pr_blocks_stale_rollout(requested: str, desired: str) -> None:
    runner = FakeRolloutRunner([(0, pull_payload(rollout.desired_marker(desired)))])

    outcome = rollout.status_one(consumer(), requested, runner)

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert "downgrade" in outcome.detail
    assert desired in outcome.detail
    assert [command[:2] for command in runner.commands] == [("gh", "pr"), ("gh", "api")]


def manifest_payload(contents: str) -> str:
    return json.dumps({"content": base64.b64encode(contents.encode()).decode()})


@pytest.mark.parametrize(
    "pull",
    [
        "[]",
        pull_payload(rollout.desired_marker("8.9.0")),
        pull_payload(rollout.desired_marker("8.10.0") + "\n" + rollout.VERIFICATION_FAILED_MARKER),
        pull_payload(rollout.desired_marker("8.12.0")),
    ],
    ids=["no-pull", "older-pull", "failed-pull", "newer-pull"],
)
@pytest.mark.parametrize("adopted", ["8.10.0", "8.11.0"])
def test_consumer_at_or_past_the_requested_release_is_left_alone(adopted: str, pull: str) -> None:
    runner = FakeRolloutRunner([(0, pull), (0, manifest_payload(f'bundle = "{adopted}"'))])

    outcome = rollout.apply_one(consumer(), "8.10.0", runner)

    assert outcome.state is rollout.OutcomeState.ALREADY_CURRENT
    assert not any(command[:3] == ("gh", "repo", "clone") for command in runner.commands)


@pytest.mark.parametrize("manifest", ['bundle = "8.9.0"', 'bundle = "unreadable"', "not toml"])
def test_consumer_behind_or_unreadable_still_needs_the_release(manifest: str) -> None:
    runner = FakeRolloutRunner([(0, "[]"), (0, manifest_payload(manifest)), (0, "[]")])

    assert rollout.status_one(consumer(), "8.10.0", runner).state is not rollout.OutcomeState.ALREADY_CURRENT


@pytest.mark.parametrize("dry_run", [False, True])
def test_newer_failed_pr_is_not_retried_or_cloned(*, dry_run: bool) -> None:
    markers = rollout.desired_marker("8.2.2") + "\n" + rollout.VERIFICATION_FAILED_MARKER
    runner = FakeRolloutRunner([(0, pull_payload(markers))])

    with pytest.raises(rollout.RolloutError, match="downgrade"):
        rollout.apply_one(consumer(), "8.2.1", runner, dry_run=dry_run)

    assert [command[:2] for command in runner.commands] == [("gh", "pr"), ("gh", "api")]


@pytest.mark.parametrize(
    "markers",
    [
        "",
        "<!-- sarj-standards-rollout:desired=invalid -->",
        "<!-- sarj-standards-rollout:desired=8.2.1garbage -->",
        "<!-- sarj-standards-rollout:desired=8.2.1",
        rollout.desired_marker("8.2.1") + "\n" + rollout.desired_marker("8.2.1"),
        rollout.desired_marker("8.2.1") + "\n" + rollout.desired_marker("8.2.2"),
        rollout.desired_marker("8.2.1") + "\n<!-- sarj-standards-rollout:desired=8.2.2",
    ],
    ids=["missing", "invalid", "invalid-pep440", "unterminated", "duplicate", "conflicting", "extra-unterminated"],
)
def test_ambiguous_or_invalid_desired_release_fails_closed(markers: str) -> None:
    runner = FakeRolloutRunner([(0, pull_payload(markers))])

    outcome = rollout.status_one(consumer(), "8.2.1", runner)

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert "desired" in outcome.detail
    assert len(runner.commands) == 1


def test_same_version_verification_failure_still_retries() -> None:
    markers = rollout.desired_marker("8.2.1") + "\n" + rollout.VERIFICATION_FAILED_MARKER
    runner = FakeRolloutRunner([(0, pull_payload(markers))])

    outcome = rollout.apply_one(consumer(), "8.2.1", runner, dry_run=True)

    assert outcome.state is rollout.OutcomeState.WOULD_CREATE


CONTROLLER_SHA = "e" * 40


def failed_verification_runner(
    *,
    live_base_sha: str,
    controller_sha: str = CONTROLLER_SHA,
    verification_marker: str = rollout.VERIFICATION_FAILED_MARKER,
    described_head_sha: str | None = None,
) -> FakeRolloutRunner:
    verified_base_sha, tree_sha = "b" * 40, "c" * 40
    markers = "\n".join(
        (
            rollout.desired_marker("8.2.1"),
            f"{rollout.CONTROLLER_MARKER_PREFIX}={controller_sha} -->",
            verification_marker,
        )
    )
    commit = json.dumps(
        {
            "parents": [{"sha": verified_base_sha}],
            "commit": {"message": rollout.managed_commit_message("8.2.1", tree_sha), "tree": {"sha": tree_sha}},
        }
    )
    return FakeRolloutRunner(
        [
            (0, pull_payload(markers, described_head_sha=described_head_sha)),
            (0, commit),
            (0, json.dumps({"object": {"type": "commit", "sha": live_base_sha}})),
        ]
    )


def test_failed_verification_on_unchanged_inputs_is_not_replanned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_SHA", CONTROLLER_SHA)
    outcome = rollout.status_one(consumer(), "8.2.1", failed_verification_runner(live_base_sha="b" * 40))

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert outcome.detail == rollout.VERIFICATION_UNCHANGED_DETAIL
    assert rollout.pending_matrix((outcome,)) == []


@pytest.mark.parametrize("verification_marker", ["", rollout.VERIFICATION_FAILED_MARKER])
def test_a_body_that_describes_an_older_head_is_replanned(
    monkeypatch: pytest.MonkeyPatch, verification_marker: str
) -> None:
    monkeypatch.setenv("GITHUB_SHA", CONTROLLER_SHA)
    runner = failed_verification_runner(
        live_base_sha="b" * 40, verification_marker=verification_marker, described_head_sha="d" * 40
    )

    outcome = rollout.status_one(consumer(), "8.2.1", runner)

    assert rollout.pending_matrix((outcome,)) == [{"name": consumer().name, "identity": consumer().identity}]


def test_failed_verification_is_replanned_after_the_consumer_base_moves(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_SHA", CONTROLLER_SHA)
    outcome = rollout.status_one(consumer(), "8.2.1", failed_verification_runner(live_base_sha="d" * 40))

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert outcome.detail == rollout.VERIFICATION_RETRY_DETAIL
    assert rollout.pending_matrix((outcome,)) == [{"name": consumer().name, "identity": consumer().identity}]


@pytest.mark.parametrize("controller", ["f" * 40, ""])
def test_failed_verification_is_replanned_when_the_controller_changes_or_is_unknown(
    monkeypatch: pytest.MonkeyPatch, controller: str
) -> None:
    monkeypatch.setenv("GITHUB_SHA", controller)

    outcome = rollout.status_one(consumer(), "8.2.1", failed_verification_runner(live_base_sha="b" * 40))

    assert outcome.detail == rollout.VERIFICATION_RETRY_DETAIL


def test_explicit_apply_still_retries_failed_verification_on_unchanged_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_SHA", CONTROLLER_SHA)
    runner = failed_verification_runner(live_base_sha="b" * 40)

    assert rollout.apply_one(consumer(), "8.2.1", runner, dry_run=True).state is rollout.OutcomeState.WOULD_CREATE


@pytest.mark.parametrize(
    ("requested", "desired"),
    [("8.2.2", "8.2.1"), ("8.10.0", "8.9.0"), ("8.2.1", "8.2.1rc1")],
)
def test_older_managed_pr_can_advance(requested: str, desired: str) -> None:
    runner = FakeRolloutRunner([(0, pull_payload(rollout.desired_marker(desired)))])

    assert rollout.status_one(consumer(), requested, runner).state is rollout.OutcomeState.MISSING


def test_newer_managed_pr_does_not_count_as_requested_release_adoption(capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRolloutRunner([(0, pull_payload(rollout.desired_marker("8.2.2")))])
    outcome = rollout.status_one(consumer(), "8.2.1", runner)

    rollout.print_outcomes("8.2.1", (outcome,))

    payload = parse_json(capsys.readouterr().out)
    assert rollout.is_object(payload)
    assert payload["adoptedCount"] == "0/1"
    assert payload["distributedCount"] == "0/1"
    assert payload["complete"] is False


@pytest.mark.parametrize(
    ("requested", "fetched"),
    [("8.2.1", "8.2.2"), ("8.9.0", "8.10.0"), ("8.2.1rc1", "8.2.1")],
)
def test_newer_fetched_managed_commit_cannot_be_reset(requested: str, fetched: str) -> None:
    runner = branch_runner(fetched)

    with pytest.raises(rollout.RolloutError, match="downgrade"):
        rollout.prepare_branch(Path("/synthetic/unused"), requested, "d" * 40, runner)

    assert not any(command[:2] == ("git", "switch") for command in runner.commands)


@pytest.mark.parametrize("fetched", ["", "8.2.1garbage", "8.2.1 extra text"])
def test_invalid_fetched_managed_version_cannot_be_reset(fetched: str) -> None:
    runner = branch_runner(fetched)

    with pytest.raises(rollout.RolloutError, match="version"):
        rollout.prepare_branch(Path("/synthetic/unused"), "8.2.1", "d" * 40, runner)

    assert not any(command[:2] == ("git", "switch") for command in runner.commands)


@pytest.mark.parametrize("fetched", ["8.2.0", "8.2.1rc1", "8.2.1"])
def test_same_or_older_managed_commit_can_be_refreshed(fetched: str) -> None:
    runner = branch_runner(fetched)
    base_sha = "d" * 40

    prepared = rollout.prepare_branch(Path("/synthetic/unused"), "8.2.1", base_sha, runner)

    assert prepared.previous_sha == "a" * 40
    assert runner.commands[-1] == ("git", "switch", "-C", "standards-rollout/current", base_sha)


def test_stale_publisher_cannot_overwrite_newer_pr_metadata() -> None:
    payload = pull_payload(rollout.desired_marker("8.2.2"), head_sha="b" * 40)
    runner = FakeRolloutRunner([(0, payload), (0, ""), (0, payload)])

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- isolate the transport boundary
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
    )

    assert outcome.state not in {rollout.OutcomeState.PR_OPEN, rollout.OutcomeState.MERGED}
    assert not any(command[:3] in {("gh", "pr", "edit"), ("gh", "pr", "merge")} for command in runner.commands)


@pytest.mark.parametrize(
    "markers",
    [
        rollout.desired_marker("8.2.2"),
        rollout.desired_marker("8.2.1") + "\n" + rollout.desired_marker("8.2.2"),
        "<!-- sarj-standards-rollout:desired=invalid -->",
    ],
    ids=["newer", "conflicting", "invalid"],
)
def test_same_head_publisher_preserves_newer_or_ambiguous_target(markers: str) -> None:
    payload = pull_payload(markers)
    runner = FakeRolloutRunner([(0, payload), (0, ""), (0, payload)])

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- isolate the transport boundary
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
    )

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert len(runner.commands) == 1


def test_same_head_publisher_preserves_unowned_pr_metadata() -> None:
    payload = pull_payload(rollout.desired_marker("8.2.1")).replace(rollout.pr_marker(consumer(), "8.2.1"), "")
    runner = FakeRolloutRunner([(0, payload), (0, ""), (0, payload)])

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- isolate the transport boundary
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
    )

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert len(runner.commands) == 1


@pytest.mark.parametrize("previous", ["8.2.0", "8.2.1"])
@pytest.mark.parametrize("verify", [("true",), ()], ids=["configured-verification", "no-verification-command"])
def test_publisher_can_advance_or_refresh_owned_pr_metadata(previous: str, verify: tuple[str, ...]) -> None:
    base_sha, tree_sha = "b" * 40, "c" * 40
    commit = json.dumps(
        {
            "parents": [{"sha": base_sha}],
            "commit": {
                "message": rollout.managed_commit_message("8.2.1", tree_sha),
                "tree": {"sha": tree_sha},
            },
        }
    )
    runner = FakeRolloutRunner(
        [
            (0, pull_payload(rollout.desired_marker(previous))),
            (0, ""),
            (0, pull_payload(rollout.desired_marker("8.2.1"))),
            (0, commit),
            (0, json.dumps({"object": {"type": "commit", "sha": base_sha}})),
        ]
    )

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- isolate the transport boundary
        replace(consumer(), verify=verify),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
    )

    assert outcome.state is rollout.OutcomeState.PR_OPEN
    edit = next(command for command in runner.commands if command[:3] == ("gh", "pr", "edit"))
    assert edit[edit.index("--title") + 1] == "chore(standards): adopt 8.2.1 [NO-TICKET]"
    body = edit[edit.index("--body") + 1]
    assert rollout.pr_marker(consumer(), "8.2.1") in body
    assert rollout.desired_marker("8.2.1") in body
    for section in (
        "Summary",
        "What & why",
        "Scope accounting",
        "One-way or two-way door",
        "QA impact / blast radius",
        "Test evidence",
        "Merge Risk",
    ):
        assert f"## {section}\n\n" in body
    assert f"Head: `{'a' * 40}`" in body
    assert f"[2 paths](https://github.com/example/consumer/commit/{'a' * 40})" in body
    assert "CI, approvals and product QA remain." in body
    if verify:
        assert "Selected checks passed for tree/base." in body
        assert "Verification: decent 👀" in body
    else:
        assert "No local checks configured." in body
        assert "Verification: poor ⚠️" in body
        assert "Selected checks passed" not in body


@pytest.mark.parametrize(
    "failure", ["Standards doctor failed", "consumer bootstrap failed", "consumer verification failed"]
)
def test_failed_verification_pr_records_the_controller_revision(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    monkeypatch.setenv("GITHUB_SHA", CONTROLLER_SHA)
    base_sha, tree_sha = "b" * 40, "c" * 40
    commit = json.dumps(
        {
            "parents": [{"sha": base_sha}],
            "commit": {"message": rollout.managed_commit_message("8.2.1", tree_sha), "tree": {"sha": tree_sha}},
        }
    )
    owned = pull_payload(rollout.desired_marker("8.2.1"))
    runner = FakeRolloutRunner(
        [(0, owned), (0, ""), (0, owned), (0, commit), (0, json.dumps({"object": {"type": "commit", "sha": base_sha}}))]
    )

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- isolate the transport boundary
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure=failure,
    )

    assert outcome.state is rollout.OutcomeState.BLOCKED
    edit = next(command for command in runner.commands if command[:3] == ("gh", "pr", "edit"))
    body = edit[edit.index("--body") + 1]
    assert f"{rollout.CONTROLLER_MARKER_PREFIX}={CONTROLLER_SHA} -->" in body
    assert rollout.VERIFICATION_FAILED_MARKER in body
    assert f"```text\n{failure}\n```" in body
    assert "Checks blocked; later checks may be unrun." in body
    assert "verification completed" not in body
    assert not any(command[:3] == ("gh", "pr", "merge") for command in runner.commands)


@pytest.mark.parametrize("stage", ["before-edit", "after-edit", "empty-read"])
def test_publisher_waits_for_verified_push_without_repeating_verification(stage: str) -> None:
    fresh = pull_payload(rollout.desired_marker("8.2.1"))
    stale = pull_payload(rollout.desired_marker("8.2.0"), head_sha="d" * 40)
    commit = json.dumps(
        {
            "parents": [{"sha": "b" * 40}],
            "commit": {
                "message": rollout.managed_commit_message("8.2.1", "c" * 40),
                "tree": {"sha": "c" * 40},
            },
        }
    )
    responses = [(0, fresh)]
    if stage == "before-edit":
        responses = [(0, stale), (0, fresh)]
    elif stage == "empty-read":
        responses = [(0, stale), (0, "[]"), (0, fresh)]
    responses += [(0, ""), (0, fresh)]
    if stage == "after-edit":
        responses[-1:] = [(0, stale), (0, fresh)]
    responses += [(0, commit), (0, json.dumps({"object": {"type": "commit", "sha": "b" * 40}}))]
    runner = FakeRolloutRunner(responses)
    waits: list[float] = []

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- test the publication transport boundary
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
        sleep=waits.append,
    )

    assert outcome.state is rollout.OutcomeState.PR_OPEN
    assert waits == ([1.0, 1.0] if stage == "empty-read" else [1.0])
    assert sum(command[:3] == ("gh", "pr", "edit") for command in runner.commands) == 1
    merge = next(command for command in runner.commands if command[:3] == ("gh", "pr", "merge"))
    assert merge[merge.index("--match-head-commit") + 1] == "a" * 40
    assert all(command[0] == "gh" for command in runner.commands)


@pytest.mark.parametrize("disappears", [False, True])
def test_unresolved_push_visibility_is_bounded_and_never_creates_or_edits(*, disappears: bool) -> None:
    stale = pull_payload(rollout.desired_marker("8.2.1"), head_sha="d" * 40)
    runner = FakeRolloutRunner([(0, stale), *[(0, "[]" if disappears else stale)] * 5])
    waits: list[float] = []

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- test failure at the publication boundary
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
        sleep=waits.append,
    )

    assert outcome.state is rollout.OutcomeState.MISSING
    assert waits == [1.0] * 5
    assert len(runner.commands) == 6
    assert all(command[:3] == ("gh", "pr", "list") for command in runner.commands)


@pytest.mark.parametrize("changed", ["ownership", "newer-target"])
def test_push_visibility_wait_preserves_concurrent_pr_changes(changed: str) -> None:
    stale = pull_payload(rollout.desired_marker("8.2.1"), head_sha="d" * 40)
    observed = pull_payload(rollout.desired_marker("8.2.2" if changed == "newer-target" else "8.2.1"))
    if changed == "ownership":
        observed = observed.replace(rollout.pr_marker(consumer(), "8.2.1"), "")
    runner = FakeRolloutRunner([(0, stale), (0, observed)])
    waits: list[float] = []

    outcome = rollout._publish_rollout_pull(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- test a competing update during transport delay
        consumer(),
        "8.2.1",
        runner,
        "standards-rollout/current",
        pushed_head_sha="a" * 40,
        branch_paths=("pyproject.toml", ".sarj-standards.toml"),
        verification_failure="",
        sleep=waits.append,
    )

    assert outcome.state is rollout.OutcomeState.BLOCKED
    assert waits == [1.0]
    assert all(command[:3] == ("gh", "pr", "list") for command in runner.commands)
