import ast
from collections import defaultdict
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredContracts, written_attribute_roots
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_MINIMUM_FIELDS: Final = 2
_PATH: Final = "tests/test_users.py"
_TEST: Final = (
    "from pydantic import BaseModel\n\nfrom app.users import UserStore\n\n\n"
    "class User(BaseModel):\n    id: int\n    name: str\n    email: str\n\n\n"
    "def rename(user: User, name: str) -> User: ...\n\n\n"
    "def test_a_new_name_keeps_the_rest(created: User) -> None:\n"
    '    renamed = rename(created, "Sara")\n\n'
)


class _SharedField(NamedTuple):
    assertion: ast.Assert
    left: ast.Name
    right: ast.Name
    field: str


class _ComparedPair(NamedTuple):
    first: _SharedField
    fields: AbstractSet[str]


@final
class PreferWholeModelComparison(ProjectRule):
    id = "prefer-whole-model-comparison"
    code = "SARJ873"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Compare two records of one Pydantic model as a whole instead of field by field.",
        rationale=(
            "`assert renamed.id == created.id` and `assert renamed.email == created.email` say that two fields stayed "
            "the same. An update that also clears a field no assertion names passes. One comparison "
            "with the earlier record checks every field, also the ones added later."
        ),
        remediation=(
            "Write `assert renamed == created` when nothing may change. Otherwise name the fields that do: "
            '`assert renamed == created.model_copy(update={"name": "Sara", "updated_at": renamed.updated_at})`.'
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a collected pytest test in which one block compares two or more fields with the same field of "
                "another local value (`assert a.x == b.x`, or `is`), and both values resolve to the same Pydantic model "
                "through an annotation, a constructor call or the return annotation of a function or method. Values of "
                "two different models, a model with its own `__eq__`, a dataclass, a value whose attributes the module "
                "assigns, a test that also compares both values as a whole and an assertion with a message are not reported."
            ),
            (
                "Two independent records can share some fields on purpose. `==` on the models does not check object identity, so keep an `is` that matters. Keep the field assertions there, or compare "
                "`model_dump(include={...})` of both. Keep an assertion on a literal value as well when both records could carry the same fault."
            ),
        ),
        examples={
            "field-by-field": RuleExample(
                title="Two fields are compared, the third can change unnoticed",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _TEST + '    assert renamed.name == "Sara"\n    assert renamed.id == created.id\n'
                    "    assert renamed.email == created.email\n"
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "whole-record": RuleExample(
                title="One comparison names the only change",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _TEST + '    assert renamed == created.model_copy(update={"name": "Sara"})\n'},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or not is_test_path(context.path):
            return []
        contracts = DeclaredContracts(context)
        written = written_attribute_roots(context.tree)
        return [
            _diagnostic(self.code, pair, context)
            for function in collected_tests(context.tree.body)
            for statements in statement_blocks(function.body)
            for pair in _compared_pairs(statements)
            if written.isdisjoint({pair.first.left.id, pair.first.right.id})
            and not any(_compares_whole(statement, pair) for statement in statements)
            and _has_one_model(pair, contracts)
        ]


def _compared_pairs(statements: Sequence[ast.stmt]) -> Iterator[_ComparedPair]:
    pairs: defaultdict[frozenset[str], list[_SharedField]] = defaultdict(list)
    for statement in statements:
        if (shared := _shared_field(statement)) is not None:
            pairs[frozenset({shared.left.id, shared.right.id})].append(shared)
    for first, *rest in pairs.values():
        fields = {first.field, *(shared.field for shared in rest)}
        if len(fields) >= _MINIMUM_FIELDS:
            yield _ComparedPair(first, fields)


def _shared_field(statement: ast.stmt) -> _SharedField | None:
    match statement:
        case ast.Assert(
            test=ast.Compare(
                left=ast.Attribute(value=ast.Name() as left, attr=field),
                ops=[ast.Eq() | ast.Is()],
                comparators=[ast.Attribute(value=ast.Name() as right, attr=other)],
            ),
            msg=None,
        ) if field == other and left.id != right.id:
            return _SharedField(statement, left, right, field)
        case _:
            return None


def _compares_whole(statement: ast.stmt, pair: _ComparedPair) -> bool:
    match statement:
        case ast.Assert(
            test=ast.Compare(left=ast.Name(id=left), ops=[ast.Eq()], comparators=[ast.Name(id=right)]),
        ):
            return {left, right} == {pair.first.left.id, pair.first.right.id}
        case _:
            return False


def _has_one_model(pair: _ComparedPair, contracts: DeclaredContracts) -> bool:
    model = contracts.value(pair.first.left)
    return (
        model is not None
        and model == contracts.value(pair.first.right)
        and contracts.inherits(model, MODEL_BASES)
        and not any(
            isinstance(member, ast.FunctionDef) and member.name == "__eq__" for member in model.declaration.body
        )
        and pair.fields <= contracts.model_fields(model, inherited=True).keys()
    )


def _diagnostic(code: str, pair: _ComparedPair, context: PythonFileContext) -> Diagnostic:
    assertion, left, right = pair.first.assertion, pair.first.left.id, pair.first.right.id
    return Diagnostic(
        context.path,
        assertion.lineno,
        assertion.col_offset + 1,
        code,
        f"These assertions compare {len(pair.fields)} fields of `{left}` with `{right}`; a change in a field that no assertion names goes unnoticed. "
        f"Compare the whole record: `assert {left} == {right}.model_copy(update={{...}})`, naming only the fields that changed.",
        severity=Severity.WARNING,
    )
