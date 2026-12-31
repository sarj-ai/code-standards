from collections.abc import Mapping, Sequence
from configparser import Error as ConfigParserError
from itertools import chain
from pathlib import Path
import re
import shlex
import tomllib
from typing import TYPE_CHECKING, Final, final, override

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, JsonValue

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._pytest_config import ini_section, pyproject_table, read_text
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterable


_PYPROJECT: Final = "pyproject.toml"
_DEDICATED: Final = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_PRECEDENCE: Final = (*_DEDICATED, _PYPROJECT, "tox.ini", "setup.cfg")
_FLAGS: Final = frozenset({"--strict", "--strict-config", "--strict-markers"})
_FLOORS: Final = frozenset({">=", ">", "~=", "=="})
_STRICT_SINCE: Final = 9
_HEADER: Final = re.compile(r"^[ \t]*\[(?:pytest|tool[.:]pytest(?:\.ini_options)?)\]", re.MULTILINE)
_EXAMPLE: Final = '[dependency-groups]\ndev = ["pytest>=9.1"]\n\n[tool.pytest]\n'


class _Options(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    strict: bool = False
    strict_config: bool | None = None
    strict_markers: bool | None = None
    strict_xfail: bool | None = Field(default=None, validation_alias=AliasChoices("strict_xfail", "xfail_strict"))
    strict_parametrization_ids: bool | None = None
    addopts: Sequence[str] = ()
    minversion: str = "0"


class _Project(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    name: str | None = None
    dependencies: tuple[str, ...] = ()
    optional: Mapping[str, tuple[str, ...]] = Field(default_factory=dict, validation_alias="optional-dependencies")


class _Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    project: _Project = _Project()
    groups: Mapping[str, tuple[JsonValue, ...]] = Field(default_factory=dict, validation_alias="dependency-groups")


class _LockedPackage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    name: str
    version: str | None = None


class _LockManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    members: tuple[str, ...] = ()


class _Lock(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    manifest: _LockManifest = _LockManifest()
    package: tuple[_LockedPackage, ...] = ()


@final
class PytestStrictMode(Rule):
    id = "pytest-strict-mode"
    documentation = RuleMeta(
        code="SARJ344",
        default_level=DefaultLevel.WARNING,
        summary="Turn on strict mode where a project runs pytest 9.",
        rationale=(
            "By default pytest accepts a misspelled option or marker, an expected failure that now passes, and "
            "repeated parameter IDs. Tests can then be skipped or deselected by mistake while the run stays green."
        ),
        remediation=(
            "Set `strict = true` in the pytest configuration; pytest 9 added it. If a check can't work here, turn it "
            "off by name beside it. Name repeated parameter cases and fix the failures this shows."
        ),
        category=RuleCategory.TESTING,
        languages=frozenset({Language.CONFIG}),
        file_patterns=tuple(f"**/{name}" for name in _PRECEDENCE),
        limitations=(
            (
                "Reads only the file pytest picks in its own directory. The command line, including `-c` and `-o`, "
                "`PYTEST_ADDOPTS`, `conftest.py` and plugins can change the result and are not seen."
            ),
            (
                "Reports only when pytest 9 or later is certain: from `minversion`, from the pytest requirements in the "
                "`pyproject.toml` beside the configuration, or from the project's `uv.lock`. A project whose "
                "dependencies or extras allow an older pytest is skipped. Other lock files are not read."
            ),
            (
                "A project that also tests an older pytest through tox, nox or a Hatch matrix, or lists its "
                "dependencies as `dynamic`, can be reported wrongly."
            ),
            (
                "Strict flags and `-o` in `addopts` count as on, but pytest 9.0 ignores them there; they work from 9.1. "
                "The `strict` option in the file works in both."
            ),
            "With `strict = true`, a check turned off by name is taken as a deliberate choice.",
            "Strict mode rejects repeated parameter IDs, so give those cases distinct IDs before turning it on.",
        ),
        references=("https://docs.pytest.org/en/stable/reference/reference.html#confval-strict",),
        examples={
            "checks-off": RuleExample(
                title="Two of the four checks are still off",
                outcome=ExpectedOutcome.MATCH,
                files={_PYPROJECT: _EXAMPLE + 'addopts = ["--strict-markers", "--strict-config"]\n'},
                focus_path=_PYPROJECT,
                expected_count=1,
                public=True,
            ),
            "strict-mode": RuleExample(
                title="Strict mode is on, with one check turned off by name",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_PYPROJECT: _EXAMPLE + "strict = true\nstrict_config = false\n"},
                focus_path=_PYPROJECT,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.name not in _PRECEDENCE:
            return []
        try:
            options = _active_options(path, source)
            off = () if options is None else _checks_off(options)
            if options is None or not off or not _uses_strict_pytest(path, options):
                return []
        except ConfigParserError, ValueError:
            return []
        header = _HEADER.search(source)
        return [
            Finding(
                path,
                source.count("\n", 0, header.start()) + 1 if header else 1,
                self.documentation.code,
                f"pytest runs with these checks off: {', '.join(off)}. Set `strict = true` (pytest 9) in this file; "
                "turn off a check that can't work here by name beside it.",
            )
        ]


def _active_options(path: Path, source: str) -> _Options | None:
    for name in _PRECEDENCE:
        text = source if name == path.name else read_text(path.with_name(name))
        if text is not None and (options := _read_options(name, text)) is not None:
            return options if name == path.name else None
    return None


def _read_options(name: str, text: str) -> _Options | None:
    if name.endswith("pytest.toml"):
        return _Options.model_validate(tomllib.loads(text).get("pytest", {}), strict=True)
    if name != _PYPROJECT:
        section = ini_section(name, text)
        return None if section is None and name not in _DEDICATED else _ini_options(section or {})
    table = pyproject_table(text) or {}
    legacy = table.pop("ini_options", None)
    if table and not legacy:
        return _Options.model_validate(table, strict=True)
    if legacy is None:
        return None
    if table or not isinstance(legacy, dict):
        msg = "pytest rejects this configuration"
        raise ValueError(msg)
    return _ini_options(legacy)


def _ini_options(values: Mapping[str, JsonValue]) -> _Options:
    texts = {key: value if isinstance(value, list) else str(value) for key, value in values.items()}
    if isinstance(addopts := texts.get("addopts"), str):
        texts["addopts"] = [*shlex.split(addopts)]
    return _Options.model_validate(texts)


def _checks_off(options: _Options) -> tuple[str, ...]:
    effective = options.model_copy(update=_ini_options(_overrides(options.addopts)).model_dump(exclude_unset=True))
    checks = {
        "strict_config": effective.strict_config,
        "strict_markers": effective.strict_markers,
        "strict_xfail": effective.strict_xfail,
        "strict_parametrization_ids": effective.strict_parametrization_ids,
    }
    return () if effective.strict else tuple(name for name, enabled in checks.items() if not enabled)


def _overrides(addopts: Iterable[str]) -> dict[str, JsonValue]:
    found: dict[str, JsonValue] = {}
    words = iter(addopts)
    for word in words:
        if word == "--":
            break
        if word in _FLAGS:
            found[word.removeprefix("--").replace("-", "_")] = "true"
        elif word.startswith(("-o", "--override-ini")):
            attached = word.removeprefix("--override-ini").removeprefix("-o").removeprefix("=")
            name, value = (attached or next(words, "")).split("=", 1)
            found[name] = value
    return found


def _uses_strict_pytest(path: Path, options: _Options) -> bool:
    if Version(options.minversion).major >= _STRICT_SINCE:
        return True
    manifest = _Manifest.model_validate(tomllib.loads(read_text(path.with_name(_PYPROJECT)) or ""))
    published = _excludes_older_pytest(chain(manifest.project.dependencies, *manifest.project.optional.values()))
    development = _excludes_older_pytest(chain(*manifest.groups.values()))
    if not all(published):
        return False
    if (published or development) and all(development):
        return True
    directory = path.resolve().parent
    for folder in (directory, *directory.parents):
        if (text := read_text(folder / "uv.lock")) is not None:
            return _locks_strict_pytest(text, None if folder == directory else manifest.project.name or "")
    return False


def _excludes_older_pytest(items: Iterable[JsonValue]) -> list[bool]:
    requirements = [Requirement(item) for item in items if isinstance(item, str)]
    return [
        any(
            clause.operator in _FLOORS and Version(clause.version.removesuffix(".*")).major >= _STRICT_SINCE
            for clause in requirement.specifier
        )
        for requirement in requirements
        if canonicalize_name(requirement.name) == "pytest"
    ]


def _locks_strict_pytest(text: str, member: str | None) -> bool:
    lock = _Lock.model_validate(tomllib.loads(text))
    versions = [Version(item.version) for item in lock.package if item.name == "pytest" and item.version]
    return (
        (member is None or canonicalize_name(member) in lock.manifest.members)
        and bool(versions)
        and all(version.major >= _STRICT_SINCE for version in versions)
    )
