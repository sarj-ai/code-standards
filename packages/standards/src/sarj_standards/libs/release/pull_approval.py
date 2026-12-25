from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, PositiveInt, RootModel, ValidationError


if TYPE_CHECKING:
    from collections.abc import Mapping


REVIEW_PAGE_SIZE: Final = 100
REVIEW_PROJECTION: Final = "[.[] | {state, commit_id, author: .user.login, kind: .user.type}]"
PERMISSION_PROJECTION: Final = ".permission"
_MERGING_PERMISSIONS: Final = frozenset({"admin", "write"})
_DECISIONS: Final = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


class _Review(BaseModel, frozen=True, extra="forbid"):
    state: Literal["APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING"]
    commit_id: str | None
    author: str | None
    kind: str | None


class _Reviews(RootModel[tuple[_Review, ...]], frozen=True):
    pass


class _OpenPull(BaseModel, frozen=True, extra="ignore"):
    number: PositiveInt
    mergeable: Literal["MERGEABLE", "UNKNOWN"]


def conflict_free_pull_number(pull: Mapping[str, object]) -> int | None:
    try:
        return _OpenPull.model_validate(pull).number
    except ValidationError:
        return None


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
