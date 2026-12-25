from datetime import timedelta
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, RootModel, ValidationError


if TYPE_CHECKING:
    from collections.abc import Callable


REVIEW_PAGE_SIZE: Final = 100
REVIEW_PROJECTION: Final = "[.[] | {state, commit_id, author: .user.login, kind: .user.type}]"
PERMISSION_PROJECTION: Final = ".permission"
MERGE_STATE_PROJECTION: Final = ".mergeable_state"
_MERGE_STATE_READS: Final = 4
_MERGE_STATE_DELAY: Final = timedelta(seconds=5)
_MERGE_STATES_ON_AN_OLD_BASE: Final = frozenset({"blocked", "clean", "has_hooks", "unstable"})
_MERGING_PERMISSIONS: Final = frozenset({"admin", "write"})
_DECISIONS: Final = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


class _Review(BaseModel, frozen=True, extra="forbid"):
    state: Literal["APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING"]
    commit_id: str | None
    author: str | None
    kind: str | None


class _Reviews(RootModel[tuple[_Review, ...]], frozen=True):
    pass


def settled_merge_state(read: Callable[[], str], *, wait: Callable[[float], None]) -> str:
    merge_state = read().strip()
    for _ in range(_MERGE_STATE_READS - 1):
        if merge_state != "unknown":
            break
        wait(_MERGE_STATE_DELAY.total_seconds())
        merge_state = read().strip()
    return merge_state


def can_merge_without_a_new_base(merge_state: str) -> bool:
    return merge_state in _MERGE_STATES_ON_AN_OLD_BASE


def unopposed_approvers(reviews: str, *, head_sha: str) -> tuple[str, ...]:
    try:
        parsed = _Reviews.model_validate_json(reviews).root
    except ValidationError:
        return ()
    if len(parsed) >= REVIEW_PAGE_SIZE:
        return ()
    latest = {review.author: review for review in parsed if review.state in _DECISIONS}
    if any(review.state == "CHANGES_REQUESTED" for review in latest.values()):
        return ()
    return tuple(
        author
        for author, review in latest.items()
        if author is not None and review.kind == "User" and review.state == "APPROVED" and review.commit_id == head_sha
    )


def may_merge(permission: str) -> bool:
    return permission.strip() in _MERGING_PERMISSIONS
