import re
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_QUALIFIED_NAME: Final = re.compile(r"(?<![\w.])(?!builtins\.|collections\.abc\.|typing\.)(?:\w+\.)+(\w+)")


def names_in(types: Iterable[str]) -> frozenset[str]:
    return frozenset(name[1] for text in types for name in _QUALIFIED_NAME.finditer(text))


def may_define_any(names: Collection[str], unit: SourceUnit, project: ProjectIndexSet) -> bool:
    return any(not name.isascii() for name in names) or project.unit_may_contain_any(unit, tuple(names))
