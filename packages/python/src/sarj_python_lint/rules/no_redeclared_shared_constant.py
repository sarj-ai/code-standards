import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._regex_copies import regexes_in_other_modules
from sarj_python_lint.rules._string_table_copies import tables_in_other_modules


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_CONSTANT_NAME: Final = re.compile(r"_*[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")
_CONSTANTS_MODULE: Final = "constants"
_UNIT_SPELLINGS: Final[Mapping[str, str]] = {
    "MS": "MILLISECOND",
    "MILLISECONDS": "MILLISECOND",
    "NS": "NANOSECOND",
    "NANOSECONDS": "NANOSECOND",
    "US": "MICROSECOND",
    "MICROSECONDS": "MICROSECOND",
    "SECONDS": "SECOND",
}


type _Literal = int | float | str | bytes


@dataclass(frozen=True, slots=True)
class _Key:
    name: str
    kind: type
    value: _Literal


@dataclass(frozen=True, slots=True)
class _Constant:
    name: str
    value: _Literal
    statement: ast.stmt

    @property
    def key(self) -> _Key:
        return _Key(_normalized(self.name), type(self.value), self.value)


@dataclass(frozen=True, slots=True)
class _Shared:
    module: str
    package: str
    name: str


_PROJECT_CONSTANTS: WeakKeyDictionary[ProjectIndexSet, dict[_Key, tuple[_Shared, ...]]] = WeakKeyDictionary()

_SHARED_FILES: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/constants.py": "from typing import Final\n\nMILLISECONDS_PER_SECOND: Final = 1_000\n",
    "app/clock.py": "import time\n\n\ndef now() -> float:\n    return time.monotonic()\n",
}
_COPY = """\
from app.clock import now

_MS_PER_SECOND = 1000


def elapsed_ms(seconds: float) -> int:
    return round((now() - seconds) * _MS_PER_SECOND)
"""
_ORDER_CODE = """\
import re

_ORDER_CODE = re.compile(r"ORD-[0-9]{4}-[A-Z]{2}[0-9]{6}")


def is_order_code(text: str) -> bool:
    return _ORDER_CODE.fullmatch(text) is not None
"""
_ORDER_CODE_COPY = """\
import re

_ORDER_CODE = re.compile(r"ORD-[0-9]{4}-[A-Z]{2}[0-9]{6}")


def order_codes(text: str) -> list[str]:
    return _ORDER_CODE.findall(text)
"""
_ORDER_CODE_USE = """\
from app.orders import is_order_code


def order_codes(text: str) -> list[str]:
    return [word for word in text.split() if is_order_code(word)]
"""
_CATALOG = """\
from typing import Final

CATALOG_COLUMNS: Final = ("sku", "title", "imprint", "edition", "binding", "shelf")


def catalog_header() -> str:
    return "\\t".join(CATALOG_COLUMNS)
"""
_CATALOG_COPY = """\
from typing import Final

_CATALOG_COLUMNS: Final = ("sku", "title", "imprint", "edition", "binding", "shelf")


def unpack_row(cells: tuple[str, ...]) -> dict[str, str]:
    return dict(zip(_CATALOG_COLUMNS, cells, strict=True))
"""
_CATALOG_USE = """\
from app.catalog import CATALOG_COLUMNS


def unpack_row(cells: tuple[str, ...]) -> dict[str, str]:
    return dict(zip(CATALOG_COLUMNS, cells, strict=True))
"""
_IMPORTED = """\
from app.clock import now
from app.constants import MILLISECONDS_PER_SECOND


def elapsed_ms(seconds: float) -> int:
    return round((now() - seconds) * MILLISECONDS_PER_SECOND)
"""


@final
class NoRedeclaredSharedConstant(ProjectRule):
    id = "no-redeclared-shared-constant"
    code = "SARJ630"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Import a constant from the project's constants module instead of redeclaring it.",
        rationale=(
            "A module that declares its own copy of a constant the project already keeps in a shared constants "
            "module hides that the two are one fact. Readers cannot find every use, and a corrected value reaches "
            "only some of the copies."
        ),
        remediation="Import the shared constant and delete the local copy.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares module-level constants with an upper-case name and a literal value in non-test, "
                "non-generated modules with the public constants of first-party modules named `constants`. Names "
                "match after leading underscores are dropped and the time units are spelled one way (MS, MILLISECONDS "
                "and MILLISECOND are one unit); values must be equal and of the same type."
            ),
            (
                "The reported module must belong to the constants module's package or already import from it, so "
                "a copy in a distribution that cannot depend on that package is not reported. Other scalar literals copied "
                "between modules, without a shared constants module, are not compared, and neither are modules the "
                "project index skips because they hold no import, class or dotted name."
            ),
            (
                "Regular expressions are compared across all modules, not only with a constants module. Each copy gets a "
                "warning when two module-level `re.compile` constants have the same name after leading underscores are "
                "dropped, the same flags, and the same literal pattern of at least 16 characters. Shorter patterns, "
                "copies under another name, `scripts` directories and packages that nothing links are ignored."
            ),
            (
                "A warning also covers module-level tuples and frozensets of at least four distinct literal strings. "
                "Both modules must read the same uppercase name after removing leading underscores. Tuple order "
                "matters. The built-in frozenset must wrap a tuple, list or set literal. Lists, sets and mappings are "
                "not compared. The other module must be in the same directory or be imported at the top level by the "
                "reported one, as `import app.catalog` or `from app.catalog import name`. Two private frozensets "
                "always need that import. The rule skips file names that cannot be imported, scripts with inline "
                "metadata, and test, example, benchmark, `scripts`, `patches`, `alembic` and migration directories. "
                "Reads are syntactic. Wildcard imports or a second binding of the name anywhere in a module prevent a match."
            ),
        ),
        examples={
            "local-copy": RuleExample(
                title="A module redeclares the shared milliseconds-per-second constant",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED_FILES, "app/timing.py": _COPY},
                focus_path="app/timing.py",
                expected_count=1,
                public=True,
            ),
            "imported": RuleExample(
                title="The module imports the shared constant",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED_FILES, "app/timing.py": _IMPORTED},
                focus_path="app/timing.py",
                expected_count=0,
                public=True,
            ),
            "copied-regex": RuleExample(
                title="Two modules compile the same pattern under the same name",
                outcome=ExampleOutcome.MATCH,
                files={"app/orders.py": _ORDER_CODE, "app/mail.py": _ORDER_CODE_COPY},
                focus_path="app/mail.py",
                expected_count=1,
                public=True,
                scenario="regex",
            ),
            "one-module-owns-the-regex": RuleExample(
                title="One module owns the pattern and the other calls it",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/orders.py": _ORDER_CODE, "app/mail.py": _ORDER_CODE_USE},
                focus_path="app/mail.py",
                expected_count=0,
                public=True,
                scenario="regex",
            ),
            "copied-table": RuleExample(
                title="The row parser repeats the catalog header's column order",
                outcome=ExampleOutcome.MATCH,
                files={"app/catalog.py": _CATALOG, "app/reader.py": _CATALOG_COPY},
                focus_path="app/reader.py",
                expected_count=1,
                public=True,
                scenario="string-table",
            ),
            "shared-table": RuleExample(
                title="The row parser imports the catalog's column order",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/catalog.py": _CATALOG, "app/reader.py": _CATALOG_USE},
                focus_path="app/reader.py",
                expected_count=0,
                public=True,
                scenario="string-table",
            ),
        },
    )
    description = documentation.summary

    def _copy_warnings(self, context: PythonFileContext, project: ProjectIndexSet) -> list[Diagnostic]:
        findings = [
            Diagnostic(
                context.path,
                copy.statement.lineno,
                copy.statement.col_offset + 1,
                self.code,
                f"`{copy.name}` compiles the same pattern as `{copy.path.parent.name}/{copy.path.name}`; define it in one module "
                "and import it from the other, so the copies cannot drift.",
                severity=Severity.WARNING,
            )
            for copy in regexes_in_other_modules(context, project)
            if not context.suppressions.is_suppressed(copy.statement.lineno, self.code)
        ]
        findings.extend(
            Diagnostic(
                context.path,
                copy.statement.lineno,
                copy.statement.col_offset + 1,
                self.code,
                f"`{copy.name}` repeats the string table in `{copy.path.parent.name}/{copy.path.name}`. "
                "Define the table once and import it so the copies cannot drift.",
                severity=Severity.WARNING,
            )
            for copy in tables_in_other_modules(context, project)
            if not context.suppressions.is_suppressed(copy.statement.lineno, self.code)
        )
        return findings

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if project is None or context.tree is None or not _production(context):
            return []
        findings = self._copy_warnings(context, project)
        if (unit := project.unit(context.path)) is None or unit.module is None:
            return findings
        shared = _project_constants(project)
        if not shared:
            return findings
        imported = _imported_modules(context.tree)
        for constant in _module_constants(context.tree):
            statement = constant.statement
            if context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            original = next(
                (
                    item
                    for item in shared.get(constant.key, ())
                    if item.module != unit.module and _can_import(unit.module, imported, item.package)
                ),
                None,
            )
            if original is None:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    f"`{constant.name}` repeats `{original.name}` from `{original.module}`; import it instead of "
                    "redeclaring it.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _project_constants(project: ProjectIndexSet) -> Mapping[_Key, tuple[_Shared, ...]]:
    if (cached := _PROJECT_CONSTANTS.get(project)) is not None:
        return cached
    grouped: dict[_Key, list[_Shared]] = {}
    for unit in project.source_units:
        if (
            unit.module is None
            or unit.module.rpartition(".")[2] != _CONSTANTS_MODULE
            or is_test_path(unit.path)
            or is_generated(unit.path, unit.source)
            or unit.tree is None
        ):
            continue
        package = unit.module.rpartition(".")[0]
        for constant in _module_constants(unit.tree):
            if not constant.name.startswith("_"):
                grouped.setdefault(constant.key, []).append(_Shared(unit.module, package, constant.name))
    built = {key: tuple(items) for key, items in grouped.items()}
    _PROJECT_CONSTANTS[project] = built
    return built


def _module_constants(tree: ast.Module) -> Iterator[_Constant]:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ) if _CONSTANT_NAME.fullmatch(name):
                if (literal := _literal(value)) is not None:
                    yield _Constant(name, literal, statement)
            case _:
                continue


def _literal(value: ast.expr) -> _Literal | None:
    match value:
        case ast.Constant(value=bool()):
            return None
        case ast.Constant(value=int() | float() | str() | bytes() as literal):
            return literal
        case _:
            return None


def _normalized(name: str) -> str:
    return "_".join(_UNIT_SPELLINGS.get(part, part) for part in name.lstrip("_").split("_"))


def _imported_modules(tree: ast.Module) -> frozenset[str]:
    modules: set[str] = set()
    for statement in walk_ast(tree):
        match statement:
            case ast.ImportFrom(module=str(module), level=0):
                modules.add(module)
            case ast.Import(names=names):
                modules.update(alias.name for alias in names)
            case _:
                continue
    return frozenset(modules)


def _can_import(module: str, imported: frozenset[str], package: str) -> bool:
    if not package:
        return True
    prefix = f"{package}."
    return module.startswith(prefix) or any(item == package or item.startswith(prefix) for item in imported)


def _production(context: PythonFileContext) -> bool:
    return not (context.generated or is_test_path(context.path) or is_test_support_path(context.path))
