from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_check_then_subscript import NoCheckThenSubscript


if TYPE_CHECKING:
    from pathlib import Path


_RULE = NoCheckThenSubscript.id


def _run(tmp_path: Path, source: str, *, rel: str = "app/lookup.py") -> list[tuple[int, str]]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(d.line, d.code) for d in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoCheckThenSubscript, analyze)


@pytest.mark.parametrize(
    ("source", "expected_fixed"),
    [
        (
            (
                "def get_header(headers: dict[str, str], key: str) -> str:\n"
                "    if key in headers:\n"
                "        return headers[key]\n"
                '    return ""\n'
            ),
            (
                "def get_header(headers: dict[str, str], key: str) -> str:\n"
                "    if (value := headers.get(key)) is not None:\n"
                "        return value\n"
                '    return ""\n'
            ),
        ),
        (
            (
                "def handle(registry: dict[str, int], name: str) -> int:\n"
                "    if name in registry:\n"
                "        count = registry[name]\n"
                "        return count + 1\n"
                "    return 0\n"
            ),
            (
                "def handle(registry: dict[str, int], name: str) -> int:\n"
                "    if (count := registry.get(name)) is not None:\n"
                "        return count + 1\n"
                "    return 0\n"
            ),
        ),
    ],
    ids=["single-return-read", "leading-assignment-read"],
)
def test_flags_and_autofixes_typed_non_none_mapping(tmp_path: Path, source: str, expected_fixed: str) -> None:
    path = tmp_path / "app/lookup.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].code == "SARJ724"
    assert findings[0].severity is Severity.ERROR
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    path.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [path]) == []


def test_flags_unannotated_mapping_without_unsafe_autofix(tmp_path: Path) -> None:
    source = (
        "def read_header(headers, name: str) -> str | None:\n"
        "    if name in headers:\n"
        "        return headers[name]\n"
        "    return None\n"
    )
    path = tmp_path / "app/headers.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        (
            "def get_cached(cache: dict[str, str | None], key: str) -> str | None:\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    return None\n"
        ),
        (
            "from typing import Optional\n\n"
            "def get_cached(cache: dict[str, Optional[int]], key: str) -> int | None:\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    return None\n"
        ),
        (
            "def memo(cache: dict[str, object], key: str) -> object:\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    return None\n"
        ),
        (
            "def memo_untyped(cache, key: str):\n"
            "    if key in cache:\n"
            "        return cache[key]\n"
            "    cache[key] = None\n"
            "    return None\n"
        ),
        ("def bump(counts: dict[str, int], key: str) -> None:\n    if key in counts:\n        counts[key] += 1\n"),
        (
            "def remove(items: dict[str, str], key: str) -> str | None:\n"
            "    if key in items:\n"
            "        val = items[key]\n"
            "        del items[key]\n"
            "        return val\n"
            "    return None\n"
        ),
        (
            "def pop_item(items: dict[str, str], key: str) -> str | None:\n"
            "    if key in items:\n"
            "        val = items[key]\n"
            "        items.pop(key)\n"
            "        return val\n"
            "    return None\n"
        ),
    ],
    ids=[
        "nullable-value-union",
        "optional-value",
        "opaque-object-value",
        "none-write-in-scope",
        "augassign-mutation",
        "delete-in-body",
        "pop-in-body",
    ],
)
def test_skips_nullable_and_mutating_patterns(tmp_path: Path, source: str) -> None:
    assert _run(tmp_path, source) == []


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [("", 0), (": Row", 0), (": dict", 0), (": dict[str, str]", 1)],
    ids=["unannotated", "named-type", "bare-dict", "non-none-values"],
)
def test_string_literal_key_needs_proven_non_none_values(tmp_path: Path, annotation: str, expected: int) -> None:
    source = f'def validate(row{annotation}) -> None:\n    if "text" in row:\n        require_text(row["text"])\n'
    assert len(_run(tmp_path, source)) == expected


@pytest.mark.parametrize(
    ("before", "after"),
    [('    found = "default"\n', "    return found\n"), ("    global found\n", "    return None\n")],
    ids=["default-read-after-branch", "global-binding"],
)
def test_leading_assignment_fix_keeps_binding_used_outside_branch(tmp_path: Path, before: str, after: str) -> None:
    source = (
        "def label(names: dict[str, str], key: str) -> object:\n"
        f"{before}"
        "    if key in names:\n"
        "        found = names[key]\n"
        "        record(found)\n"
        f"{after}"
    )
    path = tmp_path / "lookup.py"
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].fixes == ()


def test_skips_tests_and_respects_suppression(tmp_path: Path) -> None:
    source = "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return d[k]\n    return 0\n"
    assert _run(tmp_path, source, rel="tests/test_lookup.py") == []

    suppressed = (
        "def f(d: dict[str, int], k: str) -> int:\n"
        "    if k in d:  # sarj-noqa: SARJ724 -- intentional check\n"
        "        return d[k]\n"
        "    return 0\n"
    )
    assert _run(tmp_path, suppressed) == []


@pytest.mark.parametrize(
    ("source", "expected_fixed"),
    [
        (
            (
                "def parse(words: dict[str, str], word: str) -> str:\n"
                "    if word.isdigit():\n"
                "        return word\n"
                "    elif word in words:\n"
                "        return words[word]\n"
                '    return ""\n'
            ),
            (
                "def parse(words: dict[str, str], word: str) -> str:\n"
                "    if word.isdigit():\n"
                "        return word\n"
                "    elif (value := words.get(word)) is not None:\n"
                "        return value\n"
                '    return ""\n'
            ),
        ),
        (
            (
                "def render(registry: dict[str, object], section: str) -> list[str]:\n"
                "    return []\n"
                "\n"
                "def collect(registry: dict[str, str], section: str, out: list[str]) -> None:\n"
                "    if section in registry:\n"
                "        text = registry[section].strip(\n"
                '            " "\n'
                "        )\n"
                "        if text:\n"
                "            out.append(text)\n"
            ),
            (
                "def render(registry: dict[str, object], section: str) -> list[str]:\n"
                "    return []\n"
                "\n"
                "def collect(registry: dict[str, str], section: str, out: list[str]) -> None:\n"
                "    if (value := registry.get(section)) is not None:\n"
                "        text = value.strip(\n"
                '            " "\n'
                "        )\n"
                "        if text:\n"
                "            out.append(text)\n"
            ),
        ),
        (
            (
                "def save(state: dict[str, str], key: str, write) -> None:\n"
                "    if key in state:\n"
                "        write(\n"
                "            {key: state[key]}\n"
                "        )\n"
            ),
            (
                "def save(state: dict[str, str], key: str, write) -> None:\n"
                "    if (value := state.get(key)) is not None:\n"
                "        write(\n"
                "            {key: value}\n"
                "        )\n"
            ),
        ),
        (
            (
                "from typing import Final as _Final\n\n"
                'TENS: _Final[dict[str, int]] = {"ten": 10}\n\n'
                "def parse_ten(word: str) -> int:\n"
                "    if word in TENS:\n"
                "        return TENS[word]\n"
                "    return 0\n"
            ),
            (
                "from typing import Final as _Final\n\n"
                'TENS: _Final[dict[str, int]] = {"ten": 10}\n\n'
                "def parse_ten(word: str) -> int:\n"
                "    if (value := TENS.get(word)) is not None:\n"
                "        return value\n"
                "    return 0\n"
            ),
        ),
        (
            (
                "def lookup(ctx, key: str) -> str:\n"
                "    with ctx:\n"
                "        tokens: dict[str, str] = {}\n"
                "    if key in tokens:\n"
                "        return tokens[key]\n"
                '    return ""\n'
            ),
            (
                "def lookup(ctx, key: str) -> str:\n"
                "    with ctx:\n"
                "        tokens: dict[str, str] = {}\n"
                "    if (value := tokens.get(key)) is not None:\n"
                "        return value\n"
                '    return ""\n'
            ),
        ),
        (
            (
                "from collections.abc import Mapping\n\n"
                "def map_tolerant[T: str](table: Mapping[str, T], key: str, fallback: T) -> T:\n"
                "    if key in table:\n"
                "        return table[key]\n"
                "    return fallback\n"
            ),
            (
                "from collections.abc import Mapping\n\n"
                "def map_tolerant[T: str](table: Mapping[str, T], key: str, fallback: T) -> T:\n"
                "    if (value := table.get(key)) is not None:\n"
                "        return value\n"
                "    return fallback\n"
            ),
        ),
        (
            (
                "def _load_items() -> dict[str, str]:\n"
                '    return {"a": "b"}\n\n'
                "def read_item(key: str) -> str:\n"
                "    items = _load_items()\n"
                "    if key in items:\n"
                "        return items[key]\n"
                '    return ""\n'
            ),
            (
                "def _load_items() -> dict[str, str]:\n"
                '    return {"a": "b"}\n\n'
                "def read_item(key: str) -> str:\n"
                "    items = _load_items()\n"
                "    if (value := items.get(key)) is not None:\n"
                "        return value\n"
                '    return ""\n'
            ),
        ),
        (
            (
                "from typing import NamedTuple\n\n"
                "class _View(NamedTuple):\n"
                "    maps: dict[str, dict[str, int]]\n"
                "    lists: dict[str, list[int]]\n\n"
                "def _make_view() -> _View:\n"
                "    return _View({}, {})\n\n"
                "def total(key: str) -> int:\n"
                "    view = _make_view()\n"
                "    cost = 0\n"
                "    if key in view.maps:\n"
                "        cost += sum(v for v in view.maps[key].values())\n"
                "    if key in view.lists:\n"
                "        cost += sum(v for v in view.lists[key])\n"
                "    return cost\n"
            ),
            (
                "from typing import NamedTuple\n\n"
                "class _View(NamedTuple):\n"
                "    maps: dict[str, dict[str, int]]\n"
                "    lists: dict[str, list[int]]\n\n"
                "def _make_view() -> _View:\n"
                "    return _View({}, {})\n\n"
                "def total(key: str) -> int:\n"
                "    view = _make_view()\n"
                "    cost = 0\n"
                "    if (value := view.maps.get(key)) is not None:\n"
                "        cost += sum(v for v in value.values())\n"
                "    if (found := view.lists.get(key)) is not None:\n"
                "        cost += sum(v for v in found)\n"
                "    return cost\n"
            ),
        ),
        (
            (
                "def label(code: str) -> str:\n"
                '    labels = {"a": "Alpha", "b": "Beta"}\n'
                "    if code in labels:\n"
                '        return f"Code {labels[code]}"\n'
                "    return code\n"
            ),
            (
                "def label(code: str) -> str:\n"
                '    labels = {"a": "Alpha", "b": "Beta"}\n'
                "    if (value := labels.get(code)) is not None:\n"
                '        return f"Code {value}"\n'
                "    return code\n"
            ),
        ),
        (
            (
                "from typing import Final\n\n"
                '_REFUSALS: Final[dict[bool, str]] = {True: "over_cap"}\n\n'
                "def handle(state, error: bool) -> str:\n"
                "    if error in _REFUSALS:\n"
                "        state.amount = None\n"
                "        return _REFUSALS[error]\n"
                '    return ""\n'
            ),
            (
                "from typing import Final\n\n"
                '_REFUSALS: Final[dict[bool, str]] = {True: "over_cap"}\n\n'
                "def handle(state, error: bool) -> str:\n"
                "    if (value := _REFUSALS.get(error)) is not None:\n"
                "        state.amount = None\n"
                "        return value\n"
                '    return ""\n'
            ),
        ),
        (
            (
                "def patch_role(role: bool, name: str) -> dict[bool, dict[str, str]]:\n"
                '    templates: dict[bool, dict[str, str]] = {True: {"x": "1"}}\n'
                "    if role in templates:\n"
                '        text = "\\n" + templates[role][name]\n'
                "        templates[role][name] = text.strip()\n"
                "    return templates\n"
            ),
            (
                "def patch_role(role: bool, name: str) -> dict[bool, dict[str, str]]:\n"
                '    templates: dict[bool, dict[str, str]] = {True: {"x": "1"}}\n'
                "    if (value := templates.get(role)) is not None:\n"
                '        text = "\\n" + value[name]\n'
                "        value[name] = text.strip()\n"
                "    return templates\n"
            ),
        ),
        (
            (
                "def nested(d1: dict[str, str], d2: dict[str, str], k1: str, k2: str) -> tuple[str, str] | None:\n"
                "    if k1 in d1:\n"
                "        first = d1[k1].strip()\n"
                "        if k2 in d2:\n"
                "            return first, d2[k2]\n"
                "    return None\n"
            ),
            (
                "def nested(d1: dict[str, str], d2: dict[str, str], k1: str, k2: str) -> tuple[str, str] | None:\n"
                "    if (value := d1.get(k1)) is not None:\n"
                "        first = value.strip()\n"
                "        if (found := d2.get(k2)) is not None:\n"
                "            return first, found\n"
                "    return None\n"
            ),
        ),
        (
            (
                "def avoid_except_name(d: dict[str, str], k: str) -> str:\n"
                "    try:\n"
                "        if k in d:\n"
                "            return d[k]\n"
                "    except KeyError as value:\n"
                "        return str(value)\n"
                '    return ""\n'
            ),
            (
                "def avoid_except_name(d: dict[str, str], k: str) -> str:\n"
                "    try:\n"
                "        if (found := d.get(k)) is not None:\n"
                "            return found\n"
                "    except KeyError as value:\n"
                "        return str(value)\n"
                '    return ""\n'
            ),
        ),
    ],
    ids=[
        "elif-branch",
        "multi-stmt-multiline-receiver-first",
        "multiline-single-stmt",
        "aliased-final-import",
        "nested-block-annassign",
        "bounded-pep695-type-param",
        "same-module-function-return-type",
        "same-module-namedtuple-fields-and-distinct-names",
        "unaliased-local-dict-literal",
        "private-final-dict-literal-with-attr-write",
        "multi-use-unaliased-local-dict",
        "nested-ifs-distinct-names",
        "except-handler-name-collision",
    ],
)
def test_widened_autofix_cases_and_idempotence(tmp_path: Path, source: str, expected_fixed: str) -> None:
    path = tmp_path / "app/lookup.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed
    path.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [path]) == []


@pytest.mark.parametrize(
    "source",
    [
        (
            "from collections.abc import Mapping\n\n"
            "def read_generic[V](d: Mapping[str, V], k: str) -> V | None:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return None\n"
        ),
        (
            "from typing import TypeVar\n\n"
            'T = TypeVar("T")\n\n'
            "def read_typevar(d: dict[str, T], k: str) -> T | None:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return None\n"
        ),
        (
            "type MaybeStr = str | None\n\n"
            "def read_alias(d: dict[str, MaybeStr], k: str) -> MaybeStr:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return None\n"
        ),
        (
            "def read_after_call(d: dict[str, str], k: str, refresh) -> str:\n"
            "    if k in d:\n"
            "        refresh()\n"
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "async def read_after_await(d: dict[str, str], k: str, sync) -> str:\n"
            "    if k in d:\n"
            "        await sync()\n"
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "def lazy_gen(d: dict[str, int], k: str, xs: list[int]):\n"
            "    if k in d:\n"
            "        return (x + d[k] for x in xs)\n"
            "    return ()\n"
        ),
        (
            "def read_in_loop_with_call(d: dict[str, int], k: str, xs: list[int], touch) -> list[int]:\n"
            "    out: list[int] = []\n"
            "    if k in d:\n"
            "        for x in xs:\n"
            "            touch(x)\n"
            "            out.append(d[k])\n"
            "    return out\n"
        ),
        (
            "def escaped_literal(k: str, register) -> str:\n"
            '    labels = {"a": "Alpha"}\n'
            "    register(labels)\n"
            "    if k in labels:\n"
            "        return labels[k]\n"
            '    return ""\n'
        ),
        (
            "def decorated_loader():\n"
            "    return lambda fn: fn\n\n"
            "@decorated_loader()\n"
            "def _load() -> dict[str, str]:\n"
            '    return {"a": "b"}\n\n'
            "def read(k: str) -> str:\n"
            "    d = _load()\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "def multiline_subscript_with_comment(d: dict[str, str], k: str) -> str:\n"
            "    if k in d:\n"
            "        return d[\n"
            "            k  # keep comment\n"
            "        ]\n"
            '    return ""\n'
        ),
        (
            "def call_before_arg(d: dict[str, str], k: str, prep, sink) -> None:\n"
            "    if k in d:\n"
            "        sink(prep(), d[k])\n"
        ),
        (
            "def call_before_dict_key(d: dict[str, str], k: str, prep) -> dict[str, str]:\n"
            "    if k in d:\n"
            '        return {"first": prep(), d[k]: "second"}\n'
            "    return {}\n"
        ),
        (
            "def bound_method_escapes(k: str, register) -> str:\n"
            '    labels = {"a": "Alpha"}\n'
            "    register(labels.get)\n"
            "    if k in labels:\n"
            "        return labels[k]\n"
            '    return ""\n'
        ),
        (
            "def read_inside_for_body(d: dict[str, int], k: str, xs: list[int]) -> list[int]:\n"
            "    out: list[int] = []\n"
            "    if k in d:\n"
            "        for x in xs:\n"
            "            out.append(x + d[k])\n"
            "    return out\n"
        ),
        (
            '_LABELS = {"a": "Alpha", "b": "Beta"}\n\n'
            "def mutated_attr_key(box) -> str:\n"
            "    if box.key in _LABELS:\n"
            '        box.key = "b"\n'
            "        return _LABELS[box.key]\n"
            '    return ""\n'
        ),
        (
            '_LABELS = {"a": "Alpha", "b": "Beta"}\n'
            'CURRENT_KEY = "a"\n\n'
            "def mutated_global_key(switch) -> str:\n"
            "    if CURRENT_KEY in _LABELS:\n"
            "        switch()\n"
            "        return _LABELS[CURRENT_KEY]\n"
            '    return ""\n'
        ),
        (
            "def read_inside_listcomp(d: dict[str, int], k: str, xs) -> list[int]:\n"
            "    if k in d:\n"
            "        return [x + d[k] for x in xs]\n"
            "    return []\n"
        ),
        (
            "def lambda_default_side_effect(d: dict[str, str], k: str, mutate) -> str:\n"
            "    if k in d:\n"
            "        fn = lambda x=mutate(): x\n"
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "def match_guard_fallthrough(d: dict[str, str], k: str, x: int, check) -> str:\n"
            "    if k in d:\n"
            "        match x:\n"
            "            case 1 if check():\n"
            '                return "one"\n'
            "            case _:\n"
            "                return d[k]\n"
            '    return ""\n'
        ),
        (
            "def _wrap[T](val: T) -> dict[str, T]:\n"
            '    return {"a": val}\n\n'
            "def call_generic_return(k: str) -> object:\n"
            "    items = _wrap(None)\n"
            "    if k in items:\n"
            "        return items[k]\n"
            '    return "missing"\n'
        ),
        (
            "from typing import NamedTuple\n\n"
            "class _Box[V](NamedTuple):\n"
            "    items: dict[str, V]\n\n"
            "def read_generic_box(box: _Box, k: str) -> object:\n"
            "    if k in box.items:\n"
            "        return box.items[k]\n"
            '    return "missing"\n'
        ),
        (
            "def constrained_nullable[T: (str, None)](d: dict[str, T], k: str) -> T | str:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "from typing import TypeVar\n\n"
            "type MaybeStr = str | None\n"
            'T = TypeVar("T", bound=MaybeStr)\n\n'
            "def bound_to_nullable_alias(d: dict[str, T], k: str) -> T | str:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "def outer[T]():\n"
            "    def inner(d: dict[str, T], k: str) -> T | str:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            '        return "missing"\n'
            "    return inner\n"
        ),
        (
            "from typing import Any as _Any\n\n"
            "def aliased_any(d: dict[str, _Any], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            'def string_forward_ref(d: dict[str, "str | None"], k: str) -> object:\n'
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "def later_annassign_does_not_dominate(dicts: list[dict[str, str | None]], k: str) -> str | None:\n"
            "    for d in dicts:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    d: dict[str, str] = {}\n"
            '    return "missing"\n'
        ),
        (
            '_DATA = {"a": "b"}\n\n'
            "def param_shadows_module_literal(_DATA, key: str) -> object:\n"
            "    if key in _DATA:\n"
            "        return _DATA[key]\n"
            '    return "missing"\n'
        ),
        (
            "def single_line_if_suite(d: dict[str, str], k: str) -> str:\n"
            '    if k in d: return d[k] + "a" * 70\n'
            '    return ""\n'
        ),
        ('_DATA: dict[str, str] = {"a": "b"}\n\nclass MyBox:\n    if "a" in _DATA:\n        A = _DATA["a"]\n'),
        (
            "def closure_captures_leading_assign(d: dict[str, str], keys: list[str]):\n"
            "    fns = []\n"
            "    for k in keys:\n"
            "        if k in d:\n"
            "            x = d[k]\n"
            "            fns.append(lambda: x)\n"
            "    return fns\n"
        ),
        (
            "def augassign_mutates_alias(d: dict[str, str], k: str, alias: dict[str, str]) -> str:\n"
            "    if k in d:\n"
            '        alias |= {k: "MUTATED"}\n'
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "def unpack_side_effect(d: dict[str, str], k: str, it) -> str:\n"
            "    if k in d:\n"
            "        a, b = it\n"
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "def match_pattern_rebinds_key(d: dict[str, str], k: str, x: str) -> str:\n"
            "    if k in d:\n"
            "        match x:\n"
            "            case k:\n"
            "                return d[k]\n"
            '    return ""\n'
        ),
        (
            "def nonlocal_mutates_key(k: str) -> str:\n"
            '    d: dict[str, str] = {"a": "first", "b": "second"}\n'
            "    def swap() -> None:\n"
            "        nonlocal k\n"
            '        k = "b"\n'
            "    if k in d:\n"
            "        swap()\n"
            "        return d[k]\n"
            '    return ""\n'
        ),
        (
            "def debug_fstring_expr(d: dict[str, str], k: str) -> str:\n"
            "    if k in d:\n"
            '        return f"{d[k]=}"\n'
            '    return ""\n'
        ),
        (
            "def pep750_tstring_expr(d: dict[str, str], k: str):\n"
            "    if k in d:\n"
            '        return t"{d[k]}"\n'
            "    return None\n"
        ),
        (
            "def except_rebinds_key_on_immutable_map(k: str) -> str:\n"
            '    d: dict[str, str] = {"a": "first"}\n'
            "    if k in d:\n"
            "        try:\n"
            "            raise KeyError\n"
            "        except KeyError as k:\n"
            "            return str(d[k])\n"
            '    return ""\n'
        ),
        (
            "from typing import TYPE_CHECKING, Any\n\n"
            "if TYPE_CHECKING:\n"
            "    type Token = str\n"
            "else:\n"
            "    Token = Any\n\n"
            "def type_checking_else_alias(d: dict[str, Token], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            'DATA: dict[str, str] = {"a": "b"}\n\n'
            "def outer_shadows_module_annotation(DATA: dict[str, str | None]):\n"
            "    def inner(k: str) -> str | None:\n"
            "        if k in DATA:\n"
            "            return DATA[k]\n"
            '        return "missing"\n'
            "    return inner\n"
        ),
        (
            "from typing import NamedTuple\n\n"
            "class _View(NamedTuple):\n"
            "    items: dict[str, str]\n\n"
            "def local_class_shadows_module_class(k: str) -> str | None:\n"
            "    class _View(NamedTuple):\n"
            "        items: dict[str, str | None]\n"
            '    view: _View = _View({"a": None})\n'
            "    if k in view.items:\n"
            "        return view.items[k]\n"
            '    return "missing"\n'
        ),
        (
            "class Foo:\n"
            "    items: dict[str, str]\n\n"
            "    @staticmethod\n"
            "    def read(self, k: str) -> object:\n"
            "        if k in self.items:\n"
            "            return self.items[k]\n"
            '        return "missing"\n'
        ),
        (
            'DATA: dict[str, str] = {"a": "b"}\n'
            "if True:\n"
            '    DATA = {"a": None}\n\n'
            "def rebound_module_annotation(k: str) -> object:\n"
            "    if k in DATA:\n"
            "        return DATA[k]\n"
            '    return "missing"\n'
        ),
        (
            "from typing import Union\n\n"
            "def single_arg_union_nullable(d: dict[str, Union[str | None]], k: str) -> str | None:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "class Box[T]:\n"
            "    def get_val[U: T](self, d: dict[str, U], k: str) -> U | str:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            '        return "missing"\n'
        ),
        (
            "type Identity[T] = T\n\n"
            "def generic_type_alias(d: dict[str, Identity[str | None]], k: str) -> str | None:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "from types import NoneType\n\n"
            "def none_type_union(d: dict[str, str | NoneType], k: str) -> str | None:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "from typing import Any as _Any\n\n"
            "def unrelated():\n"
            "    _Any = 1\n"
            "    return _Any\n\n"
            "def shadowed_elsewhere_any(d: dict[str, _Any], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "from typing import Final\n\n"
            "def wrapped_nullable_value(d: dict[str, Final[str | None]], k: str) -> str | None:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "def local_nullable_alias(k: str) -> str | None:\n"
            "    type MaybeStr = str | None\n"
            '    d: dict[str, MaybeStr] = {"a": None}\n'
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "class _Box:\n"
            "    items: dict[str, str]\n"
            '    items = property(lambda self: {"a": None})\n\n'
            "def descriptor_field(b: _Box, k: str) -> object:\n"
            "    if k in b.items:\n"
            "        return b.items[k]\n"
            '    return "missing"\n'
        ),
        (
            "def subscript_key_index_rebound(d: dict[str, str], keys: list[str], i: int) -> str:\n"
            "    if keys[i] in d:\n"
            "        i = 1\n"
            "        return d[keys[i]]\n"
            '    return ""\n'
        ),
        (
            "def starred_unpack_side_effect(d: dict[str, str], k: str, g) -> list[object]:\n"
            "    if k in d:\n"
            "        return [*g, d[k]]\n"
            "    return []\n"
        ),
        (
            "def dict_unpack_side_effect(d: dict[str, str], k: str, m) -> dict[str, object]:\n"
            "    if k in d:\n"
            '        return {**m, "val": d[k]}\n'
            "    return {}\n"
        ),
        (
            "def binop_side_effect_before_read(d: dict[str, str], k: str, m) -> tuple[object, str]:\n"
            "    if k in d:\n"
            "        x = m + 1\n"
            "        return x, d[k]\n"
            '    return (0, "")\n'
        ),
        (
            "def property_read_before_subscript(d: dict[str, str], k: str, t) -> tuple[object, str]:\n"
            "    if k in d:\n"
            "        x = t.fire\n"
            "        return x, d[k]\n"
            '    return (0, "")\n'
        ),
        (
            "def augassign_subscript_target_side_effect(d: dict[str, str], k: str, box) -> None:\n"
            "    if k in d:\n"
            "        box[0] += d[k]\n"
        ),
        (
            "def match_value_pattern_side_effect(d: dict[str, str], k: str, x, trigger) -> str:\n"
            "    if k in d:\n"
            "        match x:\n"
            "            case trigger.val:\n"
            '                return ""\n'
            "            case _:\n"
            "                return d[k]\n"
            '    return ""\n'
        ),
        (
            "type T = str | None\n\n"
            "class Foo:\n"
            "    items: dict[str, T]\n\n"
            "    def read[T: str](self, k: str) -> object:\n"
            "        if k in self.items:\n"
            "            return self.items[k]\n"
            '        return "missing"\n'
        ),
        (
            "type T = str | None\n\n"
            "class Outer[U: T]:\n"
            "    def inner[T: str](self, d: dict[str, U], k: str) -> object:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            '        return "missing"\n'
        ),
        (
            "class _Box:\n"
            "    items: dict[str, str]\n\n"
            "def type_param_shadows_module_class[_Box](box: _Box, k: str) -> object:\n"
            "    if k in box.items:\n"
            "        return box.items[k]\n"
            '    return "missing"\n'
        ),
        (
            "type T = str\n\n"
            "class _Box:\n"
            "    type T = str | None\n"
            "    items: dict[str, T]\n\n"
            "def closed_class_body_alias_shadows(box: _Box, k: str) -> object:\n"
            "    if k in box.items:\n"
            "        return box.items[k]\n"
            '    return "missing"\n'
        ),
        (
            "class Foo:\n"
            "    def __init__(self, flag: bool) -> None:\n"
            "        if flag:\n"
            '            self.items: dict[str, str] = {"a": "x"}\n'
            "        else:\n"
            '            self.items: dict[str, str | None] = {"a": None}\n\n'
            "    def read(self, k: str) -> object:\n"
            "        if k in self.items:\n"
            "            return self.items[k]\n"
            '        return "missing"\n'
        ),
        (
            "from typing import Protocol\n\n"
            "class HasHash(Protocol):\n"
            "    def __hash__(self) -> int: ...\n\n"
            "def protocol_value_type(d: dict[str, HasHash], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "class _Base:\n"
            "    @property\n"
            "    def items(self) -> dict[str, str]:\n"
            '        return {"a": "1"}\n\n'
            "class _Child(_Base):\n"
            "    items: dict[str, str]\n\n"
            "def inherited_property_on_closed_class(b: _Child, k: str) -> object:\n"
            "    if k in b.items:\n"
            "        return b.items[k]\n"
            '    return "missing"\n'
        ),
        (
            'DATA: dict[str, str] = {"a": "b"}\n'
            '_ = (DATA := {"a": None})\n\n'
            "def walrus_rebinds_module_annotation(k: str) -> object:\n"
            "    if k in DATA:\n"
            "        return DATA[k]\n"
            '    return "missing"\n'
        ),
        (
            'DATA: dict[str, str] = {"a": "b"}\n'
            'match {"a": None}:\n'
            "    case DATA:\n"
            "        pass\n\n"
            "def match_rebinds_module_annotation(k: str) -> object:\n"
            "    if k in DATA:\n"
            "        return DATA[k]\n"
            '    return "missing"\n'
        ),
    ],
    ids=[
        "pep695-type-param",
        "typevar-value",
        "nullable-type-alias",
        "intervening-call-before-read",
        "intervening-await-before-read",
        "lazy-generator-body",
        "loop-call-before-read",
        "escaped-local-literal",
        "decorated-function-return",
        "multiline-subscript-comment",
        "call-in-earlier-argument",
        "call-before-later-dict-key",
        "bound-method-escapes",
        "read-inside-for-body",
        "mutated-attr-key-on-immutable-map",
        "mutated-global-key-on-immutable-map",
        "read-inside-listcomp",
        "lambda-default-side-effect",
        "match-guard-fallthrough",
        "generic-callee-return-type-param",
        "generic-closed-class-type-param",
        "pep695-constrained-nullable",
        "typevar-bound-to-nullable-alias",
        "outer-function-pep695-type-param",
        "aliased-any-import",
        "string-forward-ref-value-type",
        "later-annassign-after-for-loop",
        "param-shadows-module-literal",
        "single-line-if-suite",
        "class-body-if",
        "closure-captures-leading-assign",
        "augassign-mutates-alias",
        "unpack-side-effect",
        "match-pattern-rebinds-key",
        "nonlocal-mutates-key",
        "debug-fstring-expr",
        "pep750-tstring-expr",
        "except-rebinds-key-on-immutable-map",
        "type-checking-else-alias",
        "outer-shadows-module-annotation",
        "local-class-shadows-module-class",
        "staticmethod-self-attr",
        "rebound-module-annotation",
        "single-arg-union-nullable",
        "pep695-bound-by-nullable-type-param",
        "generic-type-alias",
        "none-type-union",
        "shadowed-elsewhere-any",
        "wrapped-nullable-value",
        "local-nullable-alias",
        "descriptor-field",
        "subscript-key-index-rebound",
        "starred-unpack-side-effect",
        "dict-unpack-side-effect",
        "binop-side-effect-before-read",
        "property-read-before-subscript",
        "augassign-subscript-target-side-effect",
        "match-value-pattern-side-effect",
        "method-type-param-leaks-into-class-attr",
        "inner-type-param-leaks-into-outer-bound",
        "type-param-shadows-module-class",
        "closed-class-body-alias-shadows",
        "branching-init-self-attr-annotations",
        "protocol-value-type",
        "inherited-property-on-closed-class",
        "walrus-rebinds-module-annotation",
        "match-rebinds-module-annotation",
    ],
)
def test_refuses_unsafe_autofix_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/lookup.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_preserves_semicolon_sibling_statement(tmp_path: Path) -> None:
    source = (
        "def semicolon_leading_assign(d: dict[str, str], k: str, sink) -> str:\n"
        "    if k in d:\n"
        "        x = d[k]; sink(x)\n"
        "        return x\n"
        '    return ""\n'
    )
    path = tmp_path / "app/semi.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert "sink(x)" in fixed
    assert (
        fixed == "def semicolon_leading_assign(d: dict[str, str], k: str, sink) -> str:\n"
        "    if (value := d.get(k)) is not None:\n"
        "        x = value; sink(x)\n"
        "        return x\n"
        '    return ""\n'
    )


def test_nested_overlapping_if_fixes_do_not_conflict(tmp_path: Path) -> None:
    source = (
        "def lookup(k1: bool, k2: str) -> str:\n"
        '    outer: dict[bool, dict[str, str]] = {True: {"b": "c"}}\n'
        "    if k1 in outer:\n"
        "        if k2 in outer[k1]:\n"
        "            return outer[k1][k2]\n"
        '    return ""\n'
    )
    path = tmp_path / "app/nested.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed_once = fix_source(path, source, rule_ids=[_RULE])
    assert "outer.get(k1)" in fixed_once
    assert fixed_once != source
    path.write_text(fixed_once, encoding="utf-8")
    fixed_twice = fix_source(path, fixed_once, rule_ids=[_RULE])
    assert fixed_twice == fixed_once


@pytest.mark.parametrize(
    "source",
    [
        (
            "def f(d: dict[str, int], k: str, a: int, b: int) -> bool:\n"
            "    if k in d:\n"
            "        return a < b < d[k]\n"
            "    return False\n"
        ),
        (
            "def f(d: dict[str, str], k: str, flag: object) -> str:\n"
            "    if k in d:\n"
            "        return str(flag and d[k])\n"
            '    return ""\n'
        ),
        (
            "def f(d: dict[str, str], k: str, cond: object) -> str:\n"
            "    if k in d:\n"
            "        if cond:\n"
            "            return d[k]\n"
            '    return ""\n'
        ),
        (
            "def f(d: dict[str, str], k: str, x: object) -> str:\n"
            "    if k in d:\n"
            '        return f"{x!r:{d[k]}}"\n'
            '    return ""\n'
        ),
    ],
    ids=["chained-compare", "boolop-short-circuit", "nested-if-cond", "format-spec"],
)
def test_refuses_chained_compare_boolop_and_format_spec_before_use(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/eval_order.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        (
            "def f(d: dict[int, str], code: int | None) -> str:\n"
            "    if code in d:\n"
            "        return d[code]\n"
            '    return ""\n'
        ),
        (
            "from typing import Optional\n\n"
            "def f(d: dict[str, str], explain: Optional[str]) -> str:\n"
            "    if explain in d:\n"
            "        return d[explain]\n"
            '    return ""\n'
        ),
        ("def f(d: dict[str, int], key: str | int) -> int:\n    if key in d:\n        return d[key]\n    return 0\n"),
    ],
    ids=["optional-pipe-none-key", "typing-optional-key", "multi-type-union-key"],
)
def test_refuses_unnarrowed_union_key_for_dict_get_typing(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/union_key.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_allows_optional_key_after_none_guard(tmp_path: Path) -> None:
    source = (
        "def f(d: dict[str, str], key: str | None) -> str:\n"
        "    if key is None:\n"
        '        return ""\n'
        "    if key in d:\n"
        "        return d[key]\n"
        '    return ""\n'
    )
    path = tmp_path / "app/narrowed_key.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert "if (value := d.get(key)) is not None:" in fixed
    assert "return value" in fixed


@pytest.mark.parametrize(
    "source",
    [
        (
            "def f(d: dict[str, int], k: str, cond: object) -> int:\n"
            "    if k in d:\n"
            "        match 1:\n"
            "            case _ if cond:\n"
            "                return d[k]\n"
            "    return 0\n"
        ),
        (
            '_MAP = {"a": 1}\n\n'
            "def f(k: object) -> int:\n"
            "    if k in _MAP:\n"
            '        k.val = "b"\n'
            "        return _MAP[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import final\n\n"
            "@final\n"
            "class _Box:\n"
            "    data: dict[str, int]\n\n"
            "def identity[_Box](x: _Box) -> _Box:\n"
            "    return x\n\n"
            "def f(nb: object, k: str) -> int | None:\n"
            "    box = identity(nb)\n"
            "    if k in box.data:\n"
            "        return box.data[k]\n"
            "    return 0\n"
        ),
        ("def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return d[k]or 0\n    return -1\n"),
        (
            "class Outer[T: int]:\n"
            "    def f[T, U: T](self, d: dict[str, U], k: str) -> object:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            '        return "missing"\n'
        ),
        (
            "def f(d: dict[str, int], k: str, hm: object) -> dict[object, int]:\n"
            "    if k in d:\n"
            '        return {hm: 1, "target": d[k]}\n'
            "    return {}\n"
        ),
        (
            "def f(d: dict[str, int], k: str, hm: object) -> set[object]:\n"
            "    if k in d:\n"
            "        return {hm, d[k]}\n"
            "    return set()\n"
        ),
        (
            "class Base:\n"
            "    data: dict[str, int]\n\n"
            "    def get_val(self, k: str) -> int:\n"
            "        if k in self.data:\n"
            "            return self.data[k]\n"
            "        return 0\n"
        ),
        (
            "from typing import final\n\n"
            "@final\n"
            "class C(metaclass=type):\n"
            "    data: dict[str, int]\n\n"
            "    def get_val(self, k: str) -> int:\n"
            "        if k in self.data:\n"
            "            return self.data[k]\n"
            "        return 0\n"
        ),
        (
            "class _C:\n"
            "    data: dict[str, int]\n\n"
            "    def get_val(self: object, k: str) -> int:\n"
            "        if k in self.data:\n"
            "            return self.data[k]\n"
            "        return 0\n"
        ),
        (
            "class _Box[T: int]:\n"
            "    data: dict[str, T]\n\n"
            "class Sub(_Box[int]):\n"
            "    pass\n\n"
            "def f(b: _Box[int], k: str) -> int:\n"
            "    if k in b.data:\n"
            "        return b.data[k]\n"
            "    return 0\n"
        ),
        (
            "class _Box:\n"
            "    data: dict[str, int]\n\n"
            "def make_sub() -> type:\n"
            "    class _Sub(_Box):\n"
            "        pass\n"
            "    return _Sub\n\n"
            "def f(b: _Box, k: str) -> int:\n"
            "    if k in b.data:\n"
            "        return b.data[k]\n"
            "    return 0\n"
        ),
        (
            "class _Weird:\n"
            "    def __init__(this, self: object) -> None:\n"
            "        self.data: dict[str, int] = {}\n\n"
            "    def get_val(self, k: str) -> int:\n"
            "        if k in self.data:\n"
            "            return self.data[k]\n"
            "        return 0\n"
        ),
        (
            "from pathlib import Path\n\n"
            "def _hack(x=(Path := object)) -> object:\n"
            "    return x\n\n"
            "def f(d: dict[str, Path], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return None\n"
        ),
        (
            "from typing import Protocol\n\n"
            "Proto = Protocol\n\n"
            "class MyProto(Proto):\n"
            "    def __repr__(self) -> str: ...\n\n"
            "def f(d: dict[str, MyProto], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
    ],
    ids=[
        "match-guard-bool-side-effect",
        "mutable-untyped-key-with-private-dict",
        "callee-pep695-type-param-shadowing-class",
        "adjacent-keyword-token-merge",
        "sibling-pep695-type-param-bound",
        "dict-literal-non-constant-key-hash",
        "set-literal-non-constant-elt-hash",
        "non-final-public-self-attr",
        "metaclass-self-attr",
        "annotated-self-param",
        "generic-subclass-of-private-class",
        "nested-subclass-of-private-class",
        "init-non-self-first-param",
        "module-func-default-walrus-rebinding-import",
        "aliased-protocol-base",
    ],
)
def test_refuses_round4_soundness_and_syntax_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/r4_case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        ('def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        _ = "éé"; return d[k]or 0\n    return 0\n'),
        (
            "def f(k: str) -> int:\n"
            '    d: dict[str, int] = {"a": 1, "b": 2}\n'
            "    if k in d:\n"
            '        _ = lambda x=(k := "b"): x\n'
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "from pathlib import Path\n\n"
            "_ = lambda x=(Path := object): x\n\n"
            "def f(d: dict[str, Path], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "from pathlib import Path\n\n"
            "if True:\n"
            "    def _hack(x=(Path := object)) -> object:\n"
            "        return x\n\n"
            "def f(d: dict[str, Path], k: str) -> object:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "class _Box:\n"
            "    data: dict[str, int]\n"
            "    def __init__(self, data: dict[str, int]) -> None:\n"
            "        self.data = data\n"
            "    def f(self, k: str, other: object) -> object:\n"
            "        _ = lambda x=(self := other): x\n"
            "        if k in self.data:\n"
            "            return self.data[k]\n"
            '        return "missing"\n'
        ),
        (
            "def flip() -> None:\n"
            "    pass\n\n"
            "def f(k: str) -> int:\n"
            '    d: dict[str, int] = {"a": 1, "b": 2}\n'
            "    if k in d:\n"
            "        flip()\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str | None) -> int:\n"
            "    if k is not None:\n"
            "        for _ in range(2):\n"
            "            if k in d:\n"
            "                return d[k]\n"
            "            k = None\n"
            "    return 0\n"
        ),
        (
            "from typing import Literal\n\n"
            'def f(d: dict[Literal["a", "b"], int], k: str) -> int:\n'
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "class Req:\n"
            "    key: str | None = None\n\n"
            "def f(d: dict[str, int], req: Req) -> int:\n"
            "    if req.key in d:\n"
            "        return d[req.key]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], keys: list[str | None]) -> int:\n"
            "    if keys[0] in d:\n"
            "        return d[keys[0]]\n"
            "    return 0\n"
        ),
        (
            "type MaybeStr = str | None\n\n"
            "def f(d: dict[str, int], k: MaybeStr) -> int:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "def maybe_key() -> str | None:\n"
            "    return None\n\n"
            "def f(d: dict[str, int]) -> int:\n"
            "    k = maybe_key()\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "def outer(k: str | None) -> object:\n"
            "    def inner(d: dict[str, int]) -> int:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "        return 0\n"
            "    return inner\n"
        ),
        ("def f[K: str | None](d: dict[str, int], k: K) -> int:\n    if k in d:\n        return d[k]\n    return 0\n"),
        (
            "class _Base:\n"
            "    data: dict[str, int]\n"
            "    def __init__(self) -> None:\n"
            '        self.data = {"a": 1}\n'
            "    def f(self, k: str) -> int:\n"
            "        if k in self.data:\n"
            "            return self.data[k]\n"
            "        return 0\n\n"
            "_Alias = _Base\n\n"
            "class _Sub(_Alias):\n"
            "    pass\n"
        ),
        (
            "from typing import override\n\n"
            "def outer() -> type:\n"
            "    override = staticmethod\n"
            "    class _C:\n"
            "        data: dict[str, int]\n"
            "        @override\n"
            "        def f(self, k: str) -> object:\n"
            "            if k in self.data:\n"
            "                return self.data[k]\n"
            '            return "missing"\n'
            "    return _C\n"
        ),
        (
            "def outer() -> type:\n"
            "    class object:\n"
            "        pass\n"
            "    class _Inner(object):\n"
            "        data: dict[str, int]\n"
            "        def f(self, k: str) -> int:\n"
            "            if k in self.data:\n"
            "                return self.data[k]\n"
            "            return 0\n"
            "    return _Inner\n"
        ),
    ],
    ids=[
        "utf8-adjacent-keyword-token-merge",
        "lambda-default-walrus-rebinds-key",
        "module-lambda-default-walrus-rebinds-import",
        "if-nested-def-default-walrus-rebinds-import",
        "lambda-default-walrus-rebinds-self",
        "str-subclass-stateful-key-eval-order",
        "loop-back-edge-invalidates-not-none-narrowing",
        "dict-literal-key-with-str-key",
        "attr-optional-key-expression",
        "subscript-optional-key-expression",
        "type-alias-optional-key",
        "unannotated-inferred-optional-local-key",
        "closure-optional-key",
        "bounded-typevar-optional-key",
        "aliased-subclass-of-private-field-owner",
        "shadowed-override-in-nested-class",
        "shadowed-object-base-in-nested-class",
    ],
)
def test_refuses_round6_soundness_and_type_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/r6_case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        (
            "class MutStr(str):\n"
            '    target: str = "a"\n\n'
            "def run() -> int:\n"
            '    k1, k2 = MutStr("a"), MutStr("a")\n'
            "    d: dict[str, int] = {k1: 1, k2: 2}\n"
            '    if "a" in d:\n'
            '        k1.target = "b"\n'
            '        return d["a"]\n'
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], m: dict[str, str | None], x: str) -> int:\n"
            "    k = m[x]\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "def identity[T](x: T) -> T:\n"
            "    return x\n\n"
            "def f(d: dict[str, int], raw: str | None) -> int:\n"
            "    k = identity(raw)\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "class Custom:\n"
            "    def strip(self) -> str | None:\n"
            "        return None\n\n"
            "def f(d: dict[str, int], c: Custom) -> int:\n"
            "    k = c.strip()\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import TypeVar\n\n"
            'T = TypeVar("T", str, int)\n\n'
            "def f(d: dict[str, int], k: T) -> int:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "MaybeStr = str | None\n\n"
            "def f(d: dict[str, int], k: MaybeStr) -> int:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "type Maybe[T] = T | None\n\n"
            "def f(d: dict[str, int], k: Maybe[str]) -> int:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "class Holder:\n"
            "    type K = str | None\n"
            "    def f(self, d: dict[str, int], k: K) -> int:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "        return 0\n"
        ),
        (
            "from typing import Literal\n\n"
            'KeyLit = Literal["a", "b"]\n\n'
            "def f(d: dict[KeyLit, int], k: str) -> int:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            'KEYS = ("a", 1)\n\n'
            "def f(d: dict[str, int]) -> int:\n"
            "    for k in KEYS:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], keys: list[str], raw: str | None) -> int:\n"
            "    k = raw\n"
            "    for k in keys:\n"
            "        pass\n"
            "    else:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "from contextlib import AbstractContextManager\n\n"
            "def f(d: dict[str, int], k: str | None, cm: AbstractContextManager[str | None]) -> int:\n"
            "    if k is None:\n"
            "        return 0\n"
            "    with cm as k:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str | None, x: str | None) -> int:\n"
            "    if k is None:\n"
            "        return 0\n"
            "    match x:\n"
            "        case k:\n"
            "            if k in d:\n"
            "                return d[k]\n"
            "    return 0\n"
        ),
        (
            "def may_raise() -> None:\n"
            "    raise ValueError\n\n"
            "def f(d: dict[str, int], k: str | None) -> int:\n"
            "    if k is None:\n"
            "        return 0\n"
            "    try:\n"
            "        k = None\n"
            "        may_raise()\n"
            "    except ValueError:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str | None) -> int:\n"
            "    if k is None:\n"
            "        return 0\n"
            "    res = 0\n"
            "    try:\n"
            "        k = None\n"
            "    finally:\n"
            "        if k in d:\n"
            "            res = d[k]\n"
            "    return res\n"
        ),
        (
            "def f(d: dict[str, int], k: str | None, other: str | None) -> int:\n"
            "    if k is None:\n"
            "        return 0\n"
            "    if (k := other) or True:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import final\n\n"
            "def with_prop[T](cls: type[T]) -> type[T]:\n"
            "    return cls\n\n"
            "@final\n"
            "@with_prop\n"
            "class Box:\n"
            "    data: dict[str, int]\n"
            "    def lookup(self, key: str) -> int:\n"
            "        if key in self.data:\n"
            "            return self.data[key]\n"
            "        return 0\n"
        ),
        (
            "def register[T](cls: type[T]) -> type[T]:\n"
            "    return cls\n\n"
            "@register\n"
            "class _Box:\n"
            "    data: dict[str, int]\n"
            "    def lookup(self, key: str) -> int:\n"
            "        if key in self.data:\n"
            "            return self.data[key]\n"
            "        return 0\n"
        ),
        (
            "from typing import NamedTuple\n\n"
            "class Box(NamedTuple):\n"
            "    data: dict[str, int]\n"
            "    def lookup(self, key: str) -> int:\n"
            "        if key in self.data:\n"
            "            return self.data[key]\n"
            "        return 0\n"
        ),
    ],
    ids=[
        "non-constant-dict-keys-eval-order",
        "mapping-subscript-value-optional",
        "generic-identity-return-optional",
        "non-str-custom-strip-method",
        "constrained-legacy-typevar-key",
        "implicit-module-type-alias-key",
        "generic-pep695-type-alias-key",
        "class-scoped-type-alias-key",
        "implicit-literal-alias-mapping-key",
        "mixed-type-constant-iterable-key",
        "for-else-branch-key-not-narrowed",
        "with-as-rebind-invalidates-narrowing",
        "match-case-rebind-invalidates-narrowing",
        "try-except-rebind-invalidates-narrowing",
        "try-finally-rebind-invalidates-narrowing",
        "if-body-test-walrus-invalidates-narrowing",
        "final-class-with-custom-decorator",
        "private-class-with-custom-decorator",
        "public-namedtuple-field-owner",
    ],
)
def test_refuses_round7_key_type_and_class_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/r7_case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        (
            'KEYS: list[str | None] = ["a", "b"]\n\n'
            "def f(d: dict[str, int]) -> int:\n"
            "    for k in KEYS:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "def frozenset(xs: list[str]) -> list[str | None]:\n"
            "    return [*xs, None]\n\n"
            'KEYS = frozenset(["a", "b"])\n\n'
            "def f(d: dict[str, int]) -> int:\n"
            "    for k in KEYS:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import Literal\n\n"
            '_D: dict[Literal["a"], int] = {"a": 1}\n\n'
            "def f(k: str) -> int:\n"
            "    if k in _D:\n"
            "        return _D[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import TypeVar\n\n"
            'K = TypeVar("K")\n\n'
            "def make_map(x: K) -> dict[K, int]:\n"
            "    return {x: 1}\n\n"
            "def identity(x: K) -> K:\n"
            "    return x\n\n"
            "def f(raw: str | None) -> int:\n"
            '    d = make_map("a")\n'
            "    k = identity(raw)\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], seq: list[str], i: int | slice) -> int:\n"
            "    k = seq[i]\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "class Custom:\n"
            "    def strip(self) -> str | None:\n"
            "        return None\n\n"
            "def f(d: dict[str, int], items: list[str], c: Custom) -> int:\n"
            "    s = c\n"
            "    k = s.strip()\n"
            "    for s in items:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str, flag: bool) -> int:\n"
            "    if k in d:\n"
            "        x = d[k]\n"
            "        if flag:\n"
            "            x: int = 2\n"
            "        return x\n"
            "    return 0\n"
        ),
        (
            "class Box:\n"
            "    key: str\n"
            "    def __getattr__(self, name: str) -> str:\n"
            '        return "a"\n\n'
            "def f(d: dict[str, int], obj: Box) -> int:\n"
            "    if obj.key in d:\n"
            "        return d[obj.key]\n"
            "    return 0\n"
        ),
        (
            "from typing import final\n\n"
            "def _custom_getattr(self: object, name: str) -> dict[str, int]:\n"
            '    return {"a": 1}\n\n'
            "@final\n"
            "class Box:\n"
            "    data: dict[str, int]\n"
            "    match _custom_getattr:\n"
            "        case __getattr__:\n"
            "            pass\n"
            "    def lookup(self, key: str) -> int:\n"
            "        if key in self.data:\n"
            "            return self.data[key]\n"
            "        return 0\n"
        ),
    ],
    ids=[
        "annotated-constant-iterable-preserves-annotation",
        "shadowed-frozenset-constant-iterable",
        "annotated-private-dict-literal-preserves-annotation",
        "legacy-typevar-across-distinct-calls",
        "sequence-subscript-slice-union-index",
        "strip-receiver-rebound-later-by-for-loop",
        "leading-assign-target-annotated-in-body",
        "attr-key-on-class-with-getattr",
        "match-as-getattr-binding-in-final-class",
    ],
)
def test_refuses_round8_soundness_and_type_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/r8_case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_leading_assign_backslash_continuation_falls_back_cleanly(tmp_path: Path) -> None:
    source = (
        "def f(d: dict[str, int], k: str) -> int:\n"
        "    if k in d:\n"
        "        x = d[k] \\\n"
        "        ; return x\n"
        "    return 0\n"
    )
    path = tmp_path / "app/backslash_case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == (
        "def f(d: dict[str, int], k: str) -> int:\n"
        "    if (value := d.get(k)) is not None:\n"
        "        x = value \\\n"
        "        ; return x\n"
        "    return 0\n"
    )


@pytest.mark.parametrize(
    "source",
    [
        (
            "def f(d: dict[str, int], k: str | None, flag: bool) -> int:\n"
            "    if k is None:\n"
            "        return 0\n"
            "    class _Clear:\n"
            "        nonlocal k\n"
            "        if flag:\n"
            "            k = None\n"
            "    _ = _Clear\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], items: list[str], flag: bool) -> int:\n"
            "    for k in items:\n"
            "        class _Mut:\n"
            "            nonlocal k\n"
            "            if flag:\n"
            "                k = 123\n"
            "        _ = _Mut\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import AnyStr\n\n"
            "def make_map(k: AnyStr) -> dict[AnyStr, int]:\n"
            "    return {k: 1}\n\n"
            "def lookup(k: AnyStr) -> int:\n"
            '    d = make_map("a")\n'
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import final\n\n"
            "@final\n"
            "class Item:\n"
            "    key: str\n\n"
            "class BadItem:\n"
            "    key: str | int\n\n"
            "def f[Item: BadItem](d: dict[str, int], obj: Item) -> tuple[int, Item]:\n"
            "    if obj.key in d:\n"
            "        return (d[obj.key], obj)\n"
            "    return (0, obj)\n"
        ),
        (
            "class Outer:\n"
            "    class _Inner:\n"
            "        data: dict[str, int]\n"
            "        def lookup(self, k: str) -> int:\n"
            "            if k in self.data:\n"
            "                return self.data[k]\n"
            "            return 0\n"
            "    @classmethod\n"
            "    def make_evil(cls) -> _Inner:\n"
            "        base = Outer._Inner\n"
            "        class Evil(base):\n"
            "            pass\n"
            "        return Evil()\n"
        ),
        (
            "def make_map() -> dict[str, int]:\n"
            '    return {"a": 1}\n\n'
            "def f(k: str) -> int | None:\n"
            "    d = make_map()\n"
            "    def overwrite() -> None:\n"
            "        nonlocal d\n"
            '        d = {"a": None}\n'
            "    overwrite()\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "from typing import final\n\n"
            "@final\n"
            "class Box:\n"
            "    data: dict[str, int]\n"
            "    def __init__(self, data: dict[str, int]) -> None:\n"
            "        self.data = data\n\n"
            "class Other:\n"
            "    data: dict[str, int | None]\n"
            "    def __init__(self, data: dict[str, int | None]) -> None:\n"
            "        self.data = data\n\n"
            "def make_box() -> Box:\n"
            '    return Box({"a": 1})\n\n'
            "def f(k: str) -> int | None:\n"
            "    obj = make_box()\n"
            "    def overwrite() -> None:\n"
            "        nonlocal obj\n"
            '        obj = Other({"a": None})\n'
            "    overwrite()\n"
            "    if k in obj.data:\n"
            "        return obj.data[k]\n"
            "    return 0\n"
        ),
        (
            'keys = ("a", "b")\n\n'
            "def mutate() -> None:\n"
            "    global keys\n"
            "    keys = (1, 2)\n\n"
            "def f(d: dict[str, int]) -> int:\n"
            "    for k in keys:\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "def to_obj(cls: type) -> type[object]:\n"
            "    _ = cls\n"
            "    return object\n\n"
            "@to_obj\n"
            "class Fake:\n"
            "    pass\n\n"
            "def f(d: dict[str, Fake], k: str) -> Fake | str:\n"
            "    if k in d:\n"
            "        return d[k]\n"
            '    return "missing"\n'
        ),
        (
            "def f(d: dict[str, int], m: dict[str, int]) -> int:\n"
            "    for k, k in m.items():\n"
            "        if k in d:\n"
            "            return d[k]\n"
            "    return 0\n"
        ),
        (
            "from collections.abc import Sequence\n\n"
            "def lookup(xs: Sequence[str], d: dict[str, int]) -> int:\n"
            "    if xs[0] in d:\n"
            "        return d[xs[0]]\n"
            "    return 0\n"
        ),
        (
            "from collections.abc import Mapping\n\n"
            "def lookup(m: Mapping[str, str], d: dict[str, int], k: str) -> int:\n"
            "    if m[k] in d:\n"
            "        return d[m[k]]\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str) -> int:\n"
            "    x: object = object()\n"
            "    if k in d:\n"
            "        x = 1\n"
            "        return d[k]\n"
            "    _ = x\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str) -> int:\n"
            "    x: object = object()\n"
            "    if k in d:\n"
            "        match 1:\n"
            "            case x:\n"
            "                return d[k]\n"
            "    _ = x\n"
            "    return 0\n"
        ),
        (
            "def f(d: dict[str, int], k: str) -> dict[int, int]:\n"
            "    if k in d: return {d[k]:\n"
            "        1}\n"
            "    return {}\n"
        ),
        ("def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return(d)[k]\n    return 0\n"),
        ("def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return 1 if(d)[k] else 0\n    return 0\n"),
        (
            "type StrOrNone = str | None\n"
            'D: dict[str, int] = {"a": 1}\n\n'
            "def f[str: StrOrNone](k: str) -> tuple[int, str]:\n"
            "    if k in D:\n"
            "        return (D[k], k)\n"
            "    return (0, k)\n"
        ),
        (
            "type StrOrNone = str | None\n\n"
            "def get_key[str: StrOrNone](k: str) -> str:\n"
            "    return k\n\n"
            "def f(d: dict[str, int], raw: StrOrNone) -> int:\n"
            "    k = get_key(raw)\n"
            "    if k in d:\n"
            "        return d[k]\n"
            "    return 0\n"
        ),
        (
            "type BoolOrStr = bool | str\n\n"
            "def flip() -> None:\n"
            "    pass\n\n"
            "def f[bool: BoolOrStr](k: bool) -> tuple[int, bool]:\n"
            "    d = {True: 1}\n"
            "    if k in d:\n"
            "        flip()\n"
            "        return (d[k], k)\n"
            "    return (0, k)\n"
        ),
        (
            "from collections.abc import Mapping\n"
            "from typing import Annotated\n\n"
            "def f(d: Mapping[str, int], k: str) -> int:\n"
            "    if k in d:\n"
            "        x: Annotated[int, d[k]] = 1\n"
            "        return x\n"
            "    return 0\n"
        ),
    ],
    ids=[
        "class-body-nonlocal-invalidates-narrowing",
        "class-body-nonlocal-widens-for-target",
        "imported-anystr-typevar-from-callee",
        "shadowed-pep695-typevar-attr-key",
        "nested-private-class-attribute-alias-load",
        "nested-nonlocal-rebinds-call-map",
        "nested-nonlocal-rebinds-local-class-obj",
        "global-rebinds-module-constant-iterable",
        "custom-decorator-replaces-module-class",
        "duplicate-for-items-target-binds-second-slot",
        "sequence-subscript-key-collapses-getitem",
        "mapping-subscript-key-collapses-getitem",
        "prior-assign-rebind-may-trigger-del",
        "prior-match-capture-may-trigger-del",
        "single-line-suite-open-dict-colon",
        "leading-adjacent-keyword-before-paren-subscript",
        "leading-adjacent-if-before-paren-subscript",
        "pep695-type-param-shadows-builtin-str",
        "pep695-callee-type-param-shadows-builtin-str",
        "pep695-type-param-shadows-builtin-bool-immutable",
        "unevaluated-local-annassign-annotation-subscript",
    ],
)
def test_refuses_round9_soundness_and_type_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/r9_case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("source", "disallowed_walrus"),
    [
        (
            (
                "from collections.abc import Callable\n\n"
                "def f(d: dict[str, Callable[[], int]], k: str) -> int:\n"
                "    def x() -> int:\n"
                "        return 1\n"
                "    if k in d:\n"
                "        x = d[k]\n"
                "        return x()\n"
                "    return 0\n"
            ),
            "x :=",
        ),
        (
            (
                "from collections.abc import Callable\n\n"
                "def f(d: dict[str, Callable[[], int]], k: str) -> int:\n"
                "    if k in d:\n"
                "        x = d[k]\n"
                "        res = x()\n"
                "        def x() -> int:\n"
                "            return 1\n"
                "        return res\n"
                "    return 0\n"
            ),
            "x :=",
        ),
        (
            (
                "class Base:\n"
                "    pass\n\n"
                "def f(d: dict[str, type[Base]], k: str) -> type[Base]:\n"
                "    class item(Base):\n"
                "        pass\n"
                "    if k in d:\n"
                "        item = d[k]\n"
                "        return item\n"
                "    return Base\n"
            ),
            "item :=",
        ),
    ],
    ids=[
        "nested-def-before-if-not-reused-as-walrus",
        "nested-def-inside-if-body-not-reused-as-walrus",
        "nested-class-before-if-not-reused-as-walrus",
    ],
)
def test_leading_assign_does_not_reuse_declared_def_or_class_name(
    tmp_path: Path, source: str, disallowed_walrus: str
) -> None:
    path = tmp_path / "app/r11_declared_target.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert disallowed_walrus not in fixed
