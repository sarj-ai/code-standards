from pathlib import Path
import textwrap

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.inline_single_use_local import InlineSingleUseLocal


def _check(source: str, path: str = "service.py"):
    return InlineSingleUseLocal().check(Path(path), textwrap.dedent(source))


def test_flags_single_use_call_argument() -> None:
    [diagnostic] = _check(
        """
        async def store(objects, path, audio):
            payload = encode(audio)
            await objects.upload(path=path, data=payload)
        """
    )

    assert diagnostic.code == "SARJ592"
    assert diagnostic.severity is Severity.ERROR
    assert diagnostic.line == 3
    assert "inline `encode(audio)`" in diagnostic.message
    assert diagnostic.fixes[0].safety is AutofixPolicy.SUGGESTION


def test_suggests_walrus_for_pr_constructor_identifier() -> None:
    diagnostics = _check(
        """
        async def prepare(request, audio):
            file_id = FileId(str(uuid7()))
            file = CreateFile(
                id=file_id,
                storage_path=f"tts-cache/{request.id}/{file_id}.wav",
                content_type="audio/wav",
                byte_size=len(audio),
            )
            uploads.append(file)
            return file
        """
    )

    assert len(diagnostics) == 1
    assert "`(file_id := FileId(str(uuid7())))`" in diagnostics[0].message


def test_reused_audio_value_is_not_reported() -> None:
    assert not _check(
        """
        async def prepare(synthesizer, objects, request):
            audio = await synthesizer.synthesize(request.utterance)
            file = CreateFile(byte_size=len(audio))
            await objects.upload(data=audio)
            return file
        """
    )


@pytest.mark.parametrize(
    "consumer",
    [
        "if is_ready(state):\n        start()",
        "for item in state:\n        handle(item)",
        "with state:\n        handle()",
        "match state:\n        case _:\n            handle()",
        "result = transform(state)\n    log(result)\n    publish(result)",
        "yield state",
    ],
)
def test_flags_supported_headers(consumer: str) -> None:
    source = f"def run(source):\n    state = load(source)\n    {consumer}\n"
    assert len(InlineSingleUseLocal().check(Path("service.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        # Annotated, augmented and unpacking assignments are excluded.
        "def run(source):\n    state: int = load(source)\n    publish(state)\n",
        "def run(source):\n    state, other = load(source)\n    publish(state)\n",
        # Module scope is not a function local.
        "state = load()\npublish(state)\n",
        # Literal constants and aliases keep their names.
        "def run():\n    timeout = 30\n    wait(timeout)\n",
        "def run():\n    timeout = -1\n    wait(timeout)\n",
        "def run(source):\n    state = source\n    publish(state)\n",
        # Multi-line values are not inlined.
        "def run(source):\n    state = load(\n        source,\n    )\n    publish(state)\n",
        # Ruff RET504 owns direct returns.
        "def run(source):\n    state = load(source)\n    return state\n",
        # Assertions disappear under -O.
        "def run(source):\n    state = load(source)\n    assert check(state)\n",
        # Ruff EM101/EM102 require the message variable.
        "def run(source):\n    message = f'bad {source}'\n    raise ValueError(message)\n",
        # Reads after the next statement.
        "def run(source):\n    state = load(source)\n    publish(state)\n    log(state)\n",
        # Reads in compound-statement bodies.
        "def run(source, flag):\n    state = load(source)\n    if flag:\n        publish(state)\n",
        # While tests are re-evaluated.
        "def run(source):\n    state = load(source)\n    while poll(state):\n        pass\n",
        # Lambdas, comprehensions and nested functions change evaluation.
        "def run(source):\n    state = load(source)\n    register(lambda: state)\n",
        "def run(source, items):\n    state = load(source)\n    publish([state for _ in items])\n",
        "def run(source):\n    state = load(source)\n    def inner():\n        return state\n    publish(inner)\n",
        # Conditional operands.
        "def run(source, flag):\n    state = load(source)\n    publish(flag and state)\n",
        "def run(source, flag):\n    state = load(source)\n    publish(state if flag else None)\n",
        # Side effects before the read would be reordered.
        "def run(source):\n    state = load(source)\n    publish(prepare(), state)\n",
        "async def run(source):\n    state = load(source)\n    publish(await prepare(), state)\n",
        "def run(source, counter):\n    state = counter.increment()\n    publish(counter.value, state)\n",
        "def run(source, items):\n    state = items.pop()\n    publish(items[0], state)\n",
        # Name bound more than once or declared global/nonlocal.
        "def run(source):\n    state = load(source)\n    publish(state)\n    state = load(source)\n",
        "def run(source):\n    global state\n    state = load(source)\n    publish(state)\n",
        # Parameters are not new locals.
        "def run(state):\n    state = load(state)\n    publish(state)\n",
        # Comments between statements document the name.
        "def run(source):\n    state = load(source)  # snapshot before publish\n    publish(state)\n",
        "def run(source):\n    state = load(source)\n    # snapshot before publish\n    publish(state)\n",
        # Suppressions are respected.
        "def run(source):\n    state = load(source)  # sarj-noqa: SARJ592 -- tracing boundary for debugging\n    publish(state)\n",
        # Explanatory variables keep their names.
        "def run(count):\n    last = count - 1\n    scroll(last)\n",
        "def run(item):\n    shown = item.source is not None\n    publish(shown)\n",
        "def run(item, flag):\n    label = item.name if flag else ''\n    publish(label)\n",
        "def run(items):\n    names = [item.name for item in items]\n    publish(names)\n",
        "def run(items):\n    first = next((item for item in items if item.ok), None)\n    publish(first)\n",
        "def run(metrics):\n    meta = as_object(metrics.get('m'))\n    if isinstance(name := meta.get('name'), str):\n        publish(name)\n",
        # A blank line is an intentional paragraph boundary.
        "def run(source):\n    state = load(source)\n\n    publish(state)\n",
        # Awaited values used as attribute targets would need parentheses.
        "async def run(source):\n    state = await load(source)\n    publish(state.value)\n",
        # Calls with arguments are not nested into f-strings.
        "def run(source):\n    state = load(source)\n    publish(f'state={state}')\n",
        # The inlined line must fit 120 columns.
        "def run(source):\n    state = load_the_complete_state_snapshot(source, include_history=True, include_metadata=True)\n    publish_everything_now(destination='primary', state=state)\n",
        # Long values and augmented accumulation keep their names.
        "def run(source):\n    state = load(source, alpha=True, beta=True, gamma=True, delta=True, epsilon=True, zeta=True)\n    publish(state)\n",
        "async def run(store, tasks, total):\n    created = await store.create_many(tasks)\n    total += len(created)\n",
        # Delete consumers.
        "def run(source, mapping):\n    key = load(source)\n    del mapping[key]\n",
    ],
)
def test_excluded_shapes(source: str) -> None:
    assert not InlineSingleUseLocal().check(Path("service.py"), source)


def test_raise_of_built_exception_is_reported() -> None:
    assert len(_check("def run(source):\n    error = build_error(source)\n    raise error\n")) == 1


def test_callee_attributes_before_read_are_safe() -> None:
    assert (
        len(_check("async def run(self, source):\n    state = load(source)\n    await self._files.upsert(state)\n"))
        == 1
    )


def test_walrus_requires_direct_argument_of_top_call() -> None:
    assert not _check(
        """
        def run(source):
            state = load(source)
            publish(wrap(state), state)
        """
    )


def test_walrus_limits_read_count() -> None:
    assert not _check(
        """
        def run(source):
            state = load(source)
            publish(state, state, state, state)
        """
    )


def test_walrus_rejects_reads_outside_top_call() -> None:
    assert not _check(
        """
        def run(source):
            state = load(source)
            items[state] = publish(state, state)
        """
    )


def test_skips_stub_and_generated_files() -> None:
    source = "def run(source):\n    state = load(source)\n    publish(state)\n"
    assert not InlineSingleUseLocal().check(Path("service.pyi"), source)
    assert not InlineSingleUseLocal().check(Path("service.py"), "# @generated\n" + source)


def test_test_modules_keep_arrange_and_act_steps() -> None:
    source = "def test_run(source):\n    state = load(source)\n    publish(state)\n"
    assert not InlineSingleUseLocal().check(Path("tests/test_service.py"), source)


def test_attribute_values_may_enter_f_strings() -> None:
    assert len(_check("def run(item):\n    name = item.name\n    publish(f'name={name}')\n")) == 1


def test_fixes_single_reads_and_converges() -> None:
    path = Path("service.py")
    source = (
        "import json\n\ndef send(publish, text):\n    data = json.loads(text)\n"
        "    items = (data, 'right')\n    publish(items)\n"
    )

    fixed = fix_source(path, source, rule_ids=["inline-single-use-local"])

    assert fixed == "import json\n\ndef send(publish, text):\n    publish((json.loads(text), 'right'))\n"
    assert fix_source(path, fixed, rule_ids=["inline-single-use-local"]) == fixed


def test_keeps_assignment_when_outer_if_would_have_only_a_nested_if() -> None:
    source = (
        "def load(active, parse, record):\n"
        "    if active:\n"
        "        result = parse()\n"
        "        if result is None:\n"
        "            record()\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.fixes) == (3, ())
    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


@pytest.mark.parametrize("argument", ['"missing"', 'f"missing {name}"', 'reason="missing"'])
def test_keeps_exception_factory_with_string_argument(argument: str) -> None:
    source = f"def fail(make_error, name):\n    error = make_error({argument})\n    raise error\n"
    [finding] = _check(source)
    assert (finding.line, finding.fixes) == (2, ())
    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


def test_keeps_directive_on_raise_line() -> None:
    source = "def fail(make_error):\n    error = make_error()\n    raise error  # pragma: no cover\n"
    [finding] = _check(source)
    assert (finding.line, finding.fixes) == (2, ())
    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


@pytest.mark.parametrize(
    "consumer",
    [
        "publish(items)  # retain the call annotation",
        "receiver.publish(items)  # retain the call annotation",
        "publish(load(), items)",
        "publish(enabled and items)",
        "publish(lambda: items)",
        "publish(items, items)",
    ],
)
def test_skips_fix_when_direct_inlining_is_not_safe(consumer: str) -> None:
    source = f"def send(publish):\n    items = ['left', 'right']\n    {consumer}\n"

    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


def test_keeps_named_numeric_limit() -> None:
    assert not _check(
        """
        def tail(audio, settings):
            max_samples = int(4.5 * settings.sample_rate)
            return audio[-max_samples:]
        """
    )


def test_shadowed_numeric_conversion_keeps_diagnostic() -> None:
    diagnostics = _check(
        """
        def tail(audio, settings, int):
            max_samples = int(4.5 * settings.sample_rate)
            return audio[-max_samples:]
        """
    )

    assert len(diagnostics) == 1
    assert diagnostics[0].fixes[0].safety is AutofixPolicy.SUGGESTION


def test_inline_preserves_tuple_argument() -> None:
    source = "def send(publish, left, right):\n    items = left, right\n    publish(items)\n"

    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == (
        "def send(publish, left, right):\n    publish((left, right))\n"
    )


@pytest.mark.parametrize(
    "consumer",
    ["return left < middle < limit", "publish(**options, value=limit)"],
)
def test_earlier_implicit_calls_require_review(consumer: str) -> None:
    source = f"def run(left, middle, load, publish, options):\n    limit = load()\n    {consumer}\n"

    assert _check(source)[0].fixes[0].safety is AutofixPolicy.SUGGESTION
    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


def test_rebound_callable_requires_review() -> None:
    source = """
        def emit(publish, replacement):
            def change_target():
                nonlocal publish
                publish = replacement

            data = change_target()
            publish(data)
        """

    assert _check(source)[0].fixes[0].safety is AutofixPolicy.SUGGESTION


_SAFE_PREFIX = """import json
import client
from models import Reply, settings

class Local:
    pass

def publish(*values):
    pass

def run(source):
    kept = load()
    data = source.read_text()
    return {consumer}, kept, kept
"""


@pytest.mark.parametrize(
    "consumer",
    ["publish(kept, data)", "print(data)", "json.dumps(data)", "Reply.parse(data)", "Local.parse(data)"],
)
def test_fixes_after_names_the_value_cannot_rebind(consumer: str) -> None:
    source = _SAFE_PREFIX.format(consumer=consumer)
    fixed = source.replace("    data = source.read_text()\n", "").replace("data)", "source.read_text())")

    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == fixed


def test_keeps_values_that_may_change_the_prefix_or_die_early(subtests: pytest.Subtests) -> None:
    for before, after in [
        ("{consumer}", "settings.save(data)"),
        ("{consumer}", "source.save(data)"),
        ("{consumer}", "client.session.save(data)"),
        ("{consumer}", "unknown(data)"),
        (
            "data = source.read_text()\n    return {consumer}",
            "data = (kept := source.read_text())\n    return publish(kept, data)",
        ),
        ("def run(source):", "def swap():\n    global publish\n    publish = print\n\ndef run(source):"),
        (
            "data = source.read_text()\n    return {consumer}",
            "data = TemporaryDirectory()\n    return publish(data.name)",
        ),
        ("data = source.read_text()\n    return {consumer}", "data = source.open()\n    return publish(data.fileno())"),
    ]:
        source = _SAFE_PREFIX.replace(before, after).format(consumer="publish(data)")
        with subtests.test(after):
            assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


def test_keeps_short_lived_objects_and_values_ruff_would_simplify(subtests: pytest.Subtests) -> None:
    for value, consumer in [
        ("source.build()", "kept = weakref.ref(value)"),
        ("source.build().inner", "kept = weakref.ref(value)"),
        ("source.build()", "kept = weakref.WeakSet([value])"),
        ("source.build()", "return publish(value.name)"),
        ("TemporaryDirectory()", "kept = value.name"),
        ("source.open()", "kept = value.fileno()"),
        ("source.build()", "return publish(value)"),
        ("await source", "kept = publish(value)"),
        ("yield source", "kept = publish(value)"),
        ("[TemporaryDirectory()]", "kept = publish(value)"),
        ("max(source.build(), 1)", "kept = publish(value)"),
        ("(1, 2)", "return list(value)"),
        ("list(source)", "return sorted(value)"),
        ('f"{source}"', "logger.info(value)"),
        ('"{}".format(source)', "logger.info(value)"),
        ('["ls"]', "return subprocess.run(value)"),
        ("round(source)", "return int(value)"),
        ("source[::-1]", "return sorted(value)"),
        ('{"key": source}', "return publish(**value)"),
    ]:
        source = (
            "import subprocess\nfrom tempfile import TemporaryDirectory\n\n"
            f"def publish(value):\n    pass\n\nasync def run(source, logger):\n    kept = 1\n    value = {value}\n    {consumer}\n    print(kept)\n"
        )
        with subtests.test(consumer, value=value):
            assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


def test_keeps_buffers_that_ctypes_only_borrows() -> None:
    source = "import ctypes\n\ndef run(source):\n    value = source.encode()\n    return ctypes.addressof(value)\n"

    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


@pytest.mark.parametrize(
    "change",
    [
        "json.dumps = print",
        "alias.dumps = print",
        "setattr(json, 'dumps', print)",
        "patch.object(json, 'dumps', print)",
        "del json.dumps",
    ],
)
def test_keeps_values_when_the_file_replaces_the_called_attribute(change: str) -> None:
    source = _SAFE_PREFIX.format(consumer="json.dumps(data)") + f"\ndef swap():\n    {change}\n"

    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


@pytest.mark.parametrize(
    "block",
    [
        "    if source:\n        value = source.strip()\n        result = publish(value)\n    else:\n        result = None\n    return result\n",
        "    if source:\n        pass\n    else:\n        value = source.strip()\n        if publish(value):\n            return 1\n    return None\n",
        "    for item in source:\n        value = item.strip()\n        if publish(value):\n            return True\n    return False\n",
        "    with source:\n        value = source.strip()\n        with publish(value):\n            return 1\n",
        "    try:\n        value = source.strip()\n        publish(value)\n    except ValueError:\n        pass\n",
    ],
    ids=["sim108", "plr5501", "sim110", "sim117", "sim105"],
)
def test_keeps_blocks_ruff_would_fold(block: str) -> None:
    source = f"def publish(value):\n    pass\n\ndef run(source):\n{block}"

    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


@pytest.mark.parametrize(
    ("value", "consumer"),
    [
        ("create_server(address)", "port: int = value.getsockname()[1]"),
        ("make_scratch()", "path = value.name"),
        ("make_scratch()", "return publish(value.name)"),
        ("socketpair()[0]", "fd = value.fileno()"),
        ("session()", "for item in value.items():\n        publish(item)"),
    ],
)
def test_keeps_an_object_that_would_be_freed_before_its_last_use(value: str, consumer: str) -> None:
    source = f"def run(publish, address):\n    value = {value}\n    {consumer}\n"

    assert _check(source)[0].fixes[0].safety is AutofixPolicy.SUGGESTION
    assert fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) == source


@pytest.mark.parametrize(("minimum", "fixed"), [("3.11", False), ("3.12", True)])
def test_moves_quotes_into_an_f_string_only_where_python_reads_them(
    tmp_path: Path, minimum: str, *, fixed: bool
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "app"\nversion = "1"\nrequires-python = ">={minimum}"\n'
    )
    source = 'def greet(row):\n    name = row["name"]\n    return f"hello {name}"\n'
    expected = 'def greet(row):\n    return f"hello {row["name"]}"\n' if fixed else source

    assert fix_source(tmp_path / "service.py", source, rule_ids=["inline-single-use-local"]) == expected


@pytest.mark.parametrize(
    ("returns", "fixed"), [(" -> File", False), (" -> 'File'", False), ("", False), (" -> dict[str, str]", True)]
)
def test_keeps_a_property_result_that_may_be_freed_early(returns: str, *, fixed: bool) -> None:
    source = (
        f"class Box:\n    @property\n    def scratch(self){returns}:\n        return make()\n\n"
        "def run(publish, box: Box):\n    value = box.scratch\n    return publish(value)\n"
    )

    assert (fix_source(Path("service.py"), source, rule_ids=["inline-single-use-local"]) != source) is fixed
