import ast
import re
import tomllib
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PY314_FLOOR: Final = (3, 14)
_LOWER_BOUND_CLAUSE: Final = re.compile(r"^(>=|>|==|~=|===)\s*(\d+)\.(\d+)(?:\.(\d+|\*))?(\.\*)?$")

_PYPROJECT_314 = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n'
_BAD_EXAMPLE = """\
from __future__ import annotations


def greet(name: str) -> str:
    return f"Hello, {name}"
"""
_GOOD_EXAMPLE = """\
def greet(name: str) -> str:
    return f"Hello, {name}"
"""


@final
class NoFutureAnnotationsPy314(Rule):
    id = "no-future-annotations-py314"
    code = "SARJ714"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Drop obsolete `from __future__ import annotations` in Python 3.14+ projects.",
        rationale=(
            "Python 3.14 implements PEP 649 deferred evaluation of annotations natively. Keeping "
            "`from __future__ import annotations` turns annotations back into strings (PEP 563), which "
            "degrades runtime annotation inspection in Pydantic and FastAPI and forces `eval()` fallbacks."
        ),
        remediation=(
            "Remove `from __future__ import annotations` and import any runtime-inspected types outside "
            "`if TYPE_CHECKING:`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `from __future__ import annotations` only when the nearest enclosing `pyproject.toml` "
                "declares `[project].requires-python` with a lower bound of Python 3.14 or newer (`>=3.14`, "
                "`~=3.14`, `==3.14.*`, `>=3.15`, etc.)."
            ),
            (
                "Files without an enclosing `pyproject.toml`, or whose project supports Python <3.14 (such as "
                "`>=3.10` through `>=3.13`), are not reported."
            ),
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "future-annotations-in-py314-project": RuleExample(
                title="A Python 3.14+ module keeps obsolete future annotations",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PYPROJECT_314, "app/greet.py": _BAD_EXAMPLE},
                focus_path="app/greet.py",
                expected_count=1,
                public=True,
            ),
            "native-pep649-in-py314-project": RuleExample(
                title="A Python 3.14+ module relies on PEP 649 directly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PYPROJECT_314, "app/greet.py": _GOOD_EXAMPLE},
                focus_path="app/greet.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._dir_py314_cache: dict[Path, bool] = {}

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            _should_skip_context(context)
            or context.tree is None
            or (future_node := _find_future_annotations(context.tree)) is None
            or context.suppressions.is_suppressed(future_node.lineno, self.code)
            or not self._requires_py314(context.path.parent)
        ):
            return []
        return [
            Diagnostic(
                context.path,
                future_node.lineno,
                future_node.col_offset + 1,
                self.code,
                (
                    "Remove obsolete `from __future__ import annotations`: this project targets Python 3.14+ "
                    "(PEP 649 defers annotations natively)."
                ),
                severity=Severity.WARNING,
            )
        ]

    def _requires_py314(self, directory: Path) -> bool:
        resolved = directory.resolve()
        if (cached := self._dir_py314_cache.get(resolved)) is not None:
            return cached
        result = _directory_requires_py314(resolved)
        self._dir_py314_cache[resolved] = result
        return result


def _should_skip_context(context: PythonFileContext) -> bool:
    return (
        "__future__" not in context.symbol_source
        or context.generated
        or is_test_path(context.path)
        or is_test_support_path(context.path)
    )


def _find_future_annotations(tree: ast.Module) -> ast.ImportFrom | None:
    for statement in tree.body:
        match statement:
            case ast.ImportFrom(module="__future__", level=0, names=aliases):
                if any(alias.name == "annotations" for alias in aliases):
                    return statement
            case _:
                pass
    return None


def _directory_requires_py314(directory: Path) -> bool:
    for candidate in (directory, *directory.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file():
            return _pyproject_requires_py314(pyproject)
        if (candidate / ".git").exists():
            return False
    return False


def _pyproject_requires_py314(pyproject: Path) -> bool:
    try:
        parsed = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return False
    match parsed:
        case {"project": {"requires-python": str() as spec}}:
            return _specifier_requires_py314(spec)
        case _:
            return False


def _specifier_requires_py314(spec: str) -> bool:
    clauses = [stripped for part in spec.split(",") if (stripped := part.strip())]
    if not clauses:
        return False
    for clause in clauses:
        if (matched := _LOWER_BOUND_CLAUSE.match(clause)) is None:
            continue
        operator, major_text, minor_text = matched.group(1), matched.group(2), matched.group(3)
        version = (int(major_text), int(minor_text))
        if (operator == ">" and version >= (3, 13)) or (
            operator in {">=", "==", "~=", "==="} and version >= _PY314_FLOOR
        ):
            return True
    return False
