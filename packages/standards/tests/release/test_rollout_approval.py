import base64
from collections.abc import Mapping
from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess
from typing import TYPE_CHECKING, TypedDict, Unpack

import pytest

from sarj_standards.libs.release import rollout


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


def _open_pull(mergeable: str) -> str:
    markers = f"{rollout.pr_marker(_CONSUMER, _VERSION)}\n{rollout.desired_marker(_VERSION)}"
    return json.dumps(
        [
            {
                "number": 7,
                "mergeable": mergeable,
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
    mergeable: str
    reviews: subprocess.CompletedProcess[str]
    tree: str = _TREE
    adopted: str = "9.807.0"
    permissions: Mapping[str, str] = field(default_factory=lambda: {"reviewer": "write"})

    def run(self, command: Sequence[str], **_options: Unpack[_RunOptions]) -> subprocess.CompletedProcess[str]:
        rendered = tuple(command)
        if rendered[:3] == ("gh", "pr", "list"):
            return subprocess.CompletedProcess(rendered, 0, _open_pull(self.mergeable), "")
        if "/reviews" in rendered[2]:
            return self.reviews
        if "/collaborators/" in rendered[2]:
            login = rendered[2].removesuffix("/permission").rpartition("/")[2]
            found = self.permissions.get(login)
            return subprocess.CompletedProcess(rendered, 0 if found else 1, f"{found}\n" if found else "", "")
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


@pytest.mark.parametrize("mergeable", ["MERGEABLE", "UNKNOWN"])
def test_a_moved_base_keeps_the_pr_a_person_approved(mergeable: str) -> None:
    result = rollout.status_one(_CONSUMER, _VERSION, _GitHub(mergeable, _reviews(_review("COMMENTED"), _review())))

    assert result.state is rollout.OutcomeState.PR_OPEN


def test_a_moved_base_refreshes_any_other_pr(subtests: pytest.Subtests) -> None:
    for case, mergeable, reviews in [
        ("no-review", "MERGEABLE", _reviews()),
        ("only-a-comment", "MERGEABLE", _reviews(_review("COMMENTED"))),
        ("dismissed", "MERGEABLE", _reviews(_review("DISMISSED"))),
        ("approval-of-an-older-head", "MERGEABLE", _reviews(_review(head=_PARENT))),
        ("approved-by-a-bot", "MERGEABLE", _reviews(_review(kind="Bot"))),
        ("deleted-reviewer", "MERGEABLE", _reviews(_review(author=None, kind=None))),
        ("changes-requested-later", "MERGEABLE", _reviews(_review(), _review("CHANGES_REQUESTED"))),
        (
            "another-person-objects",
            "MERGEABLE",
            _reviews(_review("CHANGES_REQUESTED", author="other"), _review()),
        ),
        (
            "bot-objects",
            "MERGEABLE",
            _reviews(_review("CHANGES_REQUESTED", author="checker[bot]", kind="Bot"), _review()),
        ),
        ("possibly-truncated-reviews", "MERGEABLE", _reviews(*(_review() for _ in range(100)))),
        ("reviews-unreadable", "MERGEABLE", subprocess.CompletedProcess((), 1, "", "HTTP 502")),
        ("reviews-malformed", "MERGEABLE", subprocess.CompletedProcess((), 0, "not json", "")),
        ("approved-but-conflicting", "CONFLICTING", _reviews(_review())),
    ]:
        with subtests.test(case):
            result = rollout.status_one(_CONSUMER, _VERSION, _GitHub(mergeable, reviews))

            assert result.state is rollout.OutcomeState.MISSING
            assert "reconcile will refresh" in result.detail


@pytest.mark.parametrize("permission", ["admin", "write"])
def test_an_approval_counts_from_a_person_who_may_merge(permission: str) -> None:
    github = _GitHub("MERGEABLE", _reviews(_review()), permissions={"reviewer": permission})

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.PR_OPEN


@pytest.mark.parametrize("permissions", [{"reviewer": "read"}, {"reviewer": "none"}, {}])
def test_an_approval_from_a_person_who_may_not_merge_is_ignored(permissions: Mapping[str, str]) -> None:
    github = _GitHub("MERGEABLE", _reviews(_review()), permissions=permissions)

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.MISSING


def test_one_approver_who_may_merge_is_enough() -> None:
    reviews = _reviews(_review(author="outsider"), _review())
    github = _GitHub("MERGEABLE", reviews, permissions={"outsider": "read", "reviewer": "write"})

    assert rollout.status_one(_CONSUMER, _VERSION, github).state is rollout.OutcomeState.PR_OPEN


def test_the_latest_decision_of_a_person_counts() -> None:
    reviews = _reviews(_review("CHANGES_REQUESTED"), _review(), _review("COMMENTED"))

    result = rollout.status_one(_CONSUMER, _VERSION, _GitHub("MERGEABLE", reviews))

    assert result.state is rollout.OutcomeState.PR_OPEN


def test_an_approved_pr_whose_release_already_landed_is_not_pending() -> None:
    github = _GitHub("MERGEABLE", _reviews(_review()), adopted=_VERSION)

    result = rollout.status_one(_CONSUMER, _VERSION, github)

    assert result.state is rollout.OutcomeState.ALREADY_CURRENT


def test_an_approval_never_excuses_an_amended_tree() -> None:
    result = rollout.status_one(_CONSUMER, _VERSION, _GitHub("MERGEABLE", _reviews(_review()), tree="e" * 40))

    assert result.state is rollout.OutcomeState.BLOCKED
    assert "tree provenance" in result.detail
