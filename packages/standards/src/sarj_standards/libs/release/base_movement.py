from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Final, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from sarj_standards.libs.result import Failure, Result, Success


if TYPE_CHECKING:
    from collections.abc import Collection


COMPARE_FILE_LIMIT: Final = 300
COMPARE_PROJECTION: Final = "{status, files: [.files[] | {filename, previous_filename}]}"
_UPGRADE_DIRECTORIES: Final = (".github/", ".repo-standards/")

type _RepositoryPath = Annotated[str, StringConstraints(min_length=1)]


class _ChangedFile(BaseModel, frozen=True, extra="ignore"):
    filename: _RepositoryPath
    previous_filename: _RepositoryPath | None = None


class _ForwardComparison(BaseModel, frozen=True, extra="ignore"):
    status: Literal["ahead"]
    files: Annotated[tuple[_ChangedFile, ...], Field(max_length=COMPARE_FILE_LIMIT - 1)]


def forward_changed_paths(comparison: str) -> Result[frozenset[str], str]:
    try:
        parsed = _ForwardComparison.model_validate_json(comparison)
    except ValidationError:
        return Failure("consumer base movement is not a completely listed fast-forward")
    return Success(
        frozenset(path for file in parsed.files for path in (file.filename, file.previous_filename) if path is not None)
    )


def paths_requiring_restart(
    moved: Collection[str], *, upgrade_paths: Collection[str], upgrade_names: Collection[str]
) -> tuple[str, ...]:
    return tuple(
        sorted(
            path
            for path in moved
            if path in upgrade_paths
            or PurePosixPath(path).name in upgrade_names
            or path.startswith(_UPGRADE_DIRECTORIES)
            or "baseline" in path.lower()
        )
    )
