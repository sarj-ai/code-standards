from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, PositiveInt, RootModel, ValidationError


if TYPE_CHECKING:
    from collections.abc import Mapping


REVIEW_PAGE_SIZE: Final = 100
REVIEW_PROJECTION: Final = (
    "[.[] | {state, commit_id, author: .user.login, kind: .user.type, association: .author_association}]"
)
_MEMBERS: Final = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_DECISIONS: Final = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


class _Review(BaseModel, frozen=True, extra="forbid"):
    state: Literal["APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING"]
    commit_id: str | None
    author: str | None
    kind: str | None
    association: str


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


def approved_by_a_member(reviews: str, *, head_sha: str) -> bool:
    try:
        parsed = _Reviews.model_validate_json(reviews).root
    except ValidationError:
        return False
    if len(parsed) >= REVIEW_PAGE_SIZE:
        return False
    latest = {
        review.author: review
        for review in parsed
        if review.kind == "User" and review.association in _MEMBERS and review.state in _DECISIONS
    }
    decisions = latest.values()
    return any(review.state == "APPROVED" and review.commit_id == head_sha for review in decisions) and all(
        review.state != "CHANGES_REQUESTED" for review in decisions
    )
