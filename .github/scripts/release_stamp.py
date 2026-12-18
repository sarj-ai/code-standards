from __future__ import annotations  # ruff: ignore[implicit-namespace-package] -- standalone release stamp entrypoint.

from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- bounded Git reads and tag listing on the release runner.
import sys
from typing import TYPE_CHECKING, Annotated

from sarj_standards.libs.diagnostics.baseline import catalog_digest
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.release.registry import publication_exists, target_requirements
from sarj_standards.libs.release.tags import RELEASE_ARTIFACT_FILES, RELEASE_ARTIFACT_PREFIXES
from sarj_standards.libs.repository.repository import RepositoryPolicy, VersionReference, check_versions, load_policy
import typer


if TYPE_CHECKING:
    from collections.abc import Callable


__run_by__ = ".github/scripts/release-stamp.sh"

_TAG_SUFFIX = "^{}"
_CONFIGS = Path("packages/standards/src/sarj_standards/configs")
_BASELINE = Path("diagnostic-baseline.json")
_MANIFEST = Path(".sarj-standards.toml")


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git argv; no shell.
        ["git", *args],  # ruff: ignore[start-process-with-partial-path] -- the release runner owns Git on PATH.
        cwd=root,
        check=check,
        capture_output=True,
        text=True,
        timeout=120,
    )


def remote_tags(root: Path) -> frozenset[str]:
    listing = _git(root, "ls-remote", "--tags", "origin").stdout
    return frozenset(
        line.split("\t", 1)[1].removeprefix("refs/tags/").removesuffix(_TAG_SUFFIX)
        for line in listing.splitlines()
        if "\t" in line
    )


def next_version(current: str, tags: frozenset[str], target: str) -> str:
    major, minor, *_ = (int(part) for part in current.split("."))
    candidate = f"{major}.{minor + 1}.0"
    while f"{target}-v{candidate}" in tags:
        minor += 1
        candidate = f"{major}.{minor + 1}.0"
    return candidate


def manifest_version(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    match = re.search(r'^\s*"version": "([^"]+)"', text, re.MULTILINE) if path.suffix == ".json" else None
    match = match or re.search(r'^version = "([^"]+)"$', text, re.MULTILINE)
    if match is None:
        message = f"cannot read the version of {path}"
        raise ValueError(message)
    return match.group(1)


def changed_since(root: Path, target: str, revision: str) -> bool:
    paths = (*RELEASE_ARTIFACT_FILES[target], *RELEASE_ARTIFACT_PREFIXES[target])
    return _git(root, "diff", "--quiet", revision, "--", *paths, check=False).returncode == 1


def published_on_registry(root: Path, target: str) -> bool:
    return any(publication_exists(requirement) for requirement in target_requirements(root, target))


def needs_stamp(
    root: Path, *, target: str, manifest: Path, tags: frozenset[str], published: Callable[[Path, str], bool]
) -> bool:
    version = manifest_version(root / manifest)
    if f"{target}-v{version}" in tags:
        return changed_since(root, target, f"refs/tags/{target}-v{version}")
    version_set_at = _version_commit(root, manifest, version)
    return bool(version_set_at) and changed_since(root, target, version_set_at) and published(root, target)


def _version_commit(root: Path, manifest: Path, version: str) -> str:
    needle = f'"version": "{version}"' if manifest.suffix == ".json" else f'version = "{version}"'
    return _git(root, "log", "-1", "--format=%H", "-S", needle, "--", manifest.as_posix()).stdout.strip()


def _replace_once(path: Path, pattern: str, replacement: str) -> None:
    updated, count = re.subn(pattern, replacement, path.read_text(encoding="utf-8"), count=1, flags=re.MULTILINE)
    if count != 1:
        message = f"{path}: no version site matched {pattern!r}"
        raise ValueError(message)
    path.write_text(updated, encoding="utf-8")


def rewrite_reference(root: Path, reference: VersionReference, *, old: str, new: str) -> None:
    path = root / reference.path
    selector = re.escape(reference.selector)
    match reference.format:
        case "uv-lock":
            _replace_once(path, rf'(^name = "{selector}"\nversion = "){re.escape(old)}(")', rf"\g<1>{new}\g<2>")
        case "exact-pin":
            _replace_once(path, rf'("{selector}==){re.escape(old)}(")', rf"\g<1>{new}\g<2>")
        case "json-pointer":
            _set_json_pointer(path, pointer=reference.selector, old=old, new=new)
        case unknown:
            message = f"unknown version reference format: {unknown}"
            raise ValueError(message)


def _set_json_pointer(path: Path, *, pointer: str, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    document = parse_json(text)
    if json.dumps(document, indent=2, ensure_ascii=False) + "\n" != text:
        message = f"{path}: JSON layout would change on rewrite"
        raise ValueError(message)
    tokens = [token.replace("~1", "/").replace("~0", "~") for token in pointer.removeprefix("/").split("/")]
    parent = document
    for token in tokens[:-1]:
        parent = parent.get(token) if isinstance(parent, dict) else None
    if not isinstance(parent, dict) or parent.get(tokens[-1]) != old:
        message = f"{path}: {pointer} is not {old}"
        raise ValueError(message)
    parent[tokens[-1]] = new
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def bump(root: Path, policy: RepositoryPolicy, *, target: str, old: str, new: str) -> None:
    for relative in policy.versions[target]:
        path = root / relative
        if path.suffix == ".json":
            _replace_once(path, rf'^(\s*"version": "){re.escape(old)}(")', rf"\g<1>{new}\g<2>")
        else:
            _replace_once(path, rf'^(version = "){re.escape(old)}(")$', rf"\g<1>{new}\g<2>")
    for reference in policy.version_references:
        if reference.version == target:
            rewrite_reference(root, reference, old=old, new=new)
    if target == "standards":
        _replace_once(root / _MANIFEST, r'^(bundle = ")[^"]+(")$', rf"\g<1>{new}\g<2>")


@dataclass(frozen=True, slots=True)
class Stamp:
    old: str
    new: str


def stamp_versions(root: Path, *, published: Callable[[Path, str], bool] = published_on_registry) -> dict[str, Stamp]:
    policy = load_policy(root)
    tags = remote_tags(root)
    stamped: dict[str, Stamp] = {}
    for _ in range(len(policy.versions) + 1):
        pending = {
            target: manifest_version(root / paths[0])
            for target, paths in policy.versions.items()
            if target in RELEASE_ARTIFACT_PREFIXES
            and needs_stamp(root, target=target, manifest=Path(paths[0]), tags=tags, published=published)
        }
        if not pending:
            break
        for target, old in pending.items():
            new = next_version(old, tags, target)
            bump(root, policy, target=target, old=old, new=new)
            stamped[target] = Stamp(old=stamped[target].old if target in stamped else old, new=new)
    else:
        message = "release stamp did not converge"
        raise RuntimeError(message)
    findings = check_versions(root, policy)
    if findings:
        message = "\n".join(finding.render() for finding in findings)
        raise ValueError(message)
    return stamped


def stamp_provenance(root: Path) -> None:
    version = manifest_version(root / "packages/standards/pyproject.toml")
    baseline = root / _BASELINE
    _replace_once(baseline, r'^(\s*"bundleVersion": ")[^"]+(")', rf"\g<1>{version}\g<2>")
    _replace_once(baseline, r'^(\s*"catalogDigest": ")[0-9a-f]+(")', rf"\g<1>{catalog_digest(root / _CONFIGS)}\g<2>")


app = typer.Typer(
    add_completion=False,
    help="Assign release versions on main, so pull requests never claim one.",
)


@app.command()
def versions(root: Annotated[Path, typer.Option("--root")] = Path()) -> None:
    """Bump each target changed since its tag or its published version, and every policy-listed version site."""
    stamped = stamp_versions(root.resolve())
    for target, stamp in sorted(stamped.items()):
        sys.stdout.write(f"{target}: {stamp.old} -> {stamp.new}\n")
    if not stamped:
        sys.stdout.write("release stamp: every tagged target is unchanged\n")


@app.command()
def provenance(root: Annotated[Path, typer.Option("--root")] = Path()) -> None:
    """Restamp the diagnostic baseline from the Standards version and bundled catalog."""
    stamp_provenance(root.resolve())


if __name__ == "__main__":
    app()
