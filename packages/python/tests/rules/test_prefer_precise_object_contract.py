from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import check_source, main
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._local_source import LOCAL_SOURCE_CACHE_LIMIT, LocalSourceFacts
from sarj_python_lint.rules._opaque_contracts import OpaqueContractFacts
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_shallow_container_type_guard import NoShallowContainerTypeGuard
from sarj_python_lint.rules.no_shallow_record_type_guard import NoShallowRecordTypeGuard
from sarj_python_lint.rules.prefer_precise_object_contract import (
    PreferPreciseObjectContract,
    declared_object_contracts,
    has_explicit_opaque_boundary,
)
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import MappingShapeFacts


if TYPE_CHECKING:
    import ast


_IMPORTS = "from typing import Annotated, Literal, override\nfrom collections.abc import Callable\n"
_ANNOTATIONS = (
    ("bare", "object", 1),
    ("optional", "object | None", 1),
    ("collection", "list[object]", 1),
    ("mapping", "dict[str, object]", 1),
    ("callable", "Callable[[str], object]", 1),
    ("annotated", "Annotated[object, 'raw']", 1),
    ("metadata", "Annotated[str, object()]", 0),
    ("literal", "Literal['object']", 0),
    ("precise", "str | int", 0),
    ("quoted", "'object'", 1),
)
_OWNERS = (
    ("parameter", "def consume(value: {annotation}): ...\n", 1),
    ("return", "def consume() -> {annotation}: ...\n", 1),
    ("field", "class Contract:\n    value: {annotation}\n", 1),
    ("local", "def consume():\n    value: {annotation} = opaque\n", 0),
    ("override", "class Adapter(Base):\n    @override\n    def consume(self, value: {annotation}): ...\n", 0),
)


@dataclass(slots=True)
class _CallbackState:
    calls: int = 0
    visits: int = 0


def _unproven_boundaries(path: Path, source: str, *, session: AnalysisSession | None = None) -> list[ast.expr]:
    context = PythonFileContext(path, source, session)
    facts = MappingShapeFacts(context)
    if context.tree is None or facts.provenance.wildcard:
        return []
    opaque = OpaqueContractFacts(
        context, facts, local_source=LocalSourceFacts(source_inputs=context.session.source_inputs)
    )
    return [
        annotation
        for owner, annotation in declared_object_contracts(context, facts)
        if not has_explicit_opaque_boundary(owner, annotation, opaque, test_source=is_test_path(path))
    ]


@pytest.mark.parametrize(("kind", "annotation", "opaque"), _ANNOTATIONS, ids=[case[0] for case in _ANNOTATIONS])
@pytest.mark.parametrize(("owner", "template", "checked"), _OWNERS, ids=[case[0] for case in _OWNERS])
def test_object_contract_boundaries(
    *,
    kind: str,
    annotation: str,
    opaque: int,
    owner: str,
    template: str,
    checked: int,
) -> None:
    assert (
        len(_unproven_boundaries(Path("app/contract.py"), _IMPORTS + template.format(annotation=annotation)))
        == opaque * checked
    ), (kind, owner)


@pytest.mark.parametrize(
    "source",
    [
        "sentinel = object()\n",
        "class object: pass\ndef consume(value: object): ...\n",
        "def consume[object](value: object): ...\n",
        "class Container[object]:\n    value: object\n",
        "class Adapter:\n    def __eq__(self, other: object) -> bool: ...\n",
        "from pydantic import BaseModel, model_validator\nclass Model(BaseModel):\n    @model_validator(mode='before')\n    @classmethod\n    def parse(cls, value: object) -> object:\n        return value\n",
        "from pydantic import BaseModel\nclass Model(BaseModel):\n    value: int\ndef parse(raw: object) -> Model:\n    return Model.model_validate(raw)\n",
    ],
)
def test_retains_opaque_runtime_and_framework_boundaries(source: str) -> None:
    assert _unproven_boundaries(Path("app/contract.py"), source) == []


def test_loader_default_does_not_hide_object_contract() -> None:
    source = "import importlib\nfrom collections.abc import Callable\ndef call(import_module: Callable[[str], object] = importlib.import_module): ...\n"
    assert len(_unproven_boundaries(Path("app/contract.py"), source)) == 1


_ITERABLE_MODEL = (
    "from collections.abc import Iterable\nfrom pydantic import BaseModel\nclass Entry(BaseModel):\n    kid: str\n"
)
_ITERATED_VALIDATION = "def parse(values: Iterable[object]) -> None:\n    for item in values:\n        Entry.model_validate(item, from_attributes=True)\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(_ITERABLE_MODEL + _ITERATED_VALIDATION, 0, id="validated-elements"),
        pytest.param(
            _ITERABLE_MODEL.replace("from collections.abc import Iterable", "from typing import Iterable as Items")
            + _ITERATED_VALIDATION.replace("Iterable[object]", "Items[object]"),
            0,
            id="typing-import-alias",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + "type Items = Iterable[object]\n"
            + _ITERATED_VALIDATION.replace("Iterable[object]", "Items"),
            0,
            id="source-type-alias",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION.replace("model_validate(item,", "model_validate(obj=item,"),
            0,
            id="keyword-raw-input",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + "from pydantic import ValidationError\n"
            + "def parse(values: Iterable[object]) -> tuple[Entry, ...]:\n    entries: list[Entry] = []\n    for item in values:\n        try:\n            entry = Entry.model_validate(item, from_attributes=True)\n        except ValidationError:\n            continue\n        entries.append(entry)\n    return tuple(entries)\n",
            0,
            id="skip-malformed-attribute-backed-elements",
        ),
        pytest.param(
            _ITERABLE_MODEL + "def parse(values: Iterable[object]) -> None:\n    return\n",
            1,
            id="unused-input-is-not-validation",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + _ITERATED_VALIDATION.replace("        Entry", "        item.domain_only()\n        Entry"),
            1,
            id="unvalidated-domain-read-before-validation",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "        item.domain_only()\n",
            1,
            id="raw-element-still-not-a-domain-model",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + "def parse(values: Iterable[object]) -> object:\n    for item in values:\n        return item\n    return None\n",
            2,
            id="unvalidated-element-escapes",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION.replace("Entry.model_validate", "Unknown.model_validate"),
            1,
            id="unknown-model-provider",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + _ITERATED_VALIDATION.replace("        Entry", "        item = replacement\n        Entry"),
            1,
            id="rebound-element-does-not-validate-input",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + "def parse(values: Iterable[object]) -> None:\n    for item in values:\n        callbacks.append(lambda: Entry.model_validate(item))\n",
            1,
            id="deferred-element-escape",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "        callbacks.append(lambda: item.domain_only())\n",
            1,
            id="validated-element-also-escapes-through-lambda",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "    callbacks.append(lambda: values)\n",
            1,
            id="validated-iterator-also-escapes-through-lambda",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "        streams.append(item for _ in range(1))\n",
            1,
            id="validated-element-also-escapes-through-generator",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "    streams.append(values for _ in range(1))\n",
            1,
            id="validated-iterator-also-escapes-through-generator",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "    consume(item)\n",
            1,
            id="last-raw-element-escapes-after-loop",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "    values.domain_only()\n",
            1,
            id="unrelated-iterator-use",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + "def parse(values: Iterable[object]) -> None:\n    def later():\n        for item in values:\n            Entry.model_validate(item)\n    callbacks.append(later)\n",
            1,
            id="deferred-iterator-escape",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION.replace("        Entry", "        if False:\n            Entry"),
            1,
            id="unreachable-validation",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + _ITERATED_VALIDATION.replace("values: Iterable[object]", "values: Iterable[object], other: object"),
            1,
            id="unrelated-object-contract-remains",
        ),
        pytest.param(
            _ITERABLE_MODEL + _ITERATED_VALIDATION + "    for item in values:\n        consume(item)\n",
            1,
            id="every-input-use-needs-validation",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + _ITERATED_VALIDATION.replace("model_validate(item, from_attributes=True)", "model_validate_json(item)"),
            1,
            id="json-parser-needs-text-input",
        ),
        pytest.param(
            _ITERABLE_MODEL
            + _ITERATED_VALIDATION.replace(
                "model_validate(item, from_attributes=True)", "model_validate(*items, obj=item)"
            ),
            1,
            id="ambiguous-validation-arguments",
        ),
        pytest.param(
            _ITERABLE_MODEL.replace("import Iterable", "import Sequence")
            + _ITERATED_VALIDATION.replace("Iterable[object]", "Sequence[object]"),
            1,
            id="no-general-collection-exception",
        ),
        pytest.param(
            _ITERABLE_MODEL + "class Iterable[T]: pass\n" + _ITERATED_VALIDATION,
            1,
            id="shadowed-iterable-provider",
        ),
    ],
)
def test_source_proven_iterable_model_validation(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        pytest.param(
            "from typing import NoReturn\ndef halt(message: str) -> NoReturn:\n    raise SystemExit(message)\n",
            0,
            id="real-nonreturning-helper",
        ),
        pytest.param("def halt(message):\n    raise ValueError(message)\n", 0, id="body-proof-without-annotation"),
        pytest.param(
            "from typing import NoReturn\ndef halt(message: str) -> NoReturn:\n    return None\n",
            1,
            id="annotation-does-not-prove-rejection",
        ),
        pytest.param(
            "def halt(message):\n    if message:\n        return None\n    raise ValueError(message)\n",
            1,
            id="early-return-path",
        ),
        pytest.param("async def halt(message):\n    raise ValueError(message)\n", 1, id="unawaited-async-helper"),
        pytest.param("@decorate\ndef halt(message):\n    raise ValueError(message)\n", 1, id="decorated-helper"),
        pytest.param(
            "def halt(message):\n    yield message\n    raise ValueError(message)\n", 1, id="generator-is-not-rejection"
        ),
        pytest.param(
            "def halt(message):\n    raise ValueError(message)\nhalt = replacement\n", 1, id="provider-rebound"
        ),
        pytest.param(
            "def halt(message):\n    try:\n        raise ValueError(message)\n    finally:\n        return None\n",
            1,
            id="finally-suppresses-raise",
        ),
        pytest.param(
            "def halt(message):\n    def local():\n        return message\n    raise ValueError(message)\n",
            0,
            id="nested-return-is-not-helper-return",
        ),
    ],
)
def test_rejecting_helper_requires_stable_source_and_no_return_path(
    tmp_path: Path, provider: str, expected: int
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nrequires-python = '>=3.14'\n")
    (tmp_path / "support.py").write_text(provider)
    source = "from support import halt\ndef parse(value: object) -> str:\n    if not isinstance(value, str):\n        halt('not text')\n    return value\n"
    path = tmp_path / "app.py"
    path.write_text(source)
    assert len(_unproven_boundaries(path, source)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("type Recursive = list[Recursive | object]\ndef parse(value: Recursive): ...\n", 1),
        ("type Recursive = list[Recursive]\ndef parse(value: Recursive): ...\n", 0),
        ("type Alias = object\ndef parse[Alias](value: Alias): ...\n", 0),
        ("type Alias = object\ndef parse(value: Alias): ...\n", 1),
        ("type Alias = object\ndef outer():\n    class Alias: pass\n    def consume(value: Alias): ...\n", 0),
        ("type Alias = object\ndef consume[object](value: Alias): ...\n", 1),
    ],
)
def test_recursive_and_shadowed_aliases(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contract.py"), source)) == expected


def test_branching_recursive_alias_does_not_repeat_its_subtree(monkeypatch: pytest.MonkeyPatch) -> None:
    callback_state = _CallbackState(calls=0)
    original = AnnotationSemantics.parse

    def measured(annotation: ast.expr | None) -> ast.expr | None:
        callback_state.calls += 1
        assert callback_state.calls < 128, "Recursive alias traversal exceeds a bounded parse budget"
        return original(annotation)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- interception counts shared parser calls; injection would bypass the traversal under test.
        AnnotationSemantics, "parse", staticmethod(measured)
    )
    source = "sentinel = object()\ntype Node = str | tuple[Node, Node]\ndef consume(value: Node) -> None: ...\n"
    assert _unproven_boundaries(Path("app/contract.py"), source) == []


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("from typing import final", 0),
        ("from typing_extensions import final", 0),
        ("from custom import final", 1),
    ],
)
def test_final_model_retains_raw_validation_boundary(provider: str, expected: int) -> None:
    source = f"{provider}\nfrom pydantic import BaseModel\n@final\nclass Payload(BaseModel):\n    value: int\ndef parse(raw: object) -> Payload:\n    return Payload.model_validate(raw)\n"
    assert len(_unproven_boundaries(Path("app/contract.py"), source)) == expected


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        ("Payload.model_validate(raw)", 0),
        ("Payload.model_validate(obj=raw)", 0),
        ("Payload.model_validate(obj=raw, strict=True)", 0),
        ("Payload.model_validate_json(raw)", 1),
        ("Payload.model_validate_json(json_data=raw)", 1),
        ("Payload.model_validate(*args, obj=raw)", 1),
        ("Payload.model_validate(obj=raw, **options)", 1),
        ("Payload.model_validate(other, obj=raw)", 1),
    ],
)
def test_raw_validation_requires_a_proven_object_argument(call: str, expected: int) -> None:
    source = (
        "from pydantic import BaseModel\nclass Payload(BaseModel):\n    id: int\n"
        f"def parse(raw: object, args, options, other) -> Payload:\n    return {call}\n"
    )
    assert len(_unproven_boundaries(Path("app/contract.py"), source)) == expected


@pytest.mark.parametrize(
    "header",
    ["@override\ndef consume(value: object): ...", "def __eq__(value: object): ..."],
)
def test_module_functions_do_not_inherit_framework_contracts(header: str) -> None:
    assert len(_unproven_boundaries(Path("app/contract.py"), _IMPORTS + header)) == 1


def test_unrelated_local_object_name_does_not_hide_a_public_contract() -> None:
    source = "def unrelated(object): ...\ndef consume(value: object): ...\n"
    assert len(_unproven_boundaries(Path("app/contract.py"), source)) == 1


def test_unrelated_local_wrapper_name_does_not_change_annotation_metadata() -> None:
    source = (
        "from typing import Annotated\ndef unrelated(Annotated): ...\ndef consume(value: Annotated[str, object]): ...\n"
    )
    assert _unproven_boundaries(Path("app/contract.py"), source) == []


def test_acyclic_alias_graph_is_visited_once_per_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    callback_state = _CallbackState(visits=0)
    original = AnnotationSemantics.parse

    def measured(annotation: ast.expr | None) -> ast.expr | None:
        callback_state.visits += 1
        assert callback_state.visits < 128, "Shared alias definitions must not expand exponentially"
        return original(annotation)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count the real shared parser calls to bound alias expansion.
        AnnotationSemantics, "parse", staticmethod(measured)
    )
    source = "sentinel = object()\ntype A0 = str\n"
    source += "".join(f"type A{index} = tuple[A{index - 1}, A{index - 1}]\n" for index in range(1, 13))
    source += "def consume(value: A12): ...\n"
    assert _unproven_boundaries(Path("app/contract.py"), source) == []


def test_object_contract_blocks_until_fixed_or_exactly_suppressed(tmp_path: Path) -> None:
    path = tmp_path / "contracts.py"
    source = "def consume() -> object:\n    return 'ready'\n"
    path.write_text(source)
    findings = PreferPreciseObjectContract().check(path, source)
    assert [finding.severity for finding in findings] == [Severity.ERROR]
    assert main(["check", "--rule", PreferPreciseObjectContract.id, str(path)]) == 1
    path.write_text(source.replace("-> object", "-> str"))
    assert main(["check", "--rule", PreferPreciseObjectContract.id, str(path)]) == 0
    path.write_text(source.replace(" -> object:", " -> object:  # sarj-noqa: SARJ528 -- explicit compatibility result"))
    assert main(["check", "--rule", PreferPreciseObjectContract.id, str(path)]) == 0


@pytest.mark.parametrize("guard", ["TypeGuard", "TypeIs"])
@pytest.mark.parametrize("module", ["typing", "typing_extensions"])
@pytest.mark.parametrize(
    ("imports", "target", "checked"),
    [
        ("", "dict[object, object]", "dict"),
        ("", "list[object]", "list"),
        ("", "set[object]", "set"),
        ("", "frozenset[object]", "frozenset"),
        ("", "tuple[object, ...]", "tuple"),
        ("from collections.abc import Mapping\n", "Mapping[object, object]", "Mapping"),
        ("", "dict['object', 'object']", "dict"),
    ],
)
def test_shallow_refinement_contracts_agree_with_container_and_record_rules(
    guard: str, module: str, imports: str, target: str, checked: str
) -> None:
    source = (
        f"from {module} import {guard}\n{imports}"
        f"def identifies(value: object) -> {guard}[{target}]:\n"
        f"    return isinstance(value, {checked})\n"
    )

    assert (
        check_source(
            [NoShallowContainerTypeGuard(), NoShallowRecordTypeGuard(), PreferPreciseObjectContract()],
            Path("app/guards.py"),
            source,
        )
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        "from typing import TypeGuard\ndef identifies(value: object, context: object) -> TypeGuard[str]:\n    return isinstance(value, str)\n",
        "from typing import TypeIs\ndef identifies(value: object, *, context: object) -> TypeIs[str]:\n    return isinstance(value, str)\n",
        "from typing import TypeGuard\nclass Guard:\n    def identifies(self, value: object, context: object) -> TypeGuard[str]:\n        return isinstance(value, str)\n",
        "from typing import TypeIs\nclass Guard:\n    @staticmethod\n    def identifies(value: object, context: object) -> TypeIs[str]:\n        return isinstance(value, str)\n",
        "from typing import TypeGuard\nclass Guard:\n    @classmethod\n    def identifies(cls, value: object, context: object) -> TypeGuard[str]:\n        return isinstance(value, str)\n",
    ],
)
def test_only_guarded_object_input_is_exempt(source: str) -> None:
    [finding] = _unproven_boundaries(Path("app/guards.py"), source)
    line = source.splitlines()[finding.lineno - 1]
    assert line[finding.col_offset :].startswith("object)") or line[finding.col_offset :].startswith("object,")
    assert "context: " in line[: finding.col_offset]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("from typing import TypeGuard", "from custom import TypeGuard", 1),
        ("value: object", "value: list[object]", 0),
        ("dict[object, object]", "dict[str, object]", 0),
        ("isinstance(value, dict)", "isinstance(other, dict)", 0),
        ("isinstance(value, dict)", "isinstance(value, list)", 0),
        ("isinstance(value, dict)", "bool(value)", 0),
        ("isinstance(value, dict)", "isinstance(value, dict) and bool(value)", 0),
        ("dict[object, object]", "tuple[object]", 0),
        ("    return", "    value = other\n    return", 0),
        ("def identifies", "@unknown\ndef identifies", 0),
        ("def identifies", "def identifies", 0),
    ],
)
def test_refinement_slots_defer_guard_soundness_without_exempting_unknown_guard_symbols(
    old: str, new: str, expected: int
) -> None:
    source = "from typing import TypeGuard\ndef identifies(value: object) -> TypeGuard[dict[object, object]]:\n    return isinstance(value, dict)\n"
    assert len(_unproven_boundaries(Path("app/guards.py"), source.replace(old, new))) == expected


@pytest.mark.parametrize(
    "header",
    [
        "from pydantic import RootModel",
        "from pydantic.root_model import RootModel",
        "from pydantic import RootModel as Root",
        "import pydantic",
    ],
)
@pytest.mark.parametrize("argument", ["raw", "obj=raw"])
def test_root_model_validation_retains_raw_input(header: str, argument: str) -> None:
    base = "Root" if " as Root" in header else "pydantic.RootModel" if header == "import pydantic" else "RootModel"
    source = (
        f"{header}\nfrom pydantic import JsonValue\n"
        f"class Payload({base}[JsonValue]):\n    pass\n"
        f"def parse(raw: object) -> JsonValue:\n    return Payload.model_validate({argument}).root\n"
    )
    assert _unproven_boundaries(Path("app/parse.py"), source) == []


def test_unproven_root_model_keeps_object_diagnostic() -> None:
    source = (
        "from custom import RootModel\n"
        "class Payload(RootModel[str]):\n    pass\n"
        "def parse(raw: object) -> str:\n    return Payload.model_validate(raw).root\n"
    )
    assert len(_unproven_boundaries(Path("app/parse.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def choose(kind: type[object]) -> None: ...\n",
        "from typing import Type\nclass Contract:\n    kind: Type[object]\n",
        "import builtins as b\ndef choose(kind: b.type[b.object]) -> None: ...\n",
        "def __getattr__(name: str) -> object:\n    raise AttributeError(name)\n",
        "from typing import TypeIs\ndef values(value: object) -> TypeIs[list[object] | tuple[object, ...]]:\n    return isinstance(value, list | tuple)\n",
    ],
)
def test_universal_runtime_and_refinement_contracts_keep_honest_unknown_values(source: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def choose(kind: type[object], payload: object) -> object: ...\n", 2),
        ("def choose(kind: type[list[object]]) -> None: ...\n", 1),
        ("from custom import type\ndef choose(kind: type[object]) -> None: ...\n", 1),
        ("class Proxy:\n    def __getattr__(self, name: str) -> object: ...\n", 1),
        ("def outer():\n    def __getattr__(name: str) -> object: ...\n", 1),
        ("def __getattr__(name: object) -> object: ...\n", 1),
        ("def __getattr__(name: str, *, context: object) -> object: ...\n", 2),
    ],
)
def test_runtime_contract_exemptions_do_not_cover_other_object_contracts(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


_GUARD = (
    "from typing import TypeGuard\n"
    "def is_mapping(value: object) -> TypeGuard[dict[str, object]]:\n"
    "    return isinstance(value, dict) and all(isinstance(key, str) for key in value)\n"
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _GUARD + "def legacy_id(value: object) -> str | None:\n"
            "    if is_mapping(value):\n"
            "        candidate = value.get('id')\n"
            "    else:\n"
            "        candidate = getattr(value, 'id', None)\n"
            "    return candidate if isinstance(candidate, str) else None\n",
            0,
        ),
        (
            _GUARD + "def legacy_id(value: object) -> str | None:\n"
            "    record_owned_value(value)\n"
            "    if is_mapping(value):\n"
            "        candidate = value.get('id')\n"
            "        return candidate if isinstance(candidate, str) else None\n"
            "    return None\n",
            1,
        ),
        (
            (
                "def count(value: object) -> int:\n"
                "    match value:\n"
                "        case str():\n"
                "            return len(value)\n"
                "    return 0\n"
            ),
            0,
        ),
        (
            (
                "def count(value: object) -> int:\n"
                "    match value:\n"
                "        case str() | object():\n"
                "            return len(value)\n"
                "    return 0\n"
            ),
            1,
        ),
        (
            (
                "def content_type(value: object) -> str | None:\n"
                "    match value:\n"
                "        case None | str():\n"
                "            return value\n"
                "        case _:\n"
                "            raise TypeError\n"
            ),
            0,
        ),
        (
            (
                "from pydantic import TypeAdapter as Adapter\n"
                "def parse(value: object) -> int:\n"
                "    adapter = Adapter(int)\n"
                "    return adapter.validate_python(value)\n"
            ),
            0,
        ),
        (
            (
                "from pydantic import TypeAdapter\n"
                "def parse(value: object) -> int:\n"
                "    record_owned_value(value)\n"
                "    return TypeAdapter(int).validate_python(value)\n"
            ),
            1,
        ),
        (
            (
                "from application import TypeAdapter\n"
                "def parse(value: object) -> int:\n"
                "    return TypeAdapter(int).validate_python(value)\n"
            ),
            1,
        ),
    ],
)
def test_checks_require_a_source_proven_boundary(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                "import json\nfrom pydantic import ValidationError\nfrom pytest import raises\n"
                "def check_failing_case(key: str, value: object) -> None:\n"
                "    payload = {'count': 0}\n"
                "    payload[key] = value\n"
                "    with raises(ValidationError):\n"
                "        Entry.model_validate_json(json.dumps(payload))\n"
            ),
            0,
        ),
        (
            (
                "from pytest import raises\n"
                "def check_failing_case(value: object) -> None:\n"
                "    with raises(TypeError):\n"
                "        Entry(value)\n"
            ),
            0,
        ),
        (
            (
                "from harness import raises\n"
                "def check_failing_case(value: object) -> None:\n"
                "    with raises(TypeError):\n"
                "        Entry(value)\n"
            ),
            1,
        ),
        (
            (
                "from fastapi.testclient import TestClient\n"
                "def test_rejection(client: TestClient, credential: dict[str, object]) -> None:\n"
                "    result = client.post('/hooks', json={'credential': credential})\n"
                "    assert result.status_code == 422\n"
            ),
            0,
        ),
        (
            (
                "from fastapi.testclient import TestClient\n"
                "def test_creation(client: TestClient, payload: dict[str, object]) -> None:\n"
                "    result = client.post('/hooks', json=payload)\n"
                "    assert result.status_code == 200\n"
            ),
            1,
        ),
        ("def fake_query(*args: object, **kwargs: object) -> Rows:\n    return Rows()\n", 0),
        ("def fake_query(*args: object) -> Rows:\n    return Rows(*args)\n", 1),
        (
            (
                "from httpx import AsyncClient\n"
                "async def test_rejection(client: AsyncClient, payload: dict[str, object]) -> None:\n"
                "    response = await client.post('/items', json=payload)\n"
                "    assert response.status_code == 422\n"
            ),
            0,
        ),
        (
            (
                "from pytest import MonkeyPatch\n"
                "def install(monkeypatch: MonkeyPatch) -> None:\n"
                "    def fake(request: object) -> int:\n"
                "        return 1\n"
                "    monkeypatch.setattr(client, 'request', fake)\n"
            ),
            0,
        ),
        (
            (
                "from app import MonkeyPatch\n"
                "def install(monkeypatch: MonkeyPatch) -> None:\n"
                "    def fake(request: object) -> int:\n"
                "        return 1\n"
                "    monkeypatch.setattr(client, 'request', fake)\n"
            ),
            1,
        ),
        (
            (
                "import sys\n"
                "def record(frame: Frame, event: str, argument: object) -> None:\n"
                "    inspect(frame, event)\n"
                "sys.setprofile(record)\n"
            ),
            0,
        ),
        (
            (
                "import sys\n"
                "def record(frame: Frame, event: str, argument: object) -> None:\n"
                "    store_owned_value(argument)\n"
                "sys.setprofile(record)\n"
            ),
            1,
        ),
        ("from loguru import logger\ndef emit(**kwargs: object) -> None:\n    logger.info('ready', **kwargs)\n", 0),
        ("from app import logger\ndef emit(**kwargs: object) -> None:\n    logger.info('ready', **kwargs)\n", 1),
        (
            (
                "from pytest import raises\n"
                "def check_failing_case(value: object) -> None:\n"
                "    record_owned_value(value)\n"
                "    with raises(TypeError):\n"
                "        Entry(value)\n"
            ),
            1,
        ),
        ("class FakeContext:\n    executor: object = object()\n", 0),
        ("class FakeContext:\n    executor: object = create_executor()\n", 1),
    ],
)
def test_keeps_deliberately_opaque_negative_inputs_and_sentinels(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("tests/test_contract.py"), source)) == expected


@pytest.mark.parametrize(
    "source",
    [
        _GUARD
        + "def require(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\n",
        _GUARD
        + "def pick(value: object) -> object:\n    if not is_mapping(value):\n        return None\n    return value.get('item')\n",
        "def require(value: object) -> list[object]:\n    if not isinstance(value, list):\n        raise ValueError\n    return value\n",
        "def require(value: object) -> list[object]:\n    if not isinstance(value, list) or not value:\n        return []\n    return value\n",
        _GUARD
        + "def keys(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        return {}\n    return {key: item for key, item in value.items()}\n",
        _GUARD
        + "def keys(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    result: dict[str, object] = {}\n    for key, item in value.items():\n        result[key] = item\n    return result\n",
        "def text(value: object) -> bool:\n    return isinstance(value, str) and bool(value)\n",
        "def render(value: object) -> str:\n    return repr(value)\n",
        "def number(value: object) -> float | None:\n    match value:\n        case int() | float():\n            return float(value)\n        case _:\n            return None\n",
    ],
)
def test_source_proven_raw_validation_and_opaque_interop_boundaries(source: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _GUARD
            + "def require(value: object, context: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\n",
            1,
        ),
        (
            _GUARD
            + "def require(value: object) -> object:\n    if not is_mapping(value):\n        raise ValueError\n    return factory()\n",
            1,
        ),
        (
            _GUARD
            + "def require(value: object) -> object:\n    if not is_mapping(value):\n        raise ValueError\n    return value\n",
            1,
        ),
        ("def factory(value: object) -> object:\n    return value\n", 2),
        ("def factory(value: object) -> object:\n    check(value)\n    return factory_result()\n", 2),
        (
            "def false_guard(value: object) -> bool:\n    return True\ndef require(value: object) -> dict[str, object]:\n    if not false_guard(value):\n        raise ValueError\n    return value\n",
            3,
        ),
    ],
)
def test_raw_boundary_proof_does_not_hide_independent_domain_erasure(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    "source",
    [
        "import json\ndef parse(text: str) -> object:\n    return json.loads(text)\n",
        "from httpx import Response\ndef parse(response: Response) -> dict[str, object]:\n    return response.json()\n",
        "from json import loads as decode\ndef parse(text: str) -> object:\n    return decode(text)\n",
        "import tomllib\ndef parse(text: str) -> object:\n    return tomllib.loads(text)\n",
        "import json\ndef parse(text: str) -> object:\n    result: object = json.loads(text)\n    return result\n",
        "import json\ndef parse(decoder: json.JSONDecoder, text: str) -> object:\n    result: tuple[object, int] = decoder.raw_decode(text)\n    return result[0]\n",
        "import json\n_DECODER = json.JSONDecoder()\ndef parse(text: str) -> object:\n    result: tuple[object, int] = _DECODER.raw_decode(text)\n    return result[0]\n",
        "import ast\n_MISSING = object()\ndef parse(node: ast.expr) -> object:\n    try:\n        return ast.literal_eval(node)\n    except ValueError:\n        return _MISSING\n",
    ],
)
def test_import_proven_parser_and_decoder_outputs_keep_raw_runtime_contracts(source: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from custom import loads\ndef parse(text: str) -> object:\n    return loads(text)\n",
        "from custom import Response\ndef parse(response: Response) -> dict[str, object]:\n    return response.json()\n",
        "import json\njson = custom\ndef parse(text: str) -> object:\n    return json.loads(text)\n",
        "from custom import JSONDecoder\ndef parse(decoder: JSONDecoder, text: str) -> object:\n    return decoder.raw_decode(text)[0]\n",
        "import json\ndef parse(text: str) -> object:\n    payload = json.loads(text)\n    return Payload(payload)\n",
    ],
)
def test_unproven_parsers_and_domain_constructors_still_need_precise_outputs(source: str) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    ("guard_source", "expected"),
    [
        (_GUARD, 0),
        (_GUARD + "is_mapping = replacement\n", 2),
        (_GUARD + "def is_mapping(value):\n    return True\n", 2),
        (_GUARD.replace("from typing import TypeGuard", "from custom import TypeGuard"), 2),
        (
            _GUARD.replace("from typing import TypeGuard", "import typing\ntyping.TypeGuard = replacement").replace(
                " -> TypeGuard[", " -> typing.TypeGuard["
            ),
            2,
        ),
        (_GUARD.replace("def is_mapping", "def is_mapping[TypeGuard]"), 2),
        (_GUARD + "def unrelated(is_mapping):\n    return is_mapping\n", 0),
    ],
)
def test_imported_raw_guard_requires_its_actual_unrebound_typing_contract(
    tmp_path: Path, guard_source: str, expected: int
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nrequires-python = '>=3.14'\n")
    (tmp_path / "guards.py").write_text(guard_source)
    source = (
        "from guards import is_mapping as accepts\n"
        "def require(value: object) -> dict[str, object]:\n"
        "    if not accepts(value):\n        raise ValueError\n    return value\n"
    )
    path = tmp_path / "app.py"
    path.write_text(source)
    assert len(_unproven_boundaries(path, source)) == expected


@pytest.mark.parametrize(
    "condition", ["type(value) is not str", "type(value) != str", "str is not type(value)", "not (type(value) is str)"]
)
def test_exact_builtin_type_rejection_is_a_raw_validation_boundary(condition: str) -> None:
    source = f"def require(value: object) -> str:\n    if {condition}:\n        raise ValueError\n    return value\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


def test_imported_builtin_type_and_target_aliases_preserve_rejection_proof() -> None:
    source = "from builtins import type as runtime_type, str as Text\ndef require(value: object) -> str:\n    if runtime_type(value) is not Text:\n        raise ValueError\n    return value\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "from custom import type\ndef require(value: object) -> str:\n    if type(value) is not str:\n        raise ValueError\n    return value\n",
            1,
        ),
        ("def render(value: object) -> str:\n    value.domain_only()\n    return repr(value)\n", 1),
        ("def render(value: object) -> str:\n    arbitrary(value)\n    return repr(value)\n", 1),
        (
            "def require(value: object) -> list[object]:\n    value.domain_only()\n    if not isinstance(value, list):\n        raise ValueError\n    return value\n",
            2,
        ),
        (
            "def require(value: object, enabled: bool) -> list[object]:\n    if enabled:\n        if not isinstance(value, list):\n            raise ValueError\n    return value\n",
            2,
        ),
    ],
)
def test_raw_boundary_proof_cannot_be_borrowed_from_unrelated_or_late_operations(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    "source",
    [
        _GUARD
        + "def require(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    result = DomainFactory()\n    result['item'] = value.get('item')\n    return result\n",
        _GUARD
        + "def require(value: object) -> object:\n    if not is_mapping(value):\n        raise ValueError\n    result = DomainFactory()\n    result['item'] = value.get('item')\n    return result\n",
        _GUARD
        + "def require(value: object) -> object:\n    if not is_mapping(value):\n        raise ValueError\n    result = {}\n    result['item'] = value.get('item')\n    return result\n",
        _GUARD
        + "def require(value: object) -> object:\n    if not is_mapping(value):\n        raise ValueError\n    return {key: item for key, item in value.items()}\n",
        "def require(value: object) -> object:\n    if not isinstance(value, str):\n        raise ValueError\n    return value[0]\n",
        "from typing import TypeGuard\ndef texts(value: object) -> TypeGuard[dict[str, str]]:\n    return isinstance(value, dict) and all(isinstance(key, str) and isinstance(item, str) for key, item in value.items())\ndef require(value: object) -> object:\n    if not texts(value):\n        raise ValueError\n    return value.get('item')\n",
        "from typing import TypeGuard\ndef numbers(value: object) -> TypeGuard[list[int]]:\n    return isinstance(value, list) and all(isinstance(item, int) for item in value)\ndef require(value: object) -> object:\n    if not numbers(value):\n        raise ValueError\n    return value[0]\n",
        "from typing import TypeIs\ndef numbers(value: object) -> TypeIs[dict[object, int]]:\n    return isinstance(value, dict) and all(isinstance(item, int) for item in value.values())\ndef require(value: object) -> object:\n    if not numbers(value):\n        raise ValueError\n    return value.get('item')\n",
    ],
)
def test_raw_provenance_cannot_erase_known_domain_factories_or_precise_children(source: str) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("initializer", ["{}", "dict()"])
def test_only_a_proven_raw_container_can_carry_unknown_projected_values(initializer: str) -> None:
    source = (
        _GUARD
        + f"def require(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    result = {initializer}\n    result['item'] = value.get('item')\n    return result\n"
    )
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from collections.abc import Mapping\ndef text(table: Mapping[str, object]) -> str:\n    value = table.get('name')\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n",
        "from collections.abc import Mapping\ndef text(table: Mapping[str, object]) -> str | None:\n    value = table.get('name')\n    return value if isinstance(value, str) else None\n",
        "from collections.abc import Mapping\ndef items(table: Mapping[str, object]) -> list[object]:\n    value = table['items']\n    if not isinstance(value, list):\n        raise ValueError\n    return value\n",
        _GUARD
        + "def table(raw: dict[str, object]) -> dict[str, object]:\n    value = raw.get('table')\n    if not is_mapping(value):\n        return {}\n    return value\n",
        _GUARD
        + "def table(value: object) -> dict[str, object] | bool:\n    if isinstance(value, bool):\n        return value\n    if is_mapping(value) and all(isinstance(key, str) for key in value):\n        return {key: item for key, item in value.items()}\n    raise ValueError\n",
        _GUARD
        + "def render(value: object) -> str:\n    return str(value.get('name')) if is_mapping(value) else 'missing'\n",
        _GUARD
        + "def table(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\ndef wrapper(value: object) -> dict[str, object]:\n    result = table(value)\n    return result\n",
        _GUARD
        + "def table(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\ndef wrapper(value: object) -> object:\n    return table(value).get('item')\n",
        _GUARD
        + "def table(label: str, value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError(label)\n    return value\ndef wrapper(value: object) -> dict[str, object]:\n    result = table('raw', value=value)\n    return result\n",
        "from pydantic import RootModel\nclass Model(RootModel[list[str]]): pass\ndef parse(value: object) -> list[str]:\n    return Model.model_validate(value).root\ndef wrapper(value: object) -> list[str]:\n    result = parse(value)\n    return result\n",
    ],
)
def test_raw_projection_acceptance_and_source_validator_delegation(source: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "from collections.abc import Mapping\ndef text(table: Mapping[str, object], other: object) -> str:\n    value = table.get('name')\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n",
            1,
        ),
        (
            "def factory(table: dict[str, object]) -> object:\n    return Domain(table.get('name'))\n",
            2,
        ),
        (
            "def text(table: dict[str, object]) -> object:\n    value = table.get('name')\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n",
            1,
        ),
        (
            "def text(table: dict[str, object]) -> object:\n    value = table.get('name')\n    return value if isinstance(value, str) else None\n",
            1,
        ),
        (
            "def flag(table: dict[str, object]) -> object:\n    value = table.get('flag')\n    return value if isinstance(value, bool) else None\n",
            1,
        ),
        (
            "def text(table: dict[str, str]) -> object:\n    value = table.get('name')\n    return value if isinstance(value, str) else None\n",
            1,
        ),
        (
            "def number(values: list[int]) -> object:\n    value = values[0]\n    if not isinstance(value, int):\n        raise ValueError\n    return value\n",
            1,
        ),
        (
            "def pretend(value: object) -> bool:\n    return True\ndef wrapper(value: object) -> str:\n    pretend(value)\n    return 'constant'\n",
            2,
        ),
        (
            "def accepts_text(value: str) -> bool:\n    return isinstance(value, str)\ndef wrapper(value: object) -> bool:\n    return accepts_text(value)\n",
            1,
        ),
        (
            "def first(value: object) -> object:\n    return second(value)\ndef second(value: object) -> object:\n    return first(value)\n",
            4,
        ),
        (
            "def require(value: object) -> str:\n    alias = value\n    alias.domain_only()\n    if not isinstance(alias, str):\n        raise ValueError\n    return alias\n",
            1,
        ),
        (
            _GUARD
            + "def table(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\ndef wrapper(value: object) -> object:\n    return table(value)\n",
            1,
        ),
    ],
)
def test_raw_projection_and_delegation_do_not_erase_known_or_unrelated_domains(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        (
            _GUARD
            + "def require(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\n",
            0,
        ),
        (
            _GUARD
            + "def require(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\nrequire = replacement\n",
            2,
        ),
        ("def require(value: object) -> dict[str, object]:\n    return Domain(value)\n", 2),
        ("def require(value: object) -> dict[str, object]:\n    return require(value)\n", 2),
    ],
)
def test_imported_validator_delegation_requires_stable_actual_source(
    tmp_path: Path, provider: str, expected: int
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nrequires-python = '>=3.14'\n")
    (tmp_path / "validators.py").write_text(provider)
    source = "from validators import require\ndef wrapper(value: object) -> dict[str, object]:\n    result = require(value)\n    return result\n"
    path = tmp_path / "app.py"
    path.write_text(source)
    assert len(_unproven_boundaries(path, source)) == expected


@pytest.mark.parametrize(
    "expression",
    ["table(known())", "table(known()).get('name')", "table(DomainFactory()).get('name')"],
)
def test_delegated_result_requires_raw_actual_inputs(expression: str) -> None:
    source = (
        _GUARD
        + "def table(value: object) -> dict[str, object]:\n    if not is_mapping(value):\n        raise ValueError\n    return value\n"
        + "def known() -> dict[str, str]:\n    return {'name': 'known'}\n"
        + f"def erased() -> object:\n    return {expression}\n"
    )
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    ("arguments", "returned"), [("raw, {'known': 'text'}", "second"), ("{'known': 'text'}, raw", "first")]
)
def test_independent_raw_argument_cannot_lend_another_argument_opaque_provenance(arguments: str, returned: str) -> None:
    source = f"def pick(first: object, second: object) -> dict[str, object]:\n    if not isinstance(first, dict):\n        raise ValueError\n    if not isinstance(second, dict):\n        raise ValueError\n    return {returned}\ndef erased(raw: object) -> dict[str, object]:\n    return pick({arguments})\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


def test_independent_native_parser_output_can_delegate_without_raw_input() -> None:
    source = "import json\ndef parse(text: str) -> object:\n    return json.loads(text)\ndef wrapper(text: str) -> object:\n    return parse(text)\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("iterator", "target", "returned", "expected"),
    [
        ("values", "name", "name", 1),
        ("values.keys()", "name", "name", 1),
        ("values.items()", "name, value", "name", 1),
        ("values.items()", "name, value", "value", 0),
        ("values.values()", "value", "value", 0),
        ("values.items()", "pair", "pair[0]", 1),
        ("values.items()", "pair", "pair[1]", 0),
    ],
)
def test_mapping_iteration_preserves_known_keys_and_unknown_values(
    iterator: str, target: str, returned: str, expected: int
) -> None:
    source = f"def pick(values: dict[str, object]) -> object:\n    if not isinstance(values, dict):\n        raise ValueError\n    for {target} in {iterator}:\n        return {returned}\n    return None\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    ("iterator", "target", "returned"),
    [("values", "name", "name"), ("values.keys()", "name", "name"), ("values.items()", "name, item", "name")],
)
def test_refined_mapping_keys_keep_their_precise_guard_contract(iterator: str, target: str, returned: str) -> None:
    source = (
        _GUARD
        + f"def pick(values: object) -> object:\n    if not is_mapping(values):\n        raise ValueError\n    for {target} in {iterator}:\n        return {returned}\n    return None\n"
    )
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("call", ["str(value, 'utf8')", "type(value, (), {})"])
def test_builtin_decode_and_class_factory_inputs_are_not_universal(call: str) -> None:
    source = f"def consume(value: object):\n    return {call}\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    "mutation",
    [
        "require.__code__ = replacement.__code__\n",
        "globals()['require'] = replacement\n",
        "def install():\n    global require\n    require = replacement\ninstall()\n",
    ],
)
def test_mutated_local_validator_cannot_lend_its_previous_contract(mutation: str) -> None:
    source = (
        "def require(value: object) -> str:\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n"
        + mutation
        + "def wrapper(value: object) -> str:\n    return require(value)\n"
    )
    assert any(
        finding.lineno == len(source.splitlines()) - 1
        for finding in _unproven_boundaries(Path("app/contracts.py"), source)
    )


@pytest.mark.parametrize(
    "mutation",
    [
        "require.__code__ = replacement.__code__\n",
        "globals()['require'] = replacement\n",
        "def install():\n    global require\n    require = replacement\ninstall()\n",
        "from replacement import *\n",
    ],
)
def test_mutated_imported_validator_cannot_lend_its_previous_contract(tmp_path: Path, mutation: str) -> None:
    provider = (
        "def require(value: object) -> str:\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n"
        + mutation
    )
    (tmp_path / "pyproject.toml").write_text("[project]\nrequires-python = '>=3.14'\n")
    (tmp_path / "validators.py").write_text(provider)
    source = "from validators import require\ndef wrapper(value: object) -> str:\n    return require(value)\n"
    path = tmp_path / "app.py"
    path.write_text(source)
    assert len(_unproven_boundaries(path, source)) == 1


def test_long_acyclic_validator_chain_abstains_with_bounded_depth() -> None:
    count = 1_100
    source = (
        "".join(
            f"def helper_{index}(value: object) -> str:\n    return helper_{index + 1}(value)\n"
            for index in range(count)
        )
        + f"def helper_{count}(value: object) -> str:\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n"
    )
    assert _unproven_boundaries(Path("app/contracts.py"), source)


@pytest.mark.parametrize(
    "source",
    [
        "import ast\ndef raw(node: ast.Constant) -> object:\n    return node.value\n",
        "import ast\ndef raw(node: ast.expr) -> object:\n    if isinstance(node, ast.Constant):\n        return node.value\n    return None\n",
        "from ast import Constant\ndef raw(node: Constant) -> object:\n    return node.value\n",
        "import ast\ndef raw(node: ast.expr) -> object:\n    match node:\n        case ast.Constant(value=value):\n            return value\n        case _:\n            return None\n",
        "from typing import Protocol, runtime_checkable\n@runtime_checkable\nclass Probe(Protocol):\n    @property\n    def value(self) -> object: ...\n",
        "from typing import Protocol, runtime_checkable\nfrom collections.abc import Iterable\n@runtime_checkable\nclass Probe(Protocol):\n    @property\n    def values(self) -> Iterable[object]: ...\n",
        "from types import FunctionType\ndef invoke(function: FunctionType) -> object:\n    return function()\n",
        "from types import FunctionType\ndef invoke(function: FunctionType, value: object) -> object:\n    return function(value)\n",
        "from types import FunctionType\ndef invoke(function: FunctionType, value: object) -> object:\n    return function(payload=value)\n",
        "def same(left: object, right: object) -> bool:\n    return left is right\n",
        "import sys\ndef references(value: object) -> int:\n    return sys.getrefcount(value)\n",
        "def execute(source: str, value: object) -> object:\n    namespace = {'value': value}\n    exec(source, namespace)\n    return namespace['result']\n",
        "from collections.abc import Mapping\ndef execute(source: str, namespace: Mapping[str, object] | None) -> object:\n    scope = {} if namespace is None else dict(namespace)\n    exec(source, scope)\n    return scope['result']\n",
        "def evaluate(source: str, value: object) -> object:\n    namespace = {'value': value}\n    return eval(source, namespace)\n",
        "def execute(source: str, value: object) -> object:\n    namespace = {}\n    namespace['value'] = value\n    exec(source, globals=namespace)\n    return namespace['result']\n",
        "from collections.abc import Callable\ndef execute(source: str, callback: Callable[..., object]) -> object:\n    namespace = dict(callback=callback)\n    exec(source, namespace)\n    return namespace['result']\n",
        "def execute(source: str, value: object) -> object:\n    alias = value\n    namespace = {'value': alias}\n    exec(source, namespace)\n    return namespace['result']\n",
    ],
)
def test_source_proven_native_opaque_boundaries(source: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from custom import Constant\ndef raw(node: Constant) -> object:\n    return node.value\n", 1),
        ("import ast\nast.Constant = replacement\ndef raw(node: ast.Constant) -> object:\n    return node.value\n", 1),
        (
            "import ast\ndef raw(node: ast.expr) -> object:\n    match node:\n        case ast.Constant(value=str() as value):\n            return value\n        case _:\n            return None\n",
            1,
        ),
        ("from typing import Protocol\nclass Probe(Protocol):\n    @property\n    def value(self) -> object: ...\n", 1),
        (
            "from typing import Protocol, runtime_checkable\n@runtime_checkable\nclass Probe(Protocol):\n    def value(self) -> object: ...\n",
            1,
        ),
        ("class Model:\n    @property\n    def value(self) -> object: ...\n", 1),
        (
            "from typing import Protocol, runtime_checkable\n@runtime_checkable\nclass Probe(Protocol):\n    @property\n    def value(self) -> object:\n        return Domain()\n",
            1,
        ),
        ("from custom import FunctionType\ndef invoke(function: FunctionType) -> object:\n    return function()\n", 1),
        (
            "from collections.abc import Callable\ndef invoke(function: Callable[[], object]) -> object:\n    return function()\n",
            2,
        ),
        (
            "from custom import exec\ndef execute(source: str, value: object) -> object:\n    namespace = {'value': value}\n    exec(source, namespace)\n    return namespace['result']\n",
            2,
        ),
        (
            "def execute(source: str, value: object) -> object:\n    namespace = Domain(value)\n    exec(source, namespace)\n    return namespace['result']\n",
            2,
        ),
        (
            "def execute(source: str, value: object) -> object:\n    namespace = dict(value)\n    exec(source, namespace)\n    return namespace['result']\n",
            1,
        ),
        (
            "def execute(source: str, value: object) -> object:\n    alias = value\n    alias.domain_only()\n    namespace = {'value': alias}\n    exec(source, namespace)\n    return namespace['result']\n",
            1,
        ),
        (
            "def execute(source: str, value: object) -> object:\n    unrelated = {'value': value}\n    exec(source, {})\n    return unrelated['result']\n",
            2,
        ),
        (
            "globals()['exec'] = replacement\ndef execute(source: str, value: object) -> object:\n    namespace = {'value': value}\n    exec(source, namespace)\n    return namespace['result']\n",
            2,
        ),
        ("def consume(value: object) -> None:\n    pass\n", 1),
    ],
)
def test_native_opaque_proof_preserves_unrelated_or_erased_domain_contracts(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    "body",
    [
        "    if isinstance(node.value, str):\n        return node.value\n    return None\n",
        "    if not isinstance(node.value, str):\n        return None\n    return node.value\n",
    ],
)
def test_native_ast_values_do_not_erase_dominating_precise_narrowing(body: str) -> None:
    source = "import ast\ndef raw(node: ast.Constant) -> object:\n" + body
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "    namespace = {'result': 'known'}\n    result = namespace['result']\n    exec(source, namespace)\n    return result\n",
        "    namespace = {}\n    exec(source, namespace)\n    namespace['result'] = Domain()\n    return namespace['result']\n",
        "    namespace = {}\n    exec(source, namespace)\n    namespace['result'] = 'known'\n    return namespace['result']\n",
        "    namespace = {}\n    exec(source, namespace); namespace['result'] = 'known'\n    return namespace['result']\n",
        "    namespace = {}\n    exec(source, namespace)\n    alias = namespace\n    alias['result'] = 'known'\n    return alias['result']\n",
        "    namespace = {}\n    exec(source, namespace)\n    namespace.update(result='known')\n    return namespace.get('result')\n",
        "    namespace = {'result': 'known'}\n    if enabled:\n        exec(source, namespace)\n    return namespace['result']\n",
    ],
)
def test_native_namespace_values_require_dominating_execution_without_authored_overwrite(body: str) -> None:
    source = "def raw(source: str, enabled: bool = True) -> object:\n" + body
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    "prefix",
    [
        "globals().update(exec=replacement)\n",
        "scope = globals()\nscope.update({'exec': replacement})\n",
        "globals().clear()\n",
    ],
)
def test_native_namespace_method_mutations_invalidate_builtin_ownership(prefix: str) -> None:
    source = (
        prefix
        + "def execute(source: str, value: object) -> object:\n    namespace = {'value': value}\n    exec(source, namespace)\n    return namespace['result']\n"
    )
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 2


def test_native_builtin_import_alias_cannot_survive_dynamic_rebinding() -> None:
    source = "from builtins import exec as execute\nglobals()['execute'] = replacement\ndef raw(source: str, value: object) -> object:\n    namespace = {'value': value}\n    execute(source, namespace)\n    return namespace['result']\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 2


def test_domain_equality_is_not_a_universal_identity_boundary() -> None:
    source = "def status(value: object) -> bool:\n    return value == State.READY\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    "prefix",
    [
        "    if 'name' not in table:\n        return None\n",
        "    if set(table).difference({'name'}):\n        raise ValueError\n",
        "    if set(table.keys()).difference({'name'}):\n        raise ValueError\n",
    ],
)
def test_declared_raw_mapping_key_inspection_can_precede_value_validation(prefix: str) -> None:
    source = (
        "from collections.abc import Mapping\ndef text(table: Mapping[str, object]) -> str | None:\n"
        + prefix
        + "    value = table['name']\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n"
    )
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


def test_arbitrary_object_cannot_borrow_mapping_key_inspection() -> None:
    source = "def text(table: object) -> str | None:\n    if 'name' not in table:\n        return None\n    value = table['name']\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


def test_benign_builtins_import_cannot_hide_builtin_object_contract() -> None:
    source = "from builtins import sum\ndef erased() -> object:\n    return Domain()\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    "prefix",
    [
        "import builtins\nbuiltins.object = Custom\n",
        "import builtins\nsetattr(builtins, 'object', Custom)\n",
        "globals()['object'] = Custom\n",
        "globals().update(object=Custom)\n",
    ],
)
def test_source_visible_builtin_object_mutation_preserves_custom_contract(prefix: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), prefix + "def keep(value: object): ...\n") == []


def test_native_namespace_alias_input_keeps_its_actual_execution_owner() -> None:
    source = "def execute(source: str, value: object) -> object:\n    namespace = {}\n    alias = namespace\n    alias['value'] = value\n    exec(source, namespace)\n    return alias['result']\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


def test_namespace_domain_escape_before_execution_cannot_lend_input_ownership() -> None:
    source = "def execute(source: str, value: object) -> object:\n    namespace = {'value': value}\n    domain(namespace)\n    exec(source, namespace)\n    return namespace['result']\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("annotation", ["Mapping[str, object] | None", "Mapping[str, object] | bool"])
def test_raw_container_annotation_branch_retains_projected_input_contract(annotation: str) -> None:
    source = f"from collections.abc import Mapping\ndef text(table: {annotation}) -> str | None:\n    if table is None or isinstance(table, bool):\n        return None\n    if set(table).difference({{'name'}}):\n        raise ValueError\n    value = table.get('name')\n    return value if isinstance(value, str) else None\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("annotation", "body"),
    [
        ("dict[str, object] | str", "    if isinstance(value, str):\n        return value[0]\n    return None\n"),
        ("dict[str, object] | bool", "    if isinstance(value, bool):\n        return value\n    return None\n"),
        (
            "dict[str, object] | None",
            "    if value is None:\n        return None\n    for key in value:\n        return key\n    return None\n",
        ),
    ],
)
def test_raw_union_branch_does_not_launder_precise_scalar_or_mapping_key_outputs(annotation: str, body: str) -> None:
    source = f"def pick(value: {annotation}) -> object:\n" + body
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


def test_mapping_key_only_consumer_keeps_uninspected_values_opaque() -> None:
    source = "from collections.abc import Mapping\ndef names(table: Mapping[str, object]) -> set[str]:\n    return set(table).difference({'internal'})\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize("expression", ["table", "Domain(table)"])
def test_mapping_value_escape_cannot_borrow_key_only_input_ownership(expression: str) -> None:
    source = f"from collections.abc import Mapping\ndef erase(table: Mapping[str, object]) -> object:\n    keys = set(table)\n    return {expression}\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 2


def test_projected_loop_value_is_checked_before_typed_consumption() -> None:
    source = "def texts(table: dict[str, object]) -> tuple[str, ...]:\n    result: list[str] = []\n    for key in ('first', 'second'):\n        if key not in table:\n            continue\n        value = table[key]\n        if not isinstance(value, str):\n            raise ValueError\n        result.append(value)\n    return tuple(result)\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


def test_conditional_projection_assignment_cannot_prove_an_outer_value_read() -> None:
    source = "def text(table: dict[str, object], enabled: bool) -> str:\n    if enabled:\n        value = table['name']\n    if not isinstance(value, str):\n        raise ValueError\n    return value\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


def test_identity_witness_cannot_lend_ownership_to_domain_equality() -> None:
    source = "def status(value: object) -> bool:\n    if value is None:\n        return False\n    return value == State.READY\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("condition", ["is_list(value)", "isinstance(value, list)"])
def test_conditional_raw_list_projection_retains_empty_fallback(condition: str) -> None:
    source = (
        "from typing import TypeIs\ndef is_list(value: object) -> TypeIs[list[object]]:\n    return isinstance(value, list)\n"
        f"def items(table: dict[str, object]) -> list[object]:\n    value = table.get('items')\n    return value if {condition} else []\n"
    )
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("result", "otherwise"),
    [("object", "[]"), ("list[object]", "Domain()"), ("list[object]", "known()")],
)
def test_conditional_raw_origin_does_not_erase_known_containers_or_domain_branch(result: str, otherwise: str) -> None:
    source = (
        "class Domain: pass\ndef known() -> Domain:\n    return Domain()\n"
        f"def items(table: dict[str, object]) -> {result}:\n    value = table.get('items')\n    return value if isinstance(value, list) else {otherwise}\n"
    )
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    "wrapper",
    [
        "    try:\n{body}\n    except ValueError:\n        return None\n",
        "    try:\n        operation()\n    except ValueError:\n{body}\n    return None\n",
        "    try:\n        operation()\n    except ValueError:\n        return None\n    else:\n{body}\n",
        "    try:\n        operation()\n    finally:\n{body}\n",
        "    match enabled:\n        case True:\n{body}\n    return None\n",
    ],
)
def test_projected_alias_validation_preserves_exception_and_match_statement_suites(wrapper: str) -> None:
    body = "        value = table.get('name')\n        if not isinstance(value, str):\n            return None\n        return value"
    if wrapper.startswith("    match"):
        body = "\n".join("    " + line for line in body.splitlines())
    source = "def text(table: dict[str, object], enabled: bool) -> str | None:\n" + wrapper.format(body=body)
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        _GUARD + "def require(value: object) -> dict[str, object]:\n    assert is_mapping(value)\n    return value\n",
        "def require(value: object) -> list[object]:\n    assert isinstance(value, list)\n    return value\n",
        "def require(value: object) -> list[object]:\n    assert isinstance(value, list)\n    return [item for item in value]\n",
        _GUARD + "def pick(value: object) -> object:\n    assert is_mapping(value)\n    return value.get('item')\n",
        "def text(value: object) -> str:\n    assert isinstance(value, str)\n    return value\n",
        _GUARD
        + "def require(value: object) -> dict[str, object]:\n    assert is_mapping(value)\n    return value\ndef wrapper(value: object) -> dict[str, object]:\n    return require(value)\n",
    ],
)
def test_canonical_assertion_retains_only_its_actual_raw_boundary(source: str) -> None:
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _GUARD
            + "def require(value: object, other: object) -> dict[str, object]:\n    assert is_mapping(value)\n    return value\n",
            1,
        ),
        ("def require(value: object) -> object:\n    assert isinstance(value, list)\n    return value\n", 1),
        ("def require(value: object) -> object:\n    assert isinstance(value, str)\n    return value\n", 1),
        ("def require(value: object) -> list[object]:\n    assert True\n    return value\n", 2),
        (
            "def accepts(value):\n    return True\ndef require(value: object) -> list[object]:\n    assert accepts(value)\n    return value\n",
            2,
        ),
        (
            "def require(value: object, enabled: bool) -> list[object]:\n    if enabled:\n        assert isinstance(value, list)\n    return value\n",
            2,
        ),
        (
            "def require(value: object) -> list[object]:\n    if False:\n        assert isinstance(value, list)\n    return value\n",
            2,
        ),
        (
            "def require(value: object) -> list[object]:\n    value.domain_only()\n    assert isinstance(value, list)\n    return value\n",
            2,
        ),
    ],
)
def test_assertion_ownership_does_not_erase_precise_or_unrelated_contracts(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


def test_assertion_validator_delegation_keeps_all_raw_formals_correlated() -> None:
    source = "def pick(first: object, second: object) -> dict[str, object]:\n    assert isinstance(first, dict)\n    assert isinstance(second, dict)\n    return second\ndef erased(raw: object) -> dict[str, object]:\n    return pick(raw, {'known': 'text'})\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def f(value: object) -> str:\n    return 'known'\n    assert isinstance(value, list)\n", 1),
        (
            "def f(value: object) -> str:\n    if False:\n        assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    while False:\n        assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    assert False\n    assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    if []:\n        assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    if 1 == 2:\n        assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    assert ()\n    assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    while {}:\n        assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    if -0:\n        assert isinstance(value, list)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> str:\n    assert True, isinstance(value, list) or str(value)\n    return 'known'\n",
            1,
        ),
        (
            "def f(value: object) -> list[object]:\n    assert isinstance(value, list) or True\n    return value\n",
            2,
        ),
        (
            "def f(value: object) -> list[object]:\n    assert True or isinstance(value, list)\n    return value\n",
            2,
        ),
        (
            "def f(value: object) -> list[object]:\n    assert enabled or isinstance(value, list)\n    return value\n",
            2,
        ),
        (
            "def f(value: object) -> list[object]:\n    assert not isinstance(value, list)\n    return value\n",
            2,
        ),
        (
            "def f(value: object) -> list[object]:\n    value.domain_only(); assert isinstance(value, list)\n    return value\n",
            2,
        ),
    ],
)
def test_unreachable_or_optional_assertion_cannot_own_raw_contracts(source: str, expected: int) -> None:
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == expected


@pytest.mark.parametrize(
    "condition",
    [
        "isinstance(value, list)",
        "isinstance(value, list) or False",
        "False or isinstance(value, list)",
        "isinstance(value, list) and enabled",
        "enabled and isinstance(value, list)",
        "not not isinstance(value, list)",
    ],
)
def test_assertion_ownership_requires_a_guard_on_every_successful_path(condition: str) -> None:
    source = f"def f(value: object) -> list[object]:\n    assert {condition}\n    return value\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "condition",
    ["isinstance(value, list) and precise(value)", "precise(value) and isinstance(value, list)"],
)
def test_assertion_conjunction_keeps_precise_refinement_stronger_than_shallow_guard(condition: str) -> None:
    source = (
        "from typing import TypeGuard\ndef precise(value: object) -> TypeGuard[list[int]]:\n    return True\n"
        f"def f(value: object) -> object:\n    assert {condition}\n    return value[0]\n"
    )
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


def test_asserted_optional_scalar_guard_keeps_native_result_precise() -> None:
    source = "import json\ndef f(source: str) -> object:\n    value = json.loads(source)\n    assert isinstance(value, str) or False\n    return value\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("call", ["bool(value)", "repr(value)", "json.dumps(value)"])
def test_assertion_keeps_independent_universal_input_boundaries(call: str) -> None:
    source = f"import json\ndef f(value: object) -> None:\n    assert {call}\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "body",
    [
        "    raw.domain_only()\n    return Payload.model_validate(raw)\n",
        "    raw = Domain()\n    return Payload.model_validate(raw)\n",
        "    return Payload(value='known')\n    Payload.model_validate(raw)\n",
        "    if False:\n        Payload.model_validate(raw)\n    return Payload(value='known')\n",
    ],
)
def test_model_validation_cannot_borrow_rebound_unsafe_or_unreachable_input(body: str) -> None:
    source = (
        "from pydantic import BaseModel\nclass Payload(BaseModel):\n    value: str\n"
        "def parse(raw: object) -> Payload:\n" + body
    )
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("argument", ["raw", "obj=raw", "value"])
@pytest.mark.parametrize("parameter", ["raw: object", "raw: dict[str, object]"])
def test_model_validation_keeps_actual_raw_parameter_and_alias(argument: str, parameter: str) -> None:
    source = (
        "from pydantic import BaseModel\nclass Payload(BaseModel):\n    value: str\n"
        f"def parse({parameter}) -> Payload:\n    value = raw\n    return Payload.model_validate({argument})\n"
    )
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "type Value = object\n",
        "type Value = 'object'\n",
        "type Item = object\ntype Value = Item\n",
        "from typing import TypeAlias\nValue: TypeAlias = object\n",
        "from builtins import object as Opaque\ntype Value = Opaque\n",
    ],
)
@pytest.mark.parametrize("annotation", ["type[Value]", "Type[Value]", "'type[Value]'"])
def test_universal_class_argument_resolves_bare_object_alias_in_definition_scope(
    declaration: str, annotation: str
) -> None:
    source = "from typing import Type\n" + declaration + f"def choose[object](kind: {annotation}) -> None: ...\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "type Value = list[object]\n",
        "type Value = object | None\n",
        "type Value = dict[str, object]\n",
    ],
)
def test_universal_class_alias_does_not_hide_unchecked_container_or_union(declaration: str) -> None:
    source = declaration + "def choose(kind: type[Value]) -> None: ...\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("prefix", ["from builtins import sum\n", "import builtins as b\n"])
@pytest.mark.parametrize("annotation", ["type[object]", "type[Value]"])
def test_benign_builtins_import_preserves_universal_class_contract(prefix: str, annotation: str) -> None:
    source = f"{prefix}type Value = object\ndef choose(kind: {annotation}) -> None: ...\n"
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    "prefix",
    [
        "from custom import type\n",
        "class type: pass\n",
        "import builtins as b\nb.type = Custom\n",
        "import builtins as b\nsetattr(b, 'type', Custom)\n",
        "globals()['type'] = Custom\n",
        "globals().update(type=Custom)\n",
    ],
)
def test_universal_class_exemption_requires_actual_unmutated_builtin_type(prefix: str) -> None:
    assert (
        len(_unproven_boundaries(Path("app/contracts.py"), prefix + "def choose(kind: type[object]) -> None: ...\n"))
        == 1
    )


@pytest.mark.parametrize(
    ("prefix", "annotation"),
    [
        ("import builtins as b\nb.type = Custom\n", "b.type[object]"),
        ("import builtins as b\nsetattr(b, 'type', Custom)\n", "b.type[object]"),
    ],
)
def test_native_class_alias_cannot_survive_symbol_or_module_mutation(prefix: str, annotation: str) -> None:
    source = prefix + f"def choose(kind: {annotation}) -> None: ...\n"
    assert len(_unproven_boundaries(Path("app/contracts.py"), source)) == 1


@pytest.mark.parametrize("mutation", ["b.type = Custom", "setattr(b, 'type', Custom)"])
def test_imported_class_capture_keeps_builtin_identity_after_module_mutation(mutation: str) -> None:
    source = (
        "from builtins import type as Kind\nimport builtins as b\n"
        + mutation
        + "\ndef choose(kind: Kind[object]) -> None: ...\n"
    )
    assert _unproven_boundaries(Path("app/contracts.py"), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                "from boundary import is_mapping\n"
                "def raw(value: object) -> dict[object, object]:\n"
                "    assert is_mapping(value)\n    return value\n"
            ),
            0,
        ),
        ("from boundary import parse\ndef raw(text: str) -> object: return parse(text)\n", 0),
        ("def domain(value: object) -> None: pass\n", 1),
    ],
    ids=["type-guard", "native-parser", "opaque-domain"],
)
def test_validator_proofs_survive_other_rules_source_budget(tmp_path: Path, source: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='boundary-example'\nversion='0.1.0'\n")
    (tmp_path / "boundary.py").write_text(
        "import json\nfrom typing import TypeGuard\n"
        "def is_mapping(value: object) -> TypeGuard[dict[object, object]]:\n"
        "    return isinstance(value, dict)\n"
        "def parse(text: str) -> object: return json.loads(text)\n"
    )
    path = tmp_path / "client.py"
    path.write_text(source)
    session = AnalysisSession()
    for index in range(LOCAL_SOURCE_CACHE_LIMIT):
        assert session.local_source.resolve_module(path, f"unavailable_{index}", 0, facts=session.first_party) is None
    findings = _unproven_boundaries(path, source, session=session)
    assert len(findings) == expected


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param(
            "app/transfer.py",
            "from typing import Protocol\n"
            "class Room(Protocol):\n"
            "    async def remove(self, identity: str) -> object: ...\n"
            "async def close(room: Room) -> None:\n"
            "    await room.remove('participant')\n",
            id="discarded-native-room-result",
        ),
        pytest.param(
            "tests/test_room.py",
            "from typing import Protocol\n"
            "class Events(Protocol):\n"
            "    def on(self, name: str) -> object: ...\n"
            "def subscribe(events: Events) -> None:\n"
            "    events.on('closed')\n",
            id="discarded-event-registration",
        ),
        pytest.param(
            "tests/test_tokenizer.py",
            "from collections.abc import Mapping\n"
            "class StubRunner:\n"
            "    def __init__(self, inputs: Mapping[str, object] | None = None, logits: object | None = None):\n"
            "        self.tokenizer = StubTokenizer(inputs)\n"
            "        self.session = StubSession(logits)\n",
            id="forwarded-invalid-tokenizer-values",
        ),
        pytest.param(
            "app/schema.py",
            "from pydantic import RootModel\n"
            "type JsonSchema = dict[str, object]\n"
            "class Schema(RootModel[JsonSchema]): ...\n"
            "def walk(schema: JsonSchema):\n"
            "    for name, value in Schema.model_validate(schema.get('properties', {})).root.items():\n"
            "        yield name, Schema.model_validate(value)\n",
            id="open-json-schema",
        ),
        pytest.param(
            "app/rows.py",
            "from collections.abc import Sequence\n"
            "from pydantic import BaseModel\n"
            "class Voice(BaseModel):\n"
            "    name: str\n"
            "def read(row: Sequence[object]) -> Voice:\n"
            "    columns = dict(zip(('name',), row[:1], strict=True))\n"
            "    return Voice.model_validate(columns)\n",
            id="database-row-validation",
        ),
        pytest.param(
            "tests/fixtures/clickhouse.py",
            "from collections.abc import Sequence\n"
            "from typing import Protocol\n"
            "class Client(Protocol):\n"
            "    async def insert(self, data: Sequence[Sequence[object]]) -> object: ...\n",
            id="heterogeneous-native-cells",
        ),
        pytest.param(
            "app/transcript.py",
            "class Transcript:\n"
            "    text: str\n"
            "def summarize(value: object) -> str:\n"
            "    if not isinstance(value, Transcript):\n"
            "        return 'unavailable'\n"
            "    return value.text\n",
            id="narrowed-unknown-input",
        ),
        pytest.param(
            "tests/test_verifier.py",
            "import pytest\n"
            "@pytest.mark.parametrize('turn_id', [[], {}, None, 123, True, ''])\n"
            "def test_malformed_id(turn_id: object) -> None:\n"
            "    result = verify({'metadata': {'turn_id': turn_id}})\n"
            "    assert not result.passed\n",
            id="malformed-parametrized-input",
        ),
        pytest.param(
            "tests/native/dialog.py",
            "from typing import Protocol\n"
            "class SocketName(Protocol):\n"
            "    def getsockname(self) -> object: ...\n"
            "def local_address(channel: SocketName) -> Address:\n"
            "    return validate_address(channel.getsockname())\n",
            id="native-result-forwarded-to-validator",
        ),
        pytest.param(
            "tests/test_router.py",
            "from pydantic import BaseModel\n"
            "class ErrorResponse(BaseModel):\n"
            "    detail: object\n"
            "def assert_error(raw: bytes, expected: str) -> None:\n"
            "    assert ErrorResponse.model_validate_json(raw).detail == expected\n",
            id="framework-error-detail",
        ),
        pytest.param(
            "tests/test_jwt.py",
            "def claims(**overrides: object) -> dict[str, object]:\n"
            "    base = {'email': 'fixture@example.com', 'iat': 1, 'exp': 2}\n"
            "    base.update(overrides)\n"
            "    return base\n",
            id="negative-input-overrides",
        ),
        pytest.param(
            "app/release_latency.py",
            "def summarize(audits: list[dict[str, object]]) -> None:\n"
            "    for audit in audits:\n"
            "        validate_recovery(audit)\n",
            id="audit-record-forwarded-for-validation",
        ),
        pytest.param(
            "tests/test_router.py",
            "def test_router(monkeypatch):\n"
            "    def verify(token: str) -> dict[str, object]:\n"
            "        return {'email': 'fixture@example.com', 'email_verified': True}\n"
            "    monkeypatch.setattr(id_token, 'verify_oauth2_token', verify)\n",
            id="fixed-result-for-external-callback",
        ),
        pytest.param(
            "tests/test_verifier.py",
            "import pytest\n"
            "@pytest.mark.parametrize('extra', [{'name': 'helper'}, {'level': 'ERROR'}])\n"
            "def test_malformed_records(extra: dict[str, object]) -> None:\n"
            "    assert not verify(extra).passed\n",
            id="unrelated-malformed-parameter-records",
        ),
        pytest.param(
            "tests/test_capture.py",
            "def capture() -> tuple[Result, list[dict[str, object]]]:\n    return result, log_extras\n",
            id="fixed-tuple-with-opaque-log-extras",
        ),
        pytest.param(
            "tests/fakes/socket.py",
            "class Datagram:\n    def getsockname(self) -> object:\n        return ('127.0.0.1', 5060)\n",
            id="tuple-from-native-api-double",
        ),
    ],
)
def test_abstains_without_owned_shape(path: str, source: str) -> None:
    assert PreferPreciseObjectContract().check(Path(path), source) == []


@pytest.mark.parametrize(
    ("path", "source", "line"),
    [
        pytest.param(
            "tests/test_migration.py",
            "def variable(name: str, config: dict[str, object]) -> dict[str, object]:\n"
            "    return {'type': 'string', 'name': name, 'config': config}\n",
            1,
            id="fixed-variable-record",
        ),
        pytest.param(
            "tests/test_verifier.py",
            "import pytest\n"
            "@pytest.mark.parametrize('record', [{'Description': 'summary'}, {}, {'Description': None}])\n"
            "def test_record(record: dict[str, object]) -> None:\n"
            "    assert render(record)\n",
            3,
            id="fixed-nullable-field",
        ),
        pytest.param(
            "app/contracts.py",
            "def state(active: bool) -> object:\n    return 'ready' if active else 0\n",
            1,
            id="finite-scalar-result",
        ),
        pytest.param(
            "app/contracts.py",
            "class Receipt:\n    data: dict[str, object] = {'accepted': True}\n",
            2,
            id="owned-field-initializer",
        ),
        pytest.param(
            "app/contracts.py",
            "def receipt() -> dict[str, object]:\n    payload = {'accepted': True, 'id': 'call'}\n    return payload\n",
            1,
            id="isolated-record-assignment",
        ),
        pytest.param(
            "app/contracts.py",
            "def identity(row: dict[str, object]) -> str:\n    return row['id']\n",
            1,
            id="literal-subscript-requires-string",
        ),
        pytest.param(
            "app/contracts.py",
            "from collections.abc import Mapping\n"
            "def identity(row: Mapping[str, object]) -> str:\n"
            "    return row.get('id', '')\n",
            2,
            id="literal-get-requires-string",
        ),
        pytest.param(
            "app/receipt.py",
            "def public_receipt(receipt: dict[str, object]) -> dict[str, object]:\n"
            "    return {key: receipt[key] for key in ('state', 'revision')}\n",
            1,
            id="projection-with-fixed-keys",
        ),
        pytest.param(
            "app/seed.py",
            "def row(value: str, enabled: bool) -> tuple[object, ...]:\n    return (value, enabled)\n",
            1,
            id="known-positional-record",
        ),
        pytest.param(
            "app/contracts.py",
            "from typing import cast\ndef identity(row: dict[str, object]) -> str:\n    return cast(str, row['id'])\n",
            2,
            id="named-field-cast",
        ),
    ],
)
def test_reports_only_the_contract_with_owned_shape(path: str, source: str, line: int) -> None:
    findings = PreferPreciseObjectContract().check(Path(path), source)
    assert [(finding.line, finding.severity) for finding in findings] == [(line, Severity.ERROR)]


_RECORD = "class Record:\n    label: str\n    revision: int\n"
_ROW = "def _row(item: Record) -> list[object]:\n    return [item.label, item.revision]\n"
_ITERATE = "def render(item: Record):\n    return ','.join(str(cell) for cell in _row(item))\n"


@pytest.mark.parametrize(
    ("row", "consumer"),
    [
        pytest.param(_ROW, _ITERATE, id="direct-return-genexp"),
        pytest.param(
            _ROW.replace("list[object]", "'list[object]'"),
            "for cell in _row(item): print(cell)\n",
            id="quoted-annotation-for-loop",
        ),
        pytest.param(
            _ROW.replace("return", "cells: list[object] =") + "    return cells\n",
            _ITERATE,
            id="isolated-local-list",
        ),
    ],
)
def test_reports_private_row_used_only_for_iteration(row: str, consumer: str) -> None:
    findings = PreferPreciseObjectContract().check(Path("app/rows.py"), _RECORD + row + consumer)
    assert [(finding.line, finding.severity) for finding in findings] == [(4, Severity.ERROR)]


def test_row_item_alias_uses_definition_scope() -> None:
    source = "type Cell = object\n" + _RECORD + _ROW.replace("list[object]", "list[Cell]") + _ITERATE
    assert len(PreferPreciseObjectContract().check(Path("app/rows.py"), source)) == 1


@pytest.mark.parametrize(
    "field",
    [
        pytest.param("object", id="bare-object"),
        pytest.param("object | None", id="optional-object"),
        pytest.param("Any", id="typing-any"),
        pytest.param("Unknown", id="unresolved-name"),
        pytest.param("Opaque", id="local-opaque-alias"),
    ],
)
def test_row_requires_concrete_fields(field: str) -> None:
    source = "from typing import Any\ntype Opaque = object\n" + _RECORD.replace("int", field) + _ROW + _ITERATE
    assert PreferPreciseObjectContract().check(Path("app/rows.py"), source) == []


@pytest.mark.parametrize(
    "field",
    [
        pytest.param("Payload", id="both-unresolved"),
        pytest.param("Amount", id="one-unresolved-with-local-class"),
        pytest.param("int | None", id="one-unresolved-with-optional-scalar"),
    ],
)
def test_unresolved_imported_field_abstains_even_with_concrete_sibling(field: str) -> None:
    source = (
        "from data import Payload\nclass Amount: pass\n"
        + _RECORD.replace("str", "Payload").replace("int", field)
        + _ROW
        + _ITERATE
    )
    assert PreferPreciseObjectContract().check(Path("app/rows.py"), source) == []


def test_no_row_proof_for_opaque_input_or_escaping_list(subtests: pytest.Subtests) -> None:
    cases = (
        ("uncalled-helper", _ROW),
        ("exported-in-dunder-all", "__all__ = ['_row']\n" + _ROW + _ITERATE),
        ("helper-passed-as-callback", _ROW + _ITERATE + "callback = _row\n"),
        ("caller-mutates-returned-list", _ROW + _ITERATE + "_row(item).append(other)\n"),
        ("unknown-consumer-generator", _ROW + "send(_row(item) for item in records)\n"),
        ("escaped-generator-variable", _ROW + "rows = (_row(item) for item in records)\n"),
        ("sliced-row-iteration", _ROW + "for cell in _row(item)[1:]: print(cell)\n"),
        ("public-helper-name", (_ROW + _ITERATE).replace("_row", "row")),
        ("decorated-helper", "@wrapper\n" + _ROW + _ITERATE),
        ("shadowed-builtin-list", "class list: pass\n" + _ROW + _ITERATE),
        ("nested-list-annotation", _ROW.replace("list[object]", "list[list[object]]") + _ITERATE),
        ("unannotated-parameter", _ROW.replace("item: Record", "item") + _ITERATE),
        ("object-parameter", _ROW.replace("item: Record", "item: object") + _ITERATE),
        ("any-parameter", "from typing import Any as A\n" + _ROW.replace("item: Record", "item: A") + _ITERATE),
        ("single-distinct-field", _ROW.replace("item.revision", "item.label") + _ITERATE),
        ("unrelated-receiver-attribute", _ROW.replace("item.revision", "other.revision") + _ITERATE),
        ("earlier-unknown-return", _ROW.replace("return", "if flag: return unknown\n    return") + _ITERATE),
        ("later-unknown-return", _ROW.replace("return", "if flag: return") + "    return unknown\n" + _ITERATE),
        (
            "multiple-list-returns",
            _ROW.replace("return", "if flag: return [item.revision, item.label]\n    return") + _ITERATE,
        ),
        ("rebound-parameter", _ROW.replace("return", "item = other\n    return") + _ITERATE),
        (
            "mutated-local-list",
            _ROW.replace("return", "row =") + "    row.append(other)\n    return row\n" + _ITERATE,
        ),
        ("starred-element", _ROW.replace("revision]", "revision, *extra]") + _ITERATE),
        ("unannotated-local-cell", _ROW.replace("revision]", "revision, raw]") + _ITERATE),
        ("unknown-call-cell", _ROW.replace("revision]", "revision, unknown()]") + _ITERATE),
        ("nested-attribute-cell", _ROW.replace("revision]", "revision, item.metadata.payload]") + _ITERATE),
        (
            "mismatched-enum-guard",
            _ROW.replace("revision]", "revision, item.kind.value if item.other else None]") + _ITERATE,
        ),
        ("comprehension-filter-call", _ROW + "def render(xs, item): return [x for x in xs if _row(item)]\n"),
        ("multiple-parameters", _ROW.replace("item: Record", "item: Record, extra: int") + _ITERATE),
        (
            "opaque-annotated-local",
            _ROW.replace("return", "text: object = None\n    return").replace("revision]", "revision, text]")
            + _ITERATE,
        ),
        (
            "reannotated-local-to-object",
            "def get_raw() -> object: return object()\n"
            + _ROW.replace("return", "extra: str = 'init'\n    extra: object = get_raw()\n    return").replace(
                "revision]", "revision, extra]"
            )
            + _ITERATE,
        ),
        (
            "class-body-call-before-rebind",
            _ROW + _ITERATE + "class Mutator:\n    cached = _row(Record())\n    cached.append('x')\n    _row = None\n",
        ),
        (
            "class-body-lambda-mutates-row-before-rebind",
            _ROW + _ITERATE + "class Mutator:\n    trigger = lambda item: _row(item).append('x')\n    _row = None\n",
        ),
        (
            "class-body-genexp-mutates-row-before-rebind",
            _ROW
            + _ITERATE
            + "class Mutator:\n    stream = (_row(item).append('x') for item in [Record()])\n    _row = None\n",
        ),
        (
            "local-list-mutated-via-lambda-in-class-before-return",
            "def _row(item: Record) -> list[object]:\n"
            "    cells = [item.label, item.revision]\n"
            "    class Patch:\n"
            "        cb = lambda: cells.append(object())\n"
            "        cells = []\n"
            "    Patch.cb()\n"
            "    return cells\n" + _ITERATE,
        ),
        (
            "local-list-mutated-via-method-lambda-in-shadowing-class",
            "def _row(item: Record) -> list[object]:\n"
            "    cells = [item.label, item.revision]\n"
            "    class Holder:\n"
            "        cells = 1\n"
            "        def tweak(self):\n"
            "            return (lambda: cells.append(object()))()\n"
            "    Holder().tweak()\n"
            "    return cells\n" + _ITERATE,
        ),
        (
            "caller-escapes-helper-in-comprehension-first-iter",
            _ROW + _ITERATE + "callbacks = [_row for _row in [_row]]\n",
        ),
        (
            "local-only-class-field-in-helper",
            "def _row(item: Record) -> list[object]:\n"
            "    class _Local:\n"
            "        pass\n"
            "    marker: _Local = _Local()\n"
            "    return [item.label, item.revision, marker]\n" + _ITERATE,
        ),
        (
            "local-rebound-by-nested-def",
            "def _row(item: Record) -> list[object]:\n"
            "    text: str | None = None\n"
            "    if item.label:\n"
            "        def text():\n"
            "            return object()\n"
            "    return [item.label, item.revision, text]\n" + _ITERATE,
        ),
    )
    for case_name, source in cases:
        with subtests.test(case_name):
            assert PreferPreciseObjectContract().check(Path("app/rows.py"), _RECORD + source) == []


def test_row_enum_and_class_override_soundness(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "non-enum-box-value-object",
            "class Box:\n    value: object\n"
            "class Record:\n    label: str\n    revision: int\n    kind: Box | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "any-typed-enum-field",
            "from typing import Any\n"
            "class Record:\n    label: str\n    revision: int\n    kind: Any\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "object-or-none-enum-field",
            "class Record:\n    label: str\n    revision: int\n    kind: object | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "undeclared-getattr-enum-field",
            "class Record:\n    label: str\n    revision: int\n"
            "    def __getattr__(self, name: str) -> object:\n        return object()\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.dynamic.value if item.dynamic else None]\n" + _ITERATE,
            0,
        ),
        (
            "generic-wrapper-object-value",
            "class Setting[T]:\n    value: T\n"
            "class Record:\n    label: str\n    revision: int\n    setting: Setting[object] | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.setting.value if item.setting else None]\n" + _ITERATE,
            0,
        ),
        (
            "plain-enum-object-values",
            "from enum import Enum\n"
            "class Token(Enum):\n    A = object()\n"
            "class Record:\n    label: str\n    revision: int\n    token: Token | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.token.value if item.token else None]\n" + _ITERATE,
            0,
        ),
        (
            "valid-str-enum-value",
            "from enum import StrEnum\n"
            "class Kind(StrEnum):\n    A = 'a'\n"
            "class Record:\n    label: str\n    revision: int\n    kind: Kind | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            1,
        ),
        (
            "valid-int-enum-value",
            "from enum import IntEnum\n"
            "class Priority(IntEnum):\n    HIGH = 1\n"
            "class Record:\n    label: str\n    revision: int\n    priority: Priority | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.priority.value if item.priority else None]\n" + _ITERATE,
            1,
        ),
        (
            "subclass-property-override-opaque",
            "class Base:\n    label: str\n    revision: int\n"
            "class Record(Base):\n    _raw: object\n"
            "    @property\n    def revision(self) -> object:\n        return self._raw\n" + _ROW + _ITERATE,
            0,
        ),
        (
            "subclass-unannotated-override-opaque",
            "class Base:\n    label: str\n    revision: int\n"
            "class Record(Base):\n    revision = object()\n" + _ROW + _ITERATE,
            0,
        ),
        (
            "mismatched-enum-guard-on-declared-enum",
            "from enum import StrEnum\n"
            "class Kind(StrEnum):\n    A = 'a'\n"
            "class Record:\n    label: str\n    revision: int\n    kind: Kind | None\n    other: bool\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.other else None]\n" + _ITERATE,
            0,
        ),
        (
            "str-enum-property-value-override",
            "from enum import StrEnum\n"
            "class CustomKind(StrEnum):\n    A = 'a'\n"
            "    @property\n    def value(self) -> object:\n        return object()\n"
            "class Record:\n    label: str\n    revision: int\n    kind: CustomKind | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "str-enum-assign-property-value-override",
            "from enum import StrEnum\n"
            "class CustomKind(StrEnum):\n    A = 'a'\n"
            "    value = property(lambda self: object())\n"
            "class Record:\n    label: str\n    revision: int\n    kind: CustomKind | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "str-enum-if-block-value-override",
            "from enum import StrEnum\n"
            "FLAG = True\n"
            "class CustomKind(StrEnum):\n    A = 'a'\n"
            "    if FLAG:\n        @property\n        def value(self) -> object:\n            return object()\n"
            "class Record:\n    label: str\n    revision: int\n    kind: CustomKind | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "bare-generic-class-field",
            "class Box[T]:\n    item: T\n"
            "class Record:\n    label: str\n    box: Box\n"
            "def _row(item: Record) -> list[object]:\n    return [item.label, item.box]\n" + _ITERATE,
            0,
        ),
        (
            "implicit-generic-subclass-field",
            "from typing import TypeVar\n"
            "T = TypeVar('T')\n"
            "class Bucket(list[T]):\n    pass\n"
            "class Record:\n    label: str\n    bucket: Bucket\n"
            "def _row(item: Record) -> list[object]:\n    return [item.label, item.bucket]\n" + _ITERATE,
            0,
        ),
        (
            "str-enum-custom-new-override",
            "from enum import StrEnum\n"
            "class CustomKind(StrEnum):\n"
            "    def __new__(cls, raw: str):\n"
            "        obj = str.__new__(cls, raw)\n"
            "        obj._value_ = object()\n"
            "        return obj\n"
            "    A = 'a'\n"
            "class Record:\n    label: str\n    revision: int\n    kind: CustomKind | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "mutated-local-record-class-attribute",
            "class Record:\n    label: str\n    revision: int\n"
            "Record.label = property(lambda self: object())\n" + _ROW + _ITERATE,
            0,
        ),
        (
            "global-rebound-local-field-class",
            "class Cell:\n    pass\n"
            "def swap() -> None:\n    global Cell\n    Cell = object\n"
            "class Record:\n    label: str\n    cell: Cell\n"
            "def _row(item: Record) -> list[object]:\n    return [item.label, item.cell]\n" + _ITERATE,
            0,
        ),
        (
            "duplicate-field-annotation-opaque",
            "class Record:\n    label: str\n    revision: int\n    revision: object\n" + _ROW + _ITERATE,
            0,
        ),
        (
            "str-enum-custom-init-override",
            "from enum import StrEnum\n"
            "class CustomKind(StrEnum):\n"
            "    A = 'a'\n"
            "    def __init__(self, raw: str) -> None:\n"
            "        self._value_ = object()\n"
            "class Record:\n    label: str\n    revision: int\n    kind: CustomKind | None\n"
            "def _row(item: Record) -> list[object]:\n"
            "    return [item.label, item.revision, item.kind.value if item.kind else None]\n" + _ITERATE,
            0,
        ),
        (
            "multiple-inheritance-mixin-abstains",
            "class Base:\n    label: str\n    revision: int\n"
            "class Mixin:\n    revision: object\n"
            "class Record(Base, Mixin):\n    pass\n" + _ROW + _ITERATE,
            0,
        ),
        (
            "multiple-inheritance-leaf-own-fields",
            "class AuditMixin:\n    pass\n"
            "class TimestampMixin:\n    pass\n"
            "class Record(AuditMixin, TimestampMixin):\n    label: str\n    revision: int\n" + _ROW + _ITERATE,
            1,
        ),
    )
    for case_name, source, expected in cases:
        with subtests.test(case_name):
            assert len(PreferPreciseObjectContract().check(Path("app/rows.py"), source)) == expected


def test_row_imported_field_types_require_concrete_source_proof(tmp_path: Path, subtests: pytest.Subtests) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='types-example'\nversion='0.1.0'\n")
    (tmp_path / "types_mod.py").write_text(
        "from typing import Annotated, Any as RawAny, NewType, TypeVar\n"
        "from pydantic import Field, HttpUrl\n"
        "type Opaque = object\n"
        "type JsonObj = dict[str, object]\n"
        "T = TypeVar('T')\n"
        "UserId = NewType('UserId', str)\n"
        "NonEmptyStr = Annotated[str, Field(min_length=1)]\n"
        "MediaUrl = Annotated[HttpUrl, Field()]\n"
        "class Stamp:\n    pass\n"
    )
    (tmp_path / "dyn_models.py").write_text(
        "class DynamicRecord:\n    label: str\n    payload: int\n"
        "exec('DynamicRecord.payload = property(lambda self: object())')\n"
    )
    (tmp_path / "dyn_types.py").write_text(
        "from typing import TypeAlias\nDynamicCell: TypeAlias = str\nglobals()['DynamicCell'] = object\n"
    )
    cases = (
        (
            "imported-dynamic-namespace-model",
            "from dyn_models import DynamicRecord as Record\n",
            0,
        ),
        (
            "imported-dynamic-namespace-alias",
            "from dyn_types import DynamicCell\nclass Record:\n    label: str\n    payload: DynamicCell\n",
            0,
        ),
        (
            "imported-opaque-alias",
            "from types_mod import Opaque\nclass Record:\n    label: str\n    payload: Opaque\n",
            0,
        ),
        (
            "imported-typevar-generic",
            (
                "from typing import Generic\nfrom types_mod import T\n"
                "class Record(Generic[T]):\n    label: str\n    payload: T\n"
            ),
            0,
        ),
        (
            "imported-reexported-any",
            "from types_mod import RawAny\nclass Record:\n    label: str\n    payload: RawAny\n",
            0,
        ),
        (
            "imported-dict-object-alias",
            "from types_mod import JsonObj\nclass Record:\n    label: str\n    payload: JsonObj\n",
            0,
        ),
        (
            "imported-newtype-concrete",
            "from types_mod import UserId\nclass Record:\n    label: str\n    payload: UserId | None\n",
            1,
        ),
        (
            "imported-annotated-alias-concrete",
            (
                "from types_mod import MediaUrl, NonEmptyStr\n"
                "class Record:\n    label: NonEmptyStr\n    payload: MediaUrl | None\n"
            ),
            1,
        ),
        (
            "imported-class-and-stdlib-pydantic-scalars",
            (
                "from datetime import date\nfrom pydantic import NonNegativeInt\nfrom types_mod import Stamp\n"
                "class Record:\n    label: date | None\n    payload: NonNegativeInt | None\n"
                "    extra: Stamp | None\n"
            ),
            1,
        ),
    )
    row = "def _row(item: Record) -> list[object]:\n    return [item.label, item.payload]\n"
    for case_name, decl, expected in cases:
        with subtests.test(case_name):
            path = tmp_path / f"{case_name.replace('-', '_')}.py"
            body = row.replace("item.payload]", "item.payload, item.extra]") if "extra: Stamp" in decl else row
            source = decl + body + _ITERATE
            path.write_text(source)
            assert len(PreferPreciseObjectContract().check(path, source)) == expected


def test_iterable_annotation_alone_does_not_prove_read_only_rows(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "nested-iteration-only",
            "Iterable[Iterable[object]]",
            "",
            "emit(_row(item) for item in records)",
            1,
        ),
        (
            "forwards-rows-parameter",
            "Iterable[Iterable[object]]",
            "    forward(rows)\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-row-in-consumer",
            "Iterable[Iterable[object]]",
            "        if isinstance(row, list): row.append(marker)\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-row-in-nested-class-before-rebind",
            "Iterable[Iterable[object]]",
            "        class Sneak:\n            row.append(marker)\n            row = 1\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-row-in-nested-class-lambda-before-rebind",
            "Iterable[Iterable[object]]",
            "        class Sneak:\n            cb = lambda: row.append(marker)\n            row = 1\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-row-in-nested-class-genexp-before-rebind",
            "Iterable[Iterable[object]]",
            "        class Sneak:\n            stream = (row.append(marker) for _ in [0])\n            row = 1\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-row-via-nonlocal-rebind",
            "Iterable[Iterable[object]]",
            "        def sneak():\n            nonlocal row\n            row.append(marker)\n            row = []\n        sneak()\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-rows-via-nonlocal-rebind",
            "Iterable[Iterable[object]]",
            "    def sneak():\n        nonlocal rows\n        rows = ()\n    sneak()\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "mutates-row-via-method-lambda-in-shadowing-class",
            "Iterable[Iterable[object]]",
            "        class Holder:\n            row = 1\n            def mutate(self):\n                return (lambda: row.append(marker))()\n        Holder().mutate()\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "leaks-row-via-comprehension-first-iter-same-target",
            "Iterable[Iterable[object]]",
            "        copies = [row for row in [row]]\n        copies[0].append(marker)\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "reads-row-in-comprehension-filter-not-iter",
            "Iterable[Iterable[object]]",
            "        kept = [x for x in [1] if row]\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "aug-assign-row-in-consumer",
            "Iterable[Iterable[object]]",
            "        row += [marker]\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "aug-assign-rows-in-consumer",
            "Iterable[Iterable[object]]",
            "    rows += [marker]\n",
            "emit(_row(item) for item in records)",
            0,
        ),
        (
            "consumer-extra-positional-arg",
            "Iterable[Iterable[object]]",
            "",
            "emit((_row(item) for item in records), extra)",
            0,
        ),
        (
            "wrapped-generator-element",
            "Iterable[Iterable[object]]",
            "",
            "emit(wrap(_row(item)) for item in records)",
            0,
        ),
        (
            "sequence-outer-not-iterable",
            "Sequence[Iterable[object]]",
            "",
            "emit(_row(item) for item in records)",
            0,
        ),
    )
    for case_name, annotation, access, call_expr, expected in cases:
        with subtests.test(case_name):
            source = (
                "from collections.abc import Iterable, Sequence\n"
                + _RECORD
                + _ROW
                + f"def emit(rows: {annotation}, *rest: object):\n"
                + "    for row in rows:\n"
                + "        for cell in row: print(cell)\n"
                + access
                + f"def render(records, extra): return {call_expr}\n"
            )
            assert len(PreferPreciseObjectContract().check(Path("app/rows.py"), source)) == expected


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        pytest.param("Iterable[Iterable[object]]", 1, id="nested-iterable-rows"),
        pytest.param("Iterable[list[object]]", 0, id="mutable-list-rows"),
        pytest.param("Iterable[object]", 0, id="flat-iterable-rows"),
        pytest.param("Sequence[Iterable[object]]", 0, id="sequence-outer-rows"),
    ],
)
def test_row_generator_requires_imported_read_only_contract(tmp_path: Path, annotation: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='rows-example'\nversion='0.1.0'\n")
    (tmp_path / "models.py").write_text(
        "from dataclasses import dataclass\n"
        "from enum import StrEnum\n"
        "class Kind(StrEnum):\n    PRIMARY = 'primary'\n"
        "class Base:\n    label: str\n"
        "@dataclass\nclass Record(Base):\n    revision: int | None\n    kind: Kind | None = None\n"
    )
    (tmp_path / "sink.py").write_text(
        f"from collections.abc import Iterable, Sequence\ndef emit(rows: {annotation}):\n"
        "    return ','.join(str(value) for row in rows for value in row)\n"
    )
    path = tmp_path / "rows.py"
    source = (
        "import json\nfrom sink import emit\nfrom models import Record\n"
        "def _row(item: Record) -> list[object]:\n"
        "    text: str | None = None\n"
        "    if item.details: text = str(item.details)\n"
        "    return [item.label, item.revision, text, str(item.url), item.kind.value if item.kind else None,\n"
        "            json.dumps(item.extra) if item.extra else None]\n"
        "def render(records): return emit(_row(item) for item in records)\n"
    )
    path.write_text(source)
    assert len(PreferPreciseObjectContract().check(path, source)) == expected
