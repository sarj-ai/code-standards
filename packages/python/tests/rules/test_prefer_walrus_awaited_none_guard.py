from pathlib import Path
import textwrap

import pytest

from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rule_base import RuleExample, Severity
from sarj_python_lint.rules.prefer_walrus_awaited_none_guard import PreferWalrusAwaitedNoneGuard


def _check(source: str):
    return PreferWalrusAwaitedNoneGuard().check(Path("service.py"), textwrap.dedent(source))


@pytest.mark.parametrize(
    "example",
    tuple(PreferWalrusAwaitedNoneGuard.public_examples().values()),
    ids=tuple(PreferWalrusAwaitedNoneGuard.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(PreferWalrusAwaitedNoneGuard().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


def test_flags_compact_awaited_none_guard() -> None:
    diagnostics = _check(
        """
        async def load(store, call_id):
            call_detail = await store.get_detail(call_id)
            if call_detail is None:
                return
            consume(call_detail)
        """
    )

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ432"
    assert diagnostics[0].severity is Severity.ERROR
    assert "`if (call_detail := await store.get_detail(call_id)) is None:`" in diagnostics[0].message


def test_flags_awaited_none_guard_that_raises() -> None:
    diagnostics = _check(
        """
        async def load(store, call_id):
            call_detail = await store.get_detail(call_id)
            if call_detail is None:
                raise LookupError(call_id)
            consume(call_detail)
        """
    )

    assert len(diagnostics) == 1
    assert "`if (call_detail := await store.get_detail(call_id)) is None:`" in diagnostics[0].message


def test_flags_awaited_none_guard_with_message_assignment_before_raise() -> None:
    diagnostics = _check(
        """
        async def attach(cursor, call_id):
            stored = await cursor.fetchone()
            if stored is None:
                msg = f"Call {call_id} already has a different no-op execution plan"
                raise ConflictError(msg)
            return stored
        """
    )

    assert len(diagnostics) == 1
    assert "`if (stored := await cursor.fetchone()) is None:`" in diagnostics[0].message


@pytest.mark.parametrize(
    "terminal",
    ["return failure", "return render(failure)", "raise failure", "raise VerificationError(failure)"],
)
def test_flags_awaited_not_none_terminal_guard(terminal: str) -> None:
    diagnostics = _check(
        f"""
        async def verify(service):
            failure = await service.verify()
            if failure is not None:
                {terminal}
            return None
        """
    )

    assert len(diagnostics) == 1
    assert "is not None:" in diagnostics[0].message


@pytest.mark.parametrize(
    "source",
    [
        "async def f(store):\n    value = await store.get()\n    if value is not None:\n        use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        if should_log:\n            log()\n        raise Error\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        message = render(value)\n        raise Error(message)\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        value = fallback\n        raise Error(value)\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    else:\n        use(value)\n",
        "async def f(store):\n    value = await store.get()  # preserve lookup boundary\n    if value is None:\n        return\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    # absence is expected\n    if value is None:\n        return\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n\n    if value is None:\n        return\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    value = fallback\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    value = transform(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n",
        "async def f(store):\n    value = await store.get(\n        'a very long value'\n    )\n    if value is None:\n        return\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if (\n        value is None  # keep guard rationale\n    ):\n        return\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    def value(): ...\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    import module as value\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    from module import thing as value\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    class value: ...\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    async def value(): ...\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    try:\n        run()\n    except Error as value:\n        use(value)\n",
        "async def f(store, item):\n    value = await store.get()\n    if value is None:\n        return\n    match item:\n        case {'value': value}:\n            use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return value\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is not None:\n        return fallback\n",
        "async def f(store):\n    value = await store.get()\n    if value is not None:\n        return lambda: value\n",
        "async def f(store):\n    value = await store.get()\n    if value is not None:\n        return (value for _ in items)\n",
        "async def f(store):\n    value = await store.get()\n    if value is not None:\n        return value\n    use(value)\n",
        "async def f(store):\n    value = await store.get()\n    if value is None:\n        return\n    return\n    use(value)\n",
        "def f(store):\n    value = store.get()\n    if value is not None:\n        return value\n",
        "def f(store):\n    value = store.get()\n    if not value:\n        return\n    use(value)\n",
        "def f(pattern, text):\n    match = pattern.search(text)\n    if match is None:\n        return\n    use(match)\n",
        "def f(store):\n    value = store.get(key(item))\n    if value is None:\n        return\n    use(value)\n",
        "async def f(store):\n    value = await store.get(await key())\n    if value is None:\n        return\n    use(value)\n",
        "def f(store):\n    value = store.items[0]\n    if value is None:\n        return\n    use(value)\n",
    ],
)
def test_preserves_broader_or_comment_bearing_patterns(source: str) -> None:
    assert _check(source) == []


def test_skips_a_combined_condition_over_100_columns() -> None:
    assert (
        _check(
            """
            async def load(store):
                value = await store.get_detail_with_a_deliberately_long_method_name("a deliberately long identifier that pushes the condition over the policy limit")
                if value is None:
                    return
                consume(value)
            """
        )
        == []
    )


def test_skips_an_inline_not_none_guard_over_100_columns() -> None:
    source = (
        "async def verify(store):\n"
        "    failure = await store.get()\n"
        f"    if failure is not None: return consume(failure, {'x' * 100!r})\n"
    )

    assert _check(source) == []


@pytest.mark.parametrize(("length", "expected"), [(100, 1), (101, 0)])
def test_applies_the_combined_line_limit_exactly(length: int, expected: int) -> None:
    prefix = '    if (value := await store.get("'
    suffix = '")) is None:'
    argument = "x" * (length - len(prefix) - len(suffix))
    source = (
        "async def load(store):\n"
        f'    value = await store.get("{argument}")\n'
        "    if value is None:\n"
        "        return\n"
        "    consume(value)\n"
    )

    assert len(_check(source)) == expected


def test_expands_tabs_when_applying_the_line_limit() -> None:
    prefix = '        if (value := await store.get("'
    suffix = '")) is None:'
    argument = "x" * (100 - len(prefix) - len(suffix))
    source = (
        "async def load(store):\n"
        f'\tvalue = await store.get("{argument}")\n'
        "\tif value is None:\n"
        "\t\treturn\n"
        "\tconsume(value)\n"
    )

    diagnostics = PreferWalrusAwaitedNoneGuard().check(Path("service.py"), source)
    assert len(diagnostics) == 1


def test_hash_inside_string_is_not_a_comment() -> None:
    assert (
        len(
            _check(
                """
            async def load(store):
                value = await store.get("#fragment")
                if value is None:
                    return
                consume(value)
            """
            )
        )
        == 1
    )


def test_honors_suppression_on_assignment() -> None:
    assert (
        _check(
            """
            async def load(store):
                value = await store.get()  # sarj-noqa: SARJ432 -- two-step trace boundary
                if value is None:
                    return
                consume(value)
            """
        )
        == []
    )


def test_walrus_review_keeps_the_lookup_inside_its_cursor_scope() -> None:
    source = (
        "async def load(connection):\n"
        "    async with connection.cursor() as cursor:\n"
        "        await cursor.execute('SELECT id FROM item')\n"
        "        existing = await cursor.fetchone()\n"
        "    if existing is not None:\n"
        "        return existing.id\n"
        "    return None\n"
    )
    [finding] = PreferWalrusAwaitedNoneGuard().check(Path("app/store.py"), source)
    assert finding.code == "SARJ432"
    assert finding.severity is Severity.WARNING
    assert "context" in finding.message
    assert fix_source(Path("app/store.py"), source, rule_ids=["prefer-walrus-awaited-none-guard"]) == source


@pytest.mark.parametrize(
    ("source", "fixed"),
    [
        pytest.param(
            "def default_words(language):\n"
            "    lists = _DEFAULTS_BY_LANGUAGE.get(language)\n"
            "    if lists is None:\n"
            "        return Defaults()\n"
            "    return Defaults(lists.filler)\n",
            "def default_words(language):\n"
            "    if (lists := _DEFAULTS_BY_LANGUAGE.get(language)) is None:\n"
            "        return Defaults()\n"
            "    return Defaults(lists.filler)\n",
            id="sync-dict-lookup",
        ),
        pytest.param(
            "def plan(sink, detail, connection):\n"
            "    inputs = _INPUTS_FOR[connection](sink, detail)\n"
            "    if inputs is None:\n"
            "        return []\n"
            "    return [Message(inputs)]\n",
            "def plan(sink, detail, connection):\n"
            "    if (inputs := _INPUTS_FOR[connection](sink, detail)) is None:\n"
            "        return []\n"
            "    return [Message(inputs)]\n",
            id="sync-dispatch-table-call",
        ),
        pytest.param(
            "async def f(store):\n"
            "    value = await store.get()\n"
            "    if value is not None:\n"
            "        # the caller renders the value\n"
            "        return value\n",
            "async def f(store):\n"
            "    if (value := await store.get()) is not None:\n"
            "        # the caller renders the value\n"
            "        return value\n",
            id="comment-inside-guard-body",
        ),
        pytest.param(
            "async def f(store):\n"
            "    value = await store.get()\n"
            "    if value is None:\n"
            "        logger.info('missing')\n"
            "        return None\n"
            "    return value.name\n",
            "async def f(store):\n"
            "    if (value := await store.get()) is None:\n"
            "        logger.info('missing')\n"
            "        return None\n"
            "    return value.name\n",
            id="log-call-before-terminal",
        ),
    ],
)
def test_fixes_lookup_none_guards_and_keeps_guard_comments(source: str, fixed: str) -> None:
    path = Path("app/service.py")
    [finding] = PreferWalrusAwaitedNoneGuard().check(path, source)
    assert finding.severity is Severity.ERROR
    assert fix_source(path, source, rule_ids=["prefer-walrus-awaited-none-guard"]) == fixed
    assert PreferWalrusAwaitedNoneGuard().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=["prefer-walrus-awaited-none-guard"]) == fixed


@pytest.mark.parametrize(
    ("comment", "name"),
    [
        ("# pragma: no cover", "row"),
        ("# An empty cursor is handled here", "row"),
        ("# An empty cursor is handled here", "résumé"),
    ],
)
def test_keeps_lookup_separate_from_commented_guard(comment: str, name: str) -> None:
    source = (
        "async def load(cursor):\n"
        f"    {name} = await cursor.fetchone()\n"
        f"    if {name} is None:  {comment}\n"
        "        return None\n"
        f"    return {name}\n"
    )
    path = Path("app/service.py")
    [finding] = PreferWalrusAwaitedNoneGuard().check(path, source)
    assert (finding.line, finding.severity) == (2, Severity.ERROR)
    assert fix_source(path, source, rule_ids=["prefer-walrus-awaited-none-guard"]) == source


def test_skips_comment_inside_parenthesized_guard() -> None:
    diagnostics = _check(
        """
        async def load(cursor):
            row = await cursor.fetchone()
            if (row is None  # Missing row: return early
            ):
                return None
            return row
        """
    )
    assert diagnostics == []


def test_preserves_assignment_with_coverage_pragma() -> None:
    source = (
        "async def load(cursor):\n"
        "    row = await cursor.fetchone()  # pragma: no cover\n"
        "    if row is None:\n"
        "        return None\n"
        "    return row\n"
    )
    path = Path("app/service.py")
    assert PreferWalrusAwaitedNoneGuard().check(path, source) == []
    assert fix_source(path, source, rule_ids=["prefer-walrus-awaited-none-guard"]) == source


def test_keeps_lookup_when_outer_if_would_have_only_a_nested_if() -> None:
    source = (
        "async def load(cursor, enabled):\n"
        "    if enabled:\n"
        "        row = await cursor.fetchone()\n"
        "        if row is not None:\n"
        "            return row\n"
        "    return None\n"
    )
    path = Path("app/service.py")
    [finding] = PreferWalrusAwaitedNoneGuard().check(path, source)
    assert finding.line == 3
    assert fix_source(path, source, rule_ids=["prefer-walrus-awaited-none-guard"]) == source


def test_counts_a_trailing_guard_comment_toward_the_line_limit() -> None:
    source = (
        "def load(store):\n"
        "    value = store.get()\n"
        f"    if value is None:  # {'x' * 100}\n"
        "        return\n"
        "    consume(value)\n"
    )

    assert _check(source) == []


def test_detects_and_fixes_reversed_none_identity_guards() -> None:
    awaited_missing = (
        "async def load(store, item_id):\n"
        "    item = await store.get(item_id)\n"
        "    if None is item:\n"
        "        return None\n"
        "    return item.name\n"
    )
    awaited_present = (
        "async def load(store, item_id):\n"
        "    item = await store.get(item_id)\n"
        "    if None is not item:\n"
        "        return item.name\n"
        "    return None\n"
    )
    path = Path("app/service.py")
    assert [d.line for d in PreferWalrusAwaitedNoneGuard().check(path, awaited_missing)] == [2]
    assert [d.line for d in PreferWalrusAwaitedNoneGuard().check(path, awaited_present)] == [2]
    fixed_missing = fix_source(path, awaited_missing, rule_ids=["prefer-walrus-awaited-none-guard"])
    fixed_present = fix_source(path, awaited_present, rule_ids=["prefer-walrus-awaited-none-guard"])
    assert "if None is (item := await store.get(item_id)):" in fixed_missing
    assert "if None is not (item := await store.get(item_id)):" in fixed_present
    assert PreferWalrusAwaitedNoneGuard().check(path, fixed_missing) == []
    assert PreferWalrusAwaitedNoneGuard().check(path, fixed_present) == []
