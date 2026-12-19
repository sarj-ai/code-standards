import os
from pathlib import Path
import re
import sys


_DIST_NAME_SEP = re.compile(r"[-_.]+")
_METADATA_HEADER_BYTES = 8192


def distribution_version(name: str) -> str | None:
    if "importlib.metadata" in sys.modules:
        return _metadata_version(name)
    found = _version_from_dist_info(name)
    return found if found is not None else _metadata_version(name)


def _version_from_dist_info(name: str) -> str | None:
    target = _normalize_distribution_name(name)
    for entry in sys.path:
        directory = entry or "."
        try:
            scanner = os.scandir(directory)
        except OSError:
            continue
        with scanner:
            for item in scanner:
                if not item.name.endswith(".dist-info"):
                    continue
                if _normalize_distribution_name(item.name.removesuffix(".dist-info").partition("-")[0]) != target:
                    continue
                if (found := _read_dist_info_version(Path(item.path) / "METADATA", target)) is not None:
                    return found
    return None


def _read_dist_info_version(metadata_path: Path, normalized_target: str) -> str | None:
    try:
        with metadata_path.open("r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(_METADATA_HEADER_BYTES)
    except OSError:
        return None
    found_name: str | None = None
    found_version: str | None = None
    for line in head.splitlines():
        if not line:
            break
        key, separator, raw_value = line.partition(":")
        if not separator:
            continue
        lowered = key.strip().lower()
        if lowered == "name":
            found_name = raw_value.strip()
        elif lowered == "version":
            found_version = raw_value.strip()
        if found_name is not None and found_version is not None:
            break
    if found_name is not None and found_version and _normalize_distribution_name(found_name) == normalized_target:
        return found_version
    return None


def _metadata_version(name: str) -> str | None:
    from importlib.metadata import (  # ruff: ignore[import-outside-top-level] -- defer importlib.metadata off lightweight CLI startup paths.
        PackageNotFoundError,
        version,
    )

    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _normalize_distribution_name(name: str) -> str:
    return _DIST_NAME_SEP.sub("-", name).lower()


__version__: str = distribution_version("code-standards") or "0.0.0.dev0"

CONFIGS_DIR: Path = Path(__file__).resolve().parent / "configs"

RUFF_STRICT: Path = CONFIGS_DIR / "ruff.strict.toml"
RUFF_APPLICATION: Path = CONFIGS_DIR / "ruff.application.toml"
PYRIGHT_STRICT: Path = CONFIGS_DIR / "pyright.strict.json"
BASEDPYRIGHT_STRICT: Path = CONFIGS_DIR / "basedpyright.strict.json"
RUFF_PYTHON315_WATCH: Path = CONFIGS_DIR / "ruff.python315-watch.toml"
BASEDPYRIGHT_PYTHON315_WATCH: Path = CONFIGS_DIR / "basedpyright.python315-watch.json"
MARKDOWNLINT_STRICT: Path = CONFIGS_DIR / "markdownlint.strict.yaml"
OXLINT_STRICT: Path = CONFIGS_DIR / "oxlint.strict.mts"
OXLINT_RULE_MAP: Path = CONFIGS_DIR / "oxlint.rule-map.json"
TYPESCRIPT_PEERS: Path = CONFIGS_DIR / "typescript.peers.json"
TAPLO_STRICT: Path = CONFIGS_DIR / "taplo.strict.toml"
YAMLLINT_STRICT: Path = CONFIGS_DIR / "yamllint.strict.yaml"
SHELLCHECK_STRICT: Path = CONFIGS_DIR / "shellcheck.strict.rc"
