import ast  # ruff: ignore[implicit-namespace-package] -- standalone CI entry point.
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Annotated

import typer


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


__run_by__ = ".github/scripts/ci-check-related-sources.sh"


def main(source: Annotated[list[Path], typer.Option(exists=True, file_okay=False)]) -> None:
    for path in sorted(_related_sources(source, sys.stdin.read().splitlines())):
        typer.echo(path)


def _related_sources(sources: Sequence[Path], changed: Sequence[str]) -> set[Path]:
    related: set[Path] = set()
    for source in sources:
        modules = {path for name in changed if (path := Path(name)).suffix == ".py" and path.is_relative_to(source)}
        for module in filter(Path.is_file, modules):
            related.add(module)
            related.update(_imported_modules(module, module.relative_to(source).parent.parts, sources))
    return related


def _imported_modules(module: Path, package: Sequence[str], sources: Sequence[Path]) -> Iterator[Path]:
    for name in _imported_names(ast.parse(module.read_bytes()), package):
        candidates = (source / f"{name.replace('.', '/')}.py" for source in sources)
        yield from filter(Path.is_file, candidates)


def _imported_names(tree: ast.Module, package: Sequence[str]) -> Iterator[str]:
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=names):
                yield from (alias.name for alias in names)
            case ast.ImportFrom(module=module, names=names, level=level):
                parents = package[: len(package) - level + 1] if level else ()
                base = ".".join((*parents, *filter(None, (module,))))
                yield base
                yield from (f"{base}.{alias.name}" for alias in names)
            case _:
                pass


if __name__ == "__main__":
    typer.run(main)
