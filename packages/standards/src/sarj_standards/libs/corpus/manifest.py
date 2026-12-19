from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
import os
from pathlib import Path
import stat
import tomllib
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints
from pydantic.dataclasses import dataclass as parsed_dataclass

from sarj_standards.libs.filesystem import is_link_like


if TYPE_CHECKING:
    from collections.abc import Mapping


_REDACTED: ConfigDict = {"hide_input_in_errors": True}
type _Name = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]*[a-z0-9][a-z0-9-]*$")]
type _Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
type _Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
type _Pattern = Annotated[str, StringConstraints(pattern=r"\S")]


def _integer(value: object) -> object:
    if type(value) is not int:
        msg = "corpus manifest schema must be an integer"
        raise ValueError(msg)
    return value


type _SchemaVersion = Annotated[Literal[1], BeforeValidator(_integer)]


class CorpusKind(StrEnum):
    LOCAL = "local"
    GIT = "git"


class CorpusVisibility(StrEnum):
    PUBLIC = "public"
    PRIVATE = "private"


@parsed_dataclass(frozen=True, slots=True, repr=False, config=_REDACTED)
class CorpusSource:
    name: _Name = field(repr=False)
    root: Path = field(repr=False)
    kind: CorpusKind
    digest: _Digest
    include: Annotated[tuple[_Pattern, ...], Field(min_length=1)]
    exclude: tuple[_Pattern, ...] = ()
    revision: _Revision | None = None
    visibility: CorpusVisibility = CorpusVisibility.PUBLIC

    def __repr__(self) -> str:
        if self.visibility is CorpusVisibility.PRIVATE:
            return f"CorpusSource(name='<private-corpus>', kind={self.kind!r}, visibility={self.visibility!r})"
        return (
            f"CorpusSource(name={self.name!r}, root={self.root!r}, kind={self.kind!r}, "
            f"digest={self.digest!r}, include={self.include!r}, exclude={self.exclude!r}, "
            f"revision={self.revision!r}, visibility={self.visibility!r})"
        )

    def __post_init__(self) -> None:
        if self.kind is CorpusKind.GIT and self.revision is None:  # sarj-noqa: SARJ796 -- Public flat dataclass API.
            msg = f"git corpus {self.report_name} requires a full lowercase 40-character revision"
            raise ValueError(msg)
        if self.kind is CorpusKind.LOCAL and self.revision is not None:
            msg = f"local corpus {self.report_name} cannot declare a Git revision"
            raise ValueError(msg)

    @property
    def report_name(self) -> str:
        return self.name if self.visibility is CorpusVisibility.PUBLIC else "<private-corpus>"


@dataclass(frozen=True, slots=True)
class CorpusManifest:
    origin: Path = field(repr=False)
    sources: Mapping[str, CorpusSource] = field(repr=False)
    private: bool = False


class _Document(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True, extra="forbid")
    corpus: tuple[CorpusSource, ...] = ()
    private: StrictBool = False
    schema_version: _SchemaVersion = Field(default=1, alias="schema")


def load_manifest(path: Path) -> CorpusManifest:
    return _load(path, expect_private=False)


def load_private_overlay(path: Path) -> CorpusManifest:
    if os.name == "nt":
        msg = "private corpus overlays require POSIX owner-only permission semantics"
        raise OSError(msg)
    if is_link_like(path) or not path.is_file():
        msg = "private corpus overlay must be a regular non-symlink file"
        raise ValueError(msg)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        msg = "private corpus overlay must be owner-readable only (chmod 600)"
        raise PermissionError(msg)
    return _load(path, expect_private=True)


def _load(path: Path, *, expect_private: bool) -> CorpusManifest:
    try:
        parsed: object = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        label = "<private-corpus-overlay>" if expect_private else str(path)
        msg = f"could not read corpus manifest {label}"
        if not expect_private:
            msg = f"{msg}: {exc}"
        raise ValueError(msg) from (None if expect_private else exc)
    document = _Document.model_validate(parsed)
    if document.private is not expect_private:
        expected = "private overlay" if expect_private else "public manifest"
        msg = f"expected a {expected}"
        raise ValueError(msg)
    visibility = CorpusVisibility.PRIVATE if expect_private else CorpusVisibility.PUBLIC
    sources = {source.name: _located(source, path, visibility) for source in document.corpus}
    if len(sources) != len(document.corpus):
        msg = "corpus names must be unique"
        raise ValueError(msg)
    return CorpusManifest(path.resolve(), sources, expect_private)


def _located(source: CorpusSource, origin: Path, visibility: CorpusVisibility) -> CorpusSource:
    resolved = source.root
    if visibility is CorpusVisibility.PUBLIC and resolved.is_absolute():
        msg = "public corpus roots must be relative to the manifest"
        raise ValueError(msg)  # sarj-noqa: SARJ542 -- Public corpus construction must reject absolute private roots.
    if not resolved.is_absolute():
        if visibility is CorpusVisibility.PUBLIC and ".." in resolved.parts:
            msg = "public corpus roots must stay below the manifest directory"
            raise ValueError(
                msg
            )  # sarj-noqa: SARJ542 -- Public corpus construction must reject parent traversal before resolution.
        resolved = (origin.parent / resolved).resolve()
        if visibility is CorpusVisibility.PUBLIC and not resolved.is_relative_to(origin.parent.resolve()):
            msg = "public corpus roots must stay below the manifest directory"
            raise ValueError(
                msg
            )  # sarj-noqa: SARJ542 -- Resolved corpus paths require containment against the actual manifest root.
    return replace(source, root=resolved, visibility=visibility)


def merge_manifests(public: CorpusManifest, private: CorpusManifest | None = None) -> CorpusManifest:
    if public.private:
        msg = "base corpus manifest must be public"
        raise ValueError(msg)
    if private is None:
        return public
    if not private.private:
        msg = "corpus overlay must be private"
        raise ValueError(msg)
    if not public.sources.keys().isdisjoint(private.sources):
        msg = "corpus names must be unique"
        raise ValueError(msg)
    return CorpusManifest(public.origin, {**public.sources, **private.sources})
