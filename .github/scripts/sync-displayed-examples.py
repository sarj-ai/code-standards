#!/usr/bin/env python3
from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Annotated, ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sarj_standards.libs.release.process import ProcessFailureError, run_process


if TYPE_CHECKING:
    from collections.abc import Sequence


__run_by__ = "lefthook.yml"

_CATALOG = "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json"
_CLI = "packages/standards/src/sarj_standards/configs/cli-reference.v1.json"
_DISPLAYED = "apps/docs/src/generated/formatted-code.v1.json"
_FILES = (_CATALOG, _CLI, _DISPLAYED)
_CLI_KEYS = (
    *("schemaVersion", "program", "epilog", "globalOptions", "kind", "names", "metavar", "name", "path", "usage"),
    *("summary", "choices", "required", "repeatable", "options", "commands", "launcher", "install", "runLatest"),
)
_NPM = ("npm", "--prefix", "apps/docs")
_GENERATOR = ("apps/docs/scripts", "apps/docs/src/lib", "apps/docs/package.json", "apps/docs/package-lock.json")
_INDEX_OF_A_COMMIT_THAT_NAMES_PATHS = "next-index-"
_CHANGES_HIDDEN_BY_LEFTHOOK = "lefthook-unstaged*.patch"


class _DisplayedRule(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    source_sha256: Annotated[str, Field(alias="sourceSha256")]


class _Projection(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    cli_sha256: Annotated[str, Field(alias="cliSha256")]
    rules: Mapping[str, _DisplayedRule]


def main() -> int:
    if _staged_files_agree():
        return 0
    sys.stderr.write(f"{_DISPLAYED} is older than the staged rule catalog or CLI reference; regenerating it.\n")
    if not Path("apps/docs/node_modules/prettier").is_dir():
        run_process((*_NPM, "ci", "--ignore-scripts", "--no-audit", "--no-fund"), cwd=Path.cwd())
    run_process((*_NPM, "run", "code-examples:sync"), cwd=Path.cwd())
    if not _unstaged(*_FILES):
        return 0
    if _regenerated_from_what_is_staged() and not _commit_names_paths() and not _partly_staged():
        _git("add", "--", _DISPLAYED)
        sys.stderr.write(f"Staged the regenerated {_DISPLAYED}; the commit goes on with it.\n")
        return 0
    sys.stderr.write(f"Stage the result, then commit again without naming paths:\n  git add {' '.join(_FILES)}\n")
    return 1


def _unstaged(*paths: str) -> str:
    return _git("diff", "--name-only", "--", *paths)


def _commit_names_paths() -> bool:
    return _git_path("index").name.startswith(_INDEX_OF_A_COMMIT_THAT_NAMES_PATHS)


def _partly_staged() -> bool:
    hidden = _git_path("info").glob(_CHANGES_HIDDEN_BY_LEFTHOOK)
    return any(_DISPLAYED.encode() in patch.read_bytes() for patch in hidden)


def _git_path(name: str) -> Path:
    return Path(_git("rev-parse", "--git-path", name).strip())


def _staged_files_agree() -> bool:
    return _agrees_with_staged_sources(_git("show", f":{_DISPLAYED}"))


def _regenerated_from_what_is_staged() -> bool:
    return not _unstaged(_CATALOG, _CLI, *_GENERATOR) and _agrees_with_staged_sources(
        Path(_DISPLAYED).read_text(encoding="utf-8")
    )


def _agrees_with_staged_sources(displayed: str) -> bool:
    catalog, cli = (_git("show", f":{path}") for path in (_CATALOG, _CLI))
    try:
        projection = _Projection.model_validate_json(displayed)
    except ValidationError:
        return False
    rules = [rule.source_sha256 for rule in projection.rules.values()]
    return projection.cli_sha256 == _cli_sha256(cli) and rules == _rule_sha256s(catalog)


def _rule_sha256s(catalog: str) -> list[str]:
    return [_sha256(line.removesuffix(",")) for line in catalog.split("\n")[1:-2]]


def _cli_sha256(source: str) -> str:
    return _sha256(
        json.dumps(json.loads(source, object_pairs_hook=_in_schema_order), ensure_ascii=False, separators=(",", ":"))
    )


def _in_schema_order(pairs: Sequence[tuple[str, object]]) -> dict[str, object]:
    values = dict(pairs)
    unused = "summary" if "schemaVersion" in values else None
    return {key: values[key] for key in _CLI_KEYS if key in values and key != unused}


def _sha256(source: str) -> str:
    return hashlib.sha256(source.encode()).hexdigest()


def _git(*arguments: str) -> str:
    return run_process(("git", *arguments), cwd=Path.cwd(), capture_output=True).stdout


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, ProcessFailureError) as error:
        sys.exit(f"error: {error}")
