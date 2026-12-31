from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules.prefer_match_type_dispatch import none_disjoint_class_references
from sarj_python_lint.rules.prefer_walrus_awaited_none_guard import none_guard_candidates, none_guard_message


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules.prefer_walrus_awaited_none_guard import NoneGuardCandidate


_BINARY_CASES = 2
_MATCH_PYTHON = (3, 10)
_WALRUS_PYTHON = (3, 8)
_COMPACT_GUARD_COLUMNS = 100
_DIRECT_RETURN_FIXED = (
    "def validate_columns(_missing_columns_error):\n"
    "    if (missing_columns_error := _missing_columns_error()) is not None:\n"
    "        return missing_columns_error\n"
)


@final
class PreferMatchNoneCheck(Rule):
    id = "prefer-match-none-check"
    code = "SARJ589"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Handle present values before an unconditional None arm in optional-value matches.",
        rationale=(
            "A presence check expresses a binary choice directly. For structural dispatch, leading with the "
            "concrete cases shows what each value does, and a later None arm handles absence."
        ),
        remediation=(
            "Move the unconditional `case None:` below the concrete value cases while keeping a final catchall "
            "last. When absence exits early or the present arm is `pass`, use a guard clause such as "
            "`if (value := lookup()) is None: raise ...`; when absence is `pass`, use `if (value := lookup()) is not None:`. "
            "Otherwise prefer `if value is not None:` with an `else` for absence. "
            "Bind a short lookup directly in the presence guard when that guard immediately returns the value."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        aliases=("prefer-walrus-none-guard",),
        limitations=(
            "Case order is an error only when the later patterns can be proved disjoint from None. Literal, sequence, mapping, unshadowed builtin, ordinary local class and standard AST node patterns are recognized. Unresolved class or value references, guarded None, overlapping alternatives and observable comparisons are excluded. A final unconditional wildcard or capture keeps its position.",
            "A two-arm match that handles None then accepts the remaining values is a binary presence check. A bare capture or wildcard guarded by a direct identity check against the matched name also proves presence. Preserve any capture that is observed after the match or in its absence branch. Case ordering and capture preservation require manual changes.",
            "A synchronous lookup under an is-not-None guard that returns or raises is an error when the lookup makes one call and the inline guard header fits 100 columns. Longer or multi-call lookups, and guards that end in continue, are warnings. Either severity can have an inline-binding fix.",
            "The fix keeps separate statements when either line carries a comment or removing the assignment would leave a single nested if and neither if has an alternate branch, which Ruff flags as SIM102.",
            "SARJ432 owns awaited lookups and SARJ081 owns regex lookups. Stubs, generated code and syntax unsupported by the declared Python target are excluded.",
        ),
        examples={
            "absence-before-concrete-case": RuleExample(
                scenario="case-order",
                title="An unconditional None case precedes a concrete variant",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "def render(value):\n"
                    "    match value:\n"
                    "        case None: return 'missing'\n"
                    "        case str() as text: return text.upper()\n"
                    "        case _: return 'other'\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "concrete-before-absence": RuleExample(
                scenario="case-order",
                title="Concrete variants precede None and the fallback stays last",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "def render(value):\n"
                    "    match value:\n"
                    "        case str() as text: return text.upper()\n"
                    "        case None: return 'missing'\n"
                    "        case _: return 'other'\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "binary-presence": RuleExample(
                scenario="binary-presence",
                title="A binary None match can use an explicit identity check",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "def render(value):\n"
                    "    match value:\n"
                    "        case None: return 'missing'\n"
                    "        case _: return str(value)\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "positive-identity-check": RuleExample(
                scenario="binary-presence",
                title="An explicit identity check handles present and absent values",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "def render(value):\n"
                    "    if value is not None:\n"
                    "        return str(value)\n"
                    "    return 'missing'\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "consumed-lookup-binding": RuleExample(
                scenario="lookup-binding",
                title="A lookup returned under `is not None` is bound in its guard",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "def label(labels, key):\n"
                    "    found = labels.get(key)\n"
                    "    if found is not None:\n"
                    "        return found.title()\n"
                    "    return 'unknown'\n"
                },
                fixed_files={
                    "service.py": "def label(labels, key):\n"
                    "    if (found := labels.get(key)) is not None:\n"
                    "        return found.title()\n"
                    "    return 'unknown'\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "direct-lookup-return": RuleExample(
                scenario="direct-lookup-return",
                title="A missing-columns lookup is returned directly from its guard",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "def validate_columns(_missing_columns_error):\n"
                    "    missing_columns_error = _missing_columns_error()\n"
                    "    if missing_columns_error is not None:\n"
                    "        return missing_columns_error\n"
                },
                fixed_files={"service.py": _DIRECT_RETURN_FIXED},
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "inline-direct-lookup-return": RuleExample(
                scenario="direct-lookup-return",
                title="The presence guard binds and directly returns the lookup result",
                outcome=ExampleOutcome.NO_MATCH,
                files={"service.py": _DIRECT_RETURN_FIXED},
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "inline-lookup-binding": RuleExample(
                scenario="lookup-binding",
                title="A lookup is evaluated once in the guard that consumes it",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "def label(labels, key):\n"
                    "    if (found := labels.get(key)) is not None:\n"
                    "        return found.title()\n"
                    "    return 'unknown'\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        tree = context.tree
        if path.suffix == ".pyi" or context.generated or tree is None or "None" not in context.source:
            return []
        target = context.session.python_target
        diagnostics: list[Diagnostic] = []
        if not target.has_declared_support_before(path, _WALRUS_PYTHON):
            diagnostics.extend(
                Diagnostic(
                    path=path,
                    line=candidate.assignment.lineno,
                    col=candidate.assignment.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR if _binds_compactly(candidate) else Severity.WARNING,
                    message=none_guard_message(candidate, "a lookup"),
                )
                for candidate in none_guard_candidates(
                    context, self.code, comment_line_numbers(context.source), awaited=False
                )
                if candidate.is_not_none
            )
        if "match" in context.source and not target.has_declared_support_before(path, _MATCH_PYTHON):
            diagnostics.extend(self._order_findings(context))
        return sorted(diagnostics, key=lambda item: (item.line, item.col))

    def _order_findings(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        candidates = [
            (statement, cases) for statement in context.nodes(ast.Match) if (cases := _none_before_values(statement))
        ]
        proven = none_disjoint_class_references(
            context,
            {
                atom.cls
                for _, cases in candidates
                for case in cases[1:]
                for atom in _alternatives(case.pattern)
                if isinstance(atom, ast.MatchClass)
            },
        )
        for statement, cases in candidates:
            message = _order_message(statement, cases, proven)
            if message is not None:
                absent = cases[0].pattern
                yield Diagnostic(context.path, absent.lineno, absent.col_offset + 1, self.code, message)


def _none_before_values(statement: ast.Match) -> list[ast.match_case]:
    for index, case in enumerate(statement.cases[:-1]):
        if not (case.guard is None and isinstance(case.pattern, ast.MatchSingleton) and case.pattern.value is None):
            continue
        candidates = statement.cases[index:]
        if len(statement.cases) > _BINARY_CASES and _catchall(candidates[-1]):
            candidates = candidates[:-1]
        if len(candidates) > 1:
            return candidates
    return []


def _binds_compactly(candidate: NoneGuardCandidate) -> bool:
    return (
        isinstance(candidate.guard.body[-1], ast.Return | ast.Raise)
        and sum(isinstance(node, ast.Call) for node in walk_ast(candidate.assignment.value)) == 1
        and candidate.assignment.col_offset + len(candidate.binding) <= _COMPACT_GUARD_COLUMNS
    )


def _catchall(case: ast.match_case) -> bool:
    return case.guard is None and isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None


def _alternatives(pattern: ast.pattern) -> Iterator[ast.pattern]:
    match pattern:
        case ast.MatchOr(patterns=members):
            for member in members:
                yield from _alternatives(member)
        case ast.MatchAs(pattern=ast.pattern() as inner):
            yield from _alternatives(inner)
        case _:
            yield pattern


def _order_message(statement: ast.Match, cases: Sequence[ast.match_case], proven: frozenset[ast.expr]) -> str | None:
    absent, *following = cases
    if len(statement.cases) == _BINARY_CASES and (
        _catchall(following[0]) or _guards_presence(following[0], statement.subject, bind_on_present=True)
    ):
        subject = statement.subject.id if isinstance(statement.subject, ast.Name) else None
        message = _binary_message(absent, following[0], subject)
        capture = following[0].pattern.name if isinstance(following[0].pattern, ast.MatchAs) else None
        if capture is None or capture == subject:
            return message
        if subject is None:
            return f"{message} Preserve the binding of `{capture}` on the present path."
        return (
            f"{message} Read `{subject}` instead of `{capture}`. If `{capture}` is assigned elsewhere or read "
            f"after the match, or `{subject}` is reassigned, preserve the binding of `{capture}` on the present path."
        )
    if all(
        (statement.cases[0] is absent and _guards_presence(case, statement.subject))
        or all(_disjoint_from_none(atom, proven) for atom in _alternatives(case.pattern))
        for case in following
    ):
        return "Place the present value arms before `case None:`. Keep their relative order, any capture bindings and the final catchall."
    return None


def _binary_message(absent: ast.match_case, present: ast.match_case, subject: str | None) -> str:
    checked = "(value := ...)" if subject is None else subject
    match absent.body[-1], present.body:
        case ast.Return() | ast.Raise() | ast.Continue() | ast.Break(), _:
            return (
                f"Use a guard clause, `if {checked} is None:` followed by the exit, then continue "
                "with the present value. Do not use `case None:` for an early exit."
            )
        case _, [ast.Pass()]:
            return f"Use `if {checked} is None:` for the absence branch, without `else:`."
        case ast.Pass(), _:
            return f"Use `if {checked} is not None:` for the present branch, without `else:`."
        case _ if subject is not None:
            return f"Use `if {subject} is not None:` for the present case and `else:` for absence."
        case _:
            return (
                "Use `if value is not None:` for the present case and `else:` for absence. "
                "Bind a lookup once with a walrus when needed."
            )


def _guards_presence(case: ast.match_case, subject: ast.expr, *, bind_on_present: bool = False) -> bool:
    match case.pattern, case.guard:
        case (
            ast.MatchAs(pattern=None, name=captured),
            ast.Compare(left=ast.Name(id=checked), ops=[ast.IsNot()], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[ast.IsNot()], comparators=[ast.Name(id=checked)]),
        ):
            pass
        case _:
            return False
    if bind_on_present and captured == checked:
        return True
    match subject:
        case ast.Name(id=name):
            return name == checked and captured in {None, checked}
        case _:
            return False


def _disjoint_from_none(pattern: ast.pattern, proven: frozenset[ast.expr]) -> bool:
    match pattern:
        case (
            ast.MatchSingleton(value=True | False)
            | ast.MatchSequence()
            | ast.MatchMapping()
            | ast.MatchValue(value=ast.Constant() | ast.UnaryOp() | ast.BinOp())
        ):
            return True
        case ast.MatchClass(cls=reference):
            return reference in proven
        case _:
            return False
