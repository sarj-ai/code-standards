import base64
from collections.abc import Mapping
from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess
from typing import TYPE_CHECKING, TypedDict, Unpack

import pytest

from sarj_standards.libs.release import pull_approval, rollout


if TYPE_CHECKING:
    from collections.abc import Sequence


_VERSION = "9.899.0"
_PARENT = "a" * 40
_HEAD = "b" * 40
_LIVE = "c" * 40
_TREE = "d" * 40
_CONSUMER = rollout.Consumer("Example", "example/consumer", "main", ("true",))


class _RunOptions(TypedDict, total=False):
    cwd: Path | None
    check: bool
    env: Mapping[str, str] | None


def _review(
    state: str = "APPROVED",
    *,
    head: str | None = _HEAD,
    author: str | None = "reviewer",
    kind: str | None = "User",
) -> dict[str, str | None]:
    return {"state": state, "commit_id": head, "author": author, "kind": kind}


def _permission(name: str, *, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess((), returncode, f"{name}\n", "")


def _open_pull() -> str:
    markers = f"{rollout.pr_marker(_CONSUMER, _VERSION)}\n{rollout.desired_marker(_VERSION)}"
    return json.dumps(
        [
            {
                "number": 7,
                "state": "OPEN",
                "mergedAt": None,
                "url": "https://github.com/example/consumer/pull/7",
                "headRefName": rollout.rollout_branch(_VERSION),
                "baseRefName": "main",
                "headRefOid": _HEAD,
                "isCrossRepository": False,
                "headRepository": {"name": "consumer"},
                "headRepositoryOwner": {"login": "example"},
                "body": f"{markers}\nHead: `{_HEAD}`.",
            }
        ]
    )


@dataclass(frozen=True)
class _GitHub:
    merge_state: str
    reviews: subprocess.CompletedProcess[str]
    tree: str = _TREE
    adopted: str = "9.807.0"
    permissions: Mapping[str, subprocess.CompletedProcess[str]] = field(
        default_factory=lambda: {"reviewer": _permission("write")}
    )

    def run(self, command: Sequence[str], **_options: Unpack[_RunOptions]) -> subprocess.CompletedProcess[str]:
        rendered = tuple(command)
        if rendered[:3] == ("gh", "pr", "list"):
            assert "number" in rendered[rendered.index("--json") + 1].split(",")
            return subprocess.CompletedProcess(rendered, 0, _open_pull(), "")
        if rendered[2] == "repos/example/consumer/pulls/7":
            assert rendered[3:] == ("--jq", ".mergeable_state")
            return subprocess.CompletedProcess(rendered, 0 if self.merge_state else 1, self.merge_state, "")
        if "/reviews" in rendered[2]:
            assert rendered[2:] == (
                "repos/example/consumer/pulls/7/reviews?per_page=100",
                "--jq",
                "[.[] | {state, commit_id, author: .user.login, kind: .user.type}]",
            )
            return self.reviews
        if "/collaborators/" in rendered[2]:
            assert rendered[3:] == ("--jq", ".permission")
            login = rendered[2].removeprefix("repos/example/consumer/collaborators/").removesuffix("/permission")
            return self.permissions.get(login, subprocess.CompletedProcess(rendered, 1, "", "HTTP 404"))
        if "/commits/" in rendered[2]:
            commit = {"message": rollout.managed_commit_message(_VERSION, _TREE), "tree": {"sha": self.tree}}
            return subprocess.CompletedProcess(
                rendered, 0, json.dumps({"parents": [{"sha": _PARENT}], "commit": commit}), ""
            )
        if "/contents/" in " ".join(rendered):
            manifest = base64.b64encode(f'bundle = "{self.adopted}"\n'.encode()).decode()
            return subprocess.CompletedProcess(rendered, 0, json.dumps({"content": manifest}), "")
        live = {"object": {"type": "commit", "sha": _LIVE}}
        return subprocess.CompletedProcess(rendered, 0, json.dumps(live), "")


def _reviews(*reviews: dict[str, str | None]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess((), 0, json.dumps(reviews), "")


@pytest.mark.parametrize("merge_state", ["clean", "blocked", "unstable"])
def test_a_moved_base_keeps_the_pr_a_person_approved(merge_state: str) -> None:
    result = rollout.status_one(_CONSUMER, _VERSION, _GitHub(merge_state, _reviews(_review("COMMENTED"), _review())))

    assert result.state is rollout.OutcomeState.PR_OPEN


def test_a_moved_base_refreshes_any_other_pr(subtests: pytest.Subtests) -> None:
    for case, merge_state, reviews in [
        ("no-review", "clean", _reviews()),
        ("only-a-comment", "clean", _reviews(_review("COMMENTED"))),
        ("dismissed", "clean", _reviews(_review("DISMISSED"))),
        ("approval-of-an-older-head", "clean", _reviews(_review(head=_PARENT))),
        ("approved-by-a-bot", "clean", _reviews(_review(kind="Bot"))),
        ("deleted-reviewer", "clean", _reviews(_review(author=None, kind=None))),
        ("changes-requested-later", "clean", _reviews(_review(), _review("CHANGES_REQUESTED"))),
        (
            "another-person-objects",
            "clean",
            _reviews(_review("CHANGES_REQUESTED", author="other"), _review()),
        ),
        (
            "bot-objects",
            "clean",
            _reviews(_review("CHANGES_REQUESTED", author="checker[bot]", kind="Bot"), _review()),
        ),
        ("possibly-truncated-reviews", "clean", _reviews(*(_review() for _ in range(100)))),
        ("reviews-unreadable", "clean", subprocess.CompletedProcess((), 1, json.dumps([_review()]), "HTTP 502")),
        ("reviews-malformed", "clean", subprocess.CompletedProcess((), 0, "not json", "")),
        ("approved-but-behind-a-strict-base", "behind", _reviews(_review())),
        ("merge-state-unreadable", "", _reviews(_review())),
        ("approved-but-conflicting", "dirty", _reviews(_review())),
    ]:
        with subtests.test(case):
            result = rollout.status_one(_CONSUMER, _VERSION, _GitHub(merge_state, reviews))

            assert result.state is rollout.OutcomeState.MISSING
            assert "reconcile will refresh" in result.detail


@pytest.mark.parametrize("permission", ["admin", "write"])
def test_an_approval_counts_from_a_person_who_may_merge(permission: str) -> None:
    github = _GitHub("clean", _reviews(_review()), permissions={"reviewer": _permission(permission)})

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.PR_OPEN


@pytest.mark.parametrize(
    "permissions",
    [
        {"reviewer": _permission("read")},
        {"reviewer": _permission("none")},
        {"reviewer": _permission("write", returncode=1)},
        {},
    ],
)
def test_an_approval_from_a_person_who_may_not_merge_is_ignored(
    permissions: Mapping[str, subprocess.CompletedProcess[str]],
) -> None:
    github = _GitHub("clean", _reviews(_review()), permissions=permissions)

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.MISSING


def test_one_approver_who_may_merge_is_enough() -> None:
    reviews = _reviews(_review(author="outsider"), _review())
    github = _GitHub("clean", reviews, permissions={"outsider": _permission("read"), "reviewer": _permission("write")})

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.PR_OPEN


def test_the_latest_decision_of_a_person_counts() -> None:
    reviews = _reviews(_review("CHANGES_REQUESTED"), _review(), _review("COMMENTED"))

    result = rollout.status_one(_CONSUMER, _VERSION, _GitHub("clean", reviews))

    assert result.state is rollout.OutcomeState.PR_OPEN


def test_an_approved_pr_whose_release_already_landed_is_not_pending() -> None:
    github = _GitHub("clean", _reviews(_review()), adopted=_VERSION)

    result = rollout.status_one(_CONSUMER, _VERSION, github)

    assert result.state is rollout.OutcomeState.ALREADY_CURRENT


def test_an_approval_never_excuses_an_amended_tree() -> None:
    result = rollout.status_one(_CONSUMER, _VERSION, _GitHub("clean", _reviews(_review()), tree="e" * 40))

    assert result.state is rollout.OutcomeState.BLOCKED
    assert "tree provenance" in result.detail


def test_the_plan_starts_no_job_for_a_kept_pr() -> None:
    kept = rollout.status_one(_CONSUMER, _VERSION, _GitHub("clean", _reviews(_review())))
    unapproved = rollout.status_one(_CONSUMER, _VERSION, _GitHub("clean", _reviews()))

    assert kept.state is rollout.OutcomeState.PR_OPEN
    assert rollout.pending_matrix((kept,)) == []
    assert [job["identity"] for job in rollout.pending_matrix((unapproved,))] == [_CONSUMER.identity]


def test_a_login_cannot_change_the_permission_lookup() -> None:
    github = _GitHub("clean", _reviews(_review(author="a/b?c")), permissions={"a%2Fb%3Fc": _permission("write")})

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.PR_OPEN


@pytest.mark.parametrize(
    ("answers", "settled", "waits"),
    [
        (["clean"], "clean", 0),
        (["unknown", "unknown", "behind"], "behind", 2),
        (["unknown", "unknown", "unknown", "unknown"], "unknown", 3),
    ],
)
def test_a_merge_state_github_still_computes_is_read_again(answers: list[str], settled: str, waits: int) -> None:
    remaining = iter(answers)
    waited: list[float] = []

    assert pull_approval.settled_merge_state(lambda: f"{next(remaining)}\n", wait=waited.append) == settled
    assert waited == [5.0] * waits
    assert pull_approval.can_merge_without_a_new_base(settled) is (settled == "clean")
