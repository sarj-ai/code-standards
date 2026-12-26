from pathlib import Path
import textwrap

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.no_raw_source_text_test_oracle import NoRawSourceTextTestOracle


def check(source: str, path: str = "tests/test_policy.py"):
    imports = "from pathlib import Path\nfrom pytest import mark\nimport inspect\nimport io\nimport pytest\nimport unittest\n\n"
    return NoRawSourceTextTestOracle().check(Path(path), imports + textwrap.dedent(source))


def test_flags_raw_workflow_membership():
    [diagnostic] = check("""
        def test_policy():
            source = (ROOT / "workflow.yml").read_text()
            assert "permissions:" in source
    """)
    assert diagnostic.severity is Severity.WARNING


def test_flags_alias_and_normalization():
    assert (
        len(
            check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            normalized = source.lower().strip()
            assert normalized.startswith("name:")
    """)
        )
        == 1
    )


def test_flags_regex_over_raw_python_source():
    assert (
        len(
            check("""
        def test_removed_route():
            source = open("app/router.py").read()
            assert re.search(r"ProxyRouter", source) is None
    """)
        )
        == 1
    )


@pytest.mark.parametrize("suffix", ["tsx", "jsx"])
def test_flags_raw_component_source(suffix: str):
    diagnostics = check(f"""
        def test_component_contract():
            source = Path("component.{suffix}").read_text()
            assert re.search(r"MAX_DURATION", source)
    """)
    assert len(diagnostics) == 1


def test_flags_open_of_module_file_source():
    diagnostics = check("""
        def test_removed_proxy():
            source = open(proxy_router.__file__).read()
            assert "ProxyRouter" not in source
    """)
    assert len(diagnostics) == 1


def test_flags_inspect_getfile_source_read():
    diagnostics = check("""
        def test_strategy_source():
            source = Path(inspect.getfile(TransferStrategy)).read_text()
            assert "legacy_transfer" not in source
    """)
    assert len(diagnostics) == 1


def test_allows_module_file_path_without_raw_content_assertion():
    assert (
        check("""
        def test_module_location():
            assert Path(proxy_router.__file__).exists()
    """)
        == []
    )


def test_allows_inspect_getfile_without_source_read():
    assert (
        check("""
        def test_module_location():
            assert Path(inspect.getfile(TransferStrategy)).exists()
    """)
        == []
    )


def test_reports_once_for_multiple_assertions_on_one_source():
    assert (
        len(
            check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            assert "resource" in source
            assert "prevent_destroy" in source
    """)
        )
        == 1
    )


def test_reports_each_independent_source_in_one_test():
    diagnostics = check("""
        def test_policy():
            workflow = Path("workflow.yml").read_text()
            assert "permissions" in workflow
            workflow = Path("workflow.yml").read_text()
            assert "permissions:" in workflow
    """)
    assert len(diagnostics) == 2


@pytest.mark.parametrize("parser", ["json.loads", "ast.parse", "yaml.safe_load"])
def test_allows_structured_parsing(parser: str):
    assert (
        check(f"""
        def test_policy():
            raw = Path("workflow.yml").read_text()
            parsed = {parser}(raw)
            assert validate(parsed) == []
    """)
        == []
    )


def test_allows_runtime_text_and_fixtures():
    assert (
        check("""
        def test_rendering():
            rendered = render_template()
            assert "hello" in rendered
    """)
        == []
    )


def test_allows_generated_output_under_tmp_path():
    assert (
        check("""
        def test_generator(tmp_path):
            generated = (tmp_path / ".github/workflows/check.yml").read_text()
            assert "permissions:" in generated
    """)
        == []
    )


def test_allows_generated_output_through_tmp_path_aliases():
    assert (
        check("""
        def test_generator(tmp_path):
            repo = tmp_path / "repo"
            workflow = repo / ".github/workflows/check.yml"
            generated = workflow.read_text()
            assert "permissions:" in generated
    """)
        == []
    )


def test_flags_inline_read_and_chained_transform():
    diagnostics = check("""
        def test_policy():
            assert "permissions:" in Path("workflow.yml").read_text().lower().strip()
    """)
    assert len(diagnostics) == 1


def test_flags_path_alias():
    diagnostics = check("""
        def test_policy():
            policy = Path("workflow.yml")
            source = policy.read_text()
            assert source.find("resource") >= 0
    """)
    assert len(diagnostics) == 1


def test_flags_source_path_collection_loop():
    diagnostics = check("""
        def test_policy():
            paths = ("deploy.sh", "workflow.yml")
            for path in paths:
                source = (ROOT / path).read_text()
                assert "resource" in source
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "body",
    [
        "for path in (Path(__file__).parent / 'recipes').glob('*.toml'):",
        "for path in ROOT.glob('config.json'):",
        "for path in sorted((ROOT / 'recipes').glob('build-*.toml')):",
        "recipes = sorted((ROOT / 'recipes').glob('*.toml'))\nassert recipes\nfor path in recipes:",
        (
            "recipes = sorted((ROOT / 'recipes').glob('*.toml'))\n"
            "release = [p for p in recipes if 'release' in p.read_text()]\nassert release\nfor path in release:"
        ),
        "directory = ROOT / 'recipes'\nrecipes = directory.glob('*.toml')\nfor path in recipes:",
    ],
)
def test_flags_one_raw_oracle_per_glob_read(body: str) -> None:
    source = (
        "ROOT = Path(__file__).resolve().parents[2]\n"
        f"def test_upload():\n{textwrap.indent(body, '    ')}\n"
        "        text = path.read_text(encoding='utf-8')\n"
        "        assert text.count('upload = true') == 1\n"
        "        assert 'upload = false' not in text\n"
    )
    [finding] = check(source)
    assert finding.code == "SARJ402"
    assert check(source.replace("text = path.read_text(encoding='utf-8')", "text = render(path)")) == []


def test_skips_unproven_glob_sources(subtests: pytest.Subtests) -> None:
    for iterable in (
        "remote.glob('*.toml')",
        "remote.parent.glob('*.toml')",
        "(ROOT / '/tmp').glob('*.toml')",
        "(ROOT / '..').glob('*.toml')",
        "(ROOT + 'output').glob('*.toml')",
        "Path(__file__).joinpath('/tmp/file').parent.glob('*.toml')",
        "sorted(tmp_path.glob('*.toml'))",
        "Path(tmp_path).glob('*.toml')",
        "(ROOT / 'fixtures').glob('*.toml')",
        "ROOT.glob('goldens/*.toml')",
        "ROOT.glob('/*.toml')",
        r"ROOT.glob(r'fixtures\*.toml')",
        "Path('/tmp/downloads').glob('*.toml')",
        "Path('recipes').glob('*.toml')",
        "ROOT.glob('**/*.toml')",
        "ROOT.glob('*.txt')",
        "ROOT.glob('*.tf.json')",
        "ROOT.glob('*.json')",
        "ROOT.glob(pattern)",
    ):
        with subtests.test(iterable=iterable):
            source = (
                "ROOT = Path(__file__).parents[2]\n"
                "def test_upload(tmp_path, remote, pattern):\n"
                f"    for path in {iterable}:\n"
                "        assert 'upload' in path.read_text()\n"
            )
            assert check(source) == []


def test_skips_uncertain_glob_bindings(subtests: pytest.Subtests) -> None:
    for assignment, setup in (
        ("[tmp_path / p.name for p in paths]", "assert recipes"),
        ("[tmp_path for p in paths]", "assert recipes"),
        ("[p for p in fixtures]", "assert recipes"),
        ("[p for p in paths if False]", "assert recipes"),
        ("[p for p in paths]", "recipes = sorted(tmp_path.glob('*.yml'))"),
        ("[p for p in paths]", "recipes[:] = fixtures"),
        ("[p for p in paths]", "recipes.clear()"),
        ("[p for p in paths]", "other = recipes\nother.extend(fixtures)"),
    ):
        with subtests.test(assignment=assignment, setup=setup):
            source = (
                "ROOT = Path(__file__).parents[2]\n"
                "def test_upload(tmp_path):\n"
                "    paths = sorted((ROOT / 'recipes').glob('*.yml'))\n"
                f"    recipes = {assignment}\n"
                f"{textwrap.indent(setup, '    ')}\n"
                "    for path in recipes:\n"
                "        assert 'upload' in path.read_text()\n"
            )
            assert check(source) == []


def test_glob_requires_stable_api_and_root(subtests: pytest.Subtests) -> None:
    for prefix, parameter, root in (
        ("", "Path", "Path(__file__).parent"),
        ("", "__file__", "Path(__file__).parent"),
        ("__file__ = sample_file", "", "Path(__file__).parent"),
        ("from fixtures import *", "", "Path(__file__).parent"),
        ("ROOT = sample_dir", "", "ROOT"),
        ("", "sorted", "Path(__file__).parent"),
        ("sorted = select_fixtures", "", "Path(__file__).parent"),
        ("ROOT = Path(__file__).parent", "ROOT", "ROOT"),
        ("ROOT = Path(__file__).parent\nROOT = sample_dir", "", "ROOT"),
    ):
        with subtests.test(prefix=prefix, parameter=parameter, root=root):
            source = (
                f"{prefix}\ndef test_upload({parameter}):\n"
                f"    for path in sorted({root}.glob('*.yml')):\n"
                "        assert 'upload' in path.read_text()\n"
            )
            assert check(source) == []


@pytest.mark.parametrize(
    "body",
    [
        "paths = sorted(directory.glob('*.toml'))\npaths[:] = samples",
        "def reset():\n    nonlocal directory\n    directory = tmp_path\nreset()\npaths = directory.glob('*.toml')",
        (
            "files = sorted(directory.glob('*.toml'))\npaths = [p for p in files if enabled(p)]\n"
            "def reset():\n    nonlocal paths\n    paths = samples\nreset()"
        ),
    ],
)
def test_glob_loses_provenance_on_mutation_or_nonlocal_write(body: str) -> None:
    assert (
        check(
            "def test_export(tmp_path, samples):\n"
            "    directory = Path(__file__).parent\n"
            f"{textwrap.indent(body, '    ')}\n"
            "    for path in paths:\n"
            "        assert 'upload' in path.read_text()\n"
        )
        == []
    )


@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        ("monkeypatch.setattr(sys.modules[__name__], 'OUTPUT', tmp_path)", 0),
        ("setattr(sys.modules[__name__], 'OUTPUT', tmp_path)", 0),
        ("monkeypatch.setattr(f'{__name__}.OUTPUT', tmp_path)", 0),
        ("monkeypatch.setitem(globals(), 'OUTPUT', tmp_path)", 0),
        ("record(sys.modules[__name__], 'OUTPUT', tmp_path)", 1),
    ],
)
def test_glob_requires_an_unpatched_module_directory(setup: str, expected: int) -> None:
    findings = check(f"""
        import sys
        OUTPUT = Path(__file__).parent / "outputs"
        def test_export(tmp_path, monkeypatch):
            {setup}
            for path in sorted(OUTPUT.glob("*.toml")):
                assert "upload" in path.read_text()
    """)
    assert len(findings) == expected


@pytest.mark.parametrize(
    ("module", "setup"),
    [
        ("tests/goldens/test_export.py", ""),
        ("tests/test_export.py", "monkeypatch.setattr(sys.modules[__name__], '__file__', str(tmp_path / 'app.py'))"),
    ],
)
def test_glob_skips_a_patched_file_and_representation_siblings(module: str, setup: str) -> None:
    source = f"""
        import sys
        def test_export(tmp_path, monkeypatch):
            {setup}
            for path in Path(__file__).parent.glob("*.toml"):
                assert "upload" in path.read_text()
    """
    assert check(source, path=module) == []


def test_glob_read_leaves_structural_checks_and_post_loop_values_alone() -> None:
    assert (
        check("""
        def test_upload():
            for path in Path(__file__).parent.glob('*.toml'):
                assert tomllib.loads(path.read_text())['upload'] is True
            assert 'upload' in path.read_text()

        def test_replacement():
            for path in Path(__file__).parent.glob('*.toml'):
                from fixtures import exported as path
                assert 'upload' in path.read_text()
    """)
        == []
    )


def test_glob_ignores_generated_working_directory_and_unittest_messages() -> None:
    assert (
        check("""
        def test_export(tmp_path, monkeypatch):
            monkeypatch.chdir(tmp_path)
            Path('job.toml').write_text('upload = true')
            for path in Path('.').glob('*.toml'):
                assert path.read_text() == 'upload = true'

        class ConfigTests(unittest.TestCase):
            def test_upload(self):
                for path in Path(__file__).parent.glob('*.toml'):
                    text = path.read_text()
                    self.assertEqual(tomllib.loads(text)['upload'], True, text)
    """)
        == []
    )


def test_flags_context_managed_read():
    diagnostics = check("""
        def test_policy():
            with open("scripts/deploy.sh") as source:
                assert "deploy_service" in source.read()
    """)
    assert len(diagnostics) == 1


_SOURCE_FLOW_CASES = (
    EvaluationCase(
        case_id="dockerfile-copy-oracle",
        language=Language.PYTHON,
        expected=ExpectedOutcome.MATCH,
        source="def test_image():\n    source = Path('app/Dockerfile').read_text()\n    assert 'COPY app/' in source\n",
    ),
    EvaluationCase(
        case_id="shell-template-command-oracle",
        language=Language.PYTHON,
        expected=ExpectedOutcome.MATCH,
        source="def test_bootstrap():\n    source = Path('bootstrap.sh.tftpl').read_text()\n    assert 'install_agent' in source\n",
    ),
    EvaluationCase(
        case_id="shebang-receiver-behavior-oracle",
        language=Language.PYTHON,
        expected=ExpectedOutcome.MATCH,
        source="def test_bootstrap():\n    source = Path('bootstrap.sh.tftpl').read_text()\n    assert (source if 'install_agent' in source else '').startswith('#!/bin/sh')\n",
    ),
    EvaluationCase(
        case_id="workflow-tuple-generator-unpack",
        language=Language.PYTHON,
        expected=ExpectedOutcome.MATCH,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_promotion():\n    android, ios = (path.read_text() for path in PATHS)\n    assert android.count('promotion') == 2\n    assert ios.count('promotion') == 2\n",
    ),
    EvaluationCase(
        case_id="workflow-tuple-list-comprehension-unpack",
        language=Language.PYTHON,
        expected=ExpectedOutcome.MATCH,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_promotion():\n    android, ios = [path.read_bytes().decode() for path in PATHS]\n    assert 'promotion' in android\n    assert 'promotion' in ios\n",
    ),
    EvaluationCase(
        case_id="parsed-unpacked-workflows",
        language=Language.PYTHON,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_promotion():\n    android, ios = (yaml.safe_load(path.read_text()) for path in PATHS)\n    assert android['jobs']['build']['if'] == 'promotion'\n",
    ),
    EvaluationCase(
        case_id="mutable-module-path-list",
        language=Language.PYTHON,
        source="PATHS = [Path('android.yml'), Path('ios.yml')]\ndef test_promotion():\n    android, ios = (path.read_text() for path in PATHS)\n    assert 'promotion' in android\n",
    ),
    EvaluationCase(
        case_id="module-tuple-rebound",
        language=Language.PYTHON,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\nPATHS = runtime_paths()\ndef test_promotion():\n    android, ios = (path.read_text() for path in PATHS)\n    assert 'promotion' in android\n",
    ),
    EvaluationCase(
        case_id="module-tuple-shadowed",
        language=Language.PYTHON,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_promotion(PATHS):\n    android, ios = (path.read_text() for path in PATHS)\n    assert 'promotion' in android\n",
    ),
    EvaluationCase(
        case_id="module-tuple-global-write",
        language=Language.PYTHON,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\ndef replace_paths():\n    global PATHS\n    PATHS = runtime_paths()\ndef test_promotion():\n    android, ios = (path.read_text() for path in PATHS)\n    assert 'promotion' in android\n",
    ),
    EvaluationCase(
        case_id="unknown-path-producer",
        language=Language.PYTHON,
        source="PATHS = runtime_paths()\ndef test_promotion():\n    android, ios = (path.read_text() for path in PATHS)\n    assert 'promotion' in android\n",
    ),
    EvaluationCase(
        case_id="filtered-generator",
        language=Language.PYTHON,
        source="PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_promotion():\n    android, ios = (path.read_text() for path in PATHS if enabled(path))\n    assert 'promotion' in android\n",
    ),
    EvaluationCase(
        case_id="generated-dockerfile",
        language=Language.PYTHON,
        source="def test_image(tmp_path):\n    source = (tmp_path / 'Dockerfile').read_text()\n    assert 'COPY app/' in source\n",
    ),
    EvaluationCase(
        case_id="golden-dockerfile",
        language=Language.PYTHON,
        source="def test_image():\n    source = Path('golden/Dockerfile').read_text()\n    assert 'COPY app/' in source\n",
    ),
    EvaluationCase(
        case_id="shell-template-shebang-contract",
        language=Language.PYTHON,
        source="def test_interpreter():\n    source = Path('bootstrap.sh.tftpl').read_text()\n    assert source.startswith('#!/bin/sh\\n')\n",
    ),
    EvaluationCase(
        case_id="shebang-plus-command-is-behavior-oracle",
        language=Language.PYTHON,
        source="def test_bootstrap():\n    source = Path('bootstrap.sh.tftpl').read_text()\n    assert source.startswith('#!/bin/sh\\ninstall_agent')\n",
        expected=ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        case_id="terraform-json-has-specific-owner",
        language=Language.PYTHON,
        source="def test_policy():\n    source = Path('main.tf.json').read_text()\n    assert 'prevent_destroy' in source\n",
    ),
    EvaluationCase(
        case_id="terraform-test-json-has-specific-owner",
        language=Language.PYTHON,
        source="def test_policy():\n    source = Path('policy.tftest.json').read_text()\n    assert 'prevent_destroy' in source\n",
    ),
    EvaluationCase(
        case_id="unknown-build-file-basename",
        language=Language.PYTHON,
        source="def test_image():\n    source = Path('Dockerfile.notes').read_text()\n    assert 'COPY app/' in source\n",
    ),
)


@pytest.mark.parametrize("case", _SOURCE_FLOW_CASES, ids=[case.case_id for case in _SOURCE_FLOW_CASES])
def test_source_flow_regressions(case: EvaluationCase) -> None:
    diagnostics = check(case.source)
    assert bool(diagnostics) is (case.expected is ExpectedOutcome.MATCH)
    assert len(diagnostics) <= 1


def test_shebang_format_check_does_not_hide_later_command_oracle() -> None:
    [diagnostic] = check("""
        def test_bootstrap():
            source = Path('bootstrap.sh.tftpl').read_text()
            assert source.startswith('#!/bin/sh\\n')
            assert 'install_agent' in source
    """)
    assert diagnostic.line == 12


def test_unpacked_workflow_suppression_is_preserved() -> None:
    assert (
        check("""
        PATHS = (Path('android.yml'), Path('ios.yml'))
        def test_promotion():
            android, ios = (path.read_text() for path in PATHS)
            assert android.count('promotion') == 2  # sarj-noqa: SARJ402 -- checked format
            assert ios.count('promotion') == 2  # sarj-noqa: SARJ402 -- checked format
    """)
        == []
    )


def test_reassignment_kills_taint():
    assert (
        check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            source = render_runtime_value()
            assert "resource" in source
    """)
        == []
    )


def test_nested_scope_does_not_inherit_or_leak_taint():
    assert (
        check("""
        def test_policy():
            source = render_runtime_value()
            def helper():
                source = Path("workflow.yml").read_text()
                assert "resource" in source
            assert "resource" in source
    """)
        == []
    )


def test_exact_suppression_applies_only_to_sarj402():
    assert (
        check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            assert "permissions:" in source  # sarj-noqa: SARJ402 — wire snapshot contract
    """)
        == []
    )


def test_suppressed_assertion_does_not_hide_later_unsuppressed_assertion():
    diagnostics = check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            assert "one" in source  # sarj-noqa: SARJ402 — exact sentinel
            assert "two" in source
    """)
    assert len(diagnostics) == 1
    assert (
        len(
            check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            assert "permissions:" in source  # sarj-noqa: SARJ999 — separate policy
    """)
        )
        == 1
    )


@pytest.mark.parametrize(
    "source",
    [
        """
        def helper():
            source = Path("workflow.yml").read_text()
            assert "permissions:" in source
        """,
        """
        class Helpers:
            def test_like_helper(self):
                source = Path("workflow.yml").read_text()
                assert "permissions:" in source
        """,
        """
        @pytest.fixture
        def test_data():
            source = Path("workflow.yml").read_text()
            assert "permissions:" in source
        """,
        """
        class TestDerived(BaseTests):
            def test_policy(self):
                source = Path("workflow.yml").read_text()
                assert "permissions:" in source
        """,
        """
        class TestConstructed:
            def __init__(self):
                pass
            def test_policy(self):
                source = Path("workflow.yml").read_text()
                assert "permissions:" in source
        """,
        """
        class TestDisabled:
            __test__ = False
            def test_policy(self):
                source = Path("workflow.yml").read_text()
                assert "permissions:" in source
        """,
    ],
)
def test_skips_non_collected_test_like_functions(source: str):
    assert check(source) == []


def test_flags_import_proven_unittest_testcase():
    assert (
        len(
            check("""
        class TestPolicy(unittest.TestCase):
            def test_policy(self):
                source = Path("workflow.yml").read_text()
                self.assertIn("permissions:", source)
    """)
        )
        == 1
    )


@pytest.mark.parametrize(
    "source",
    [
        """
        def test_policy():
            class Path:
                pass
            source = Path("workflow.yml").read_text()
            assert "permissions:" in source
        """,
        """
        def test_policy(Path):
            source = Path("workflow.yml").read_text()
            assert "permissions:" in source
        """,
        """
        def test_policy(open):
            source = open("workflow.yml").read()
            assert "permissions:" in source
        """,
        """
        def test_policy():
            source = archive.member("workflow.yml").read_text()
            assert "permissions:" in source
        """,
    ],
)
def test_requires_proven_source_read_apis(source: str):
    assert check(source) == []


@pytest.mark.parametrize("binding", ["pytest = custom", "mark = custom"])
def test_class_scope_mark_shadowing_abstains(binding: str):
    decorator = "pytest.mark.custom" if binding.startswith("pytest") else "mark.custom"
    assert (
        check(f"""
        class TestPolicy:
            {binding}

            @{decorator}
            def test_policy(self):
                source = Path("workflow.yml").read_text()
                assert "permissions:" in source
    """)
        == []
    )


@pytest.mark.parametrize(
    "binding",
    [
        "if FLAG:\n    pytest = custom",
        "try:\n    from custom import mark\nexcept ImportError:\n    pass",
    ],
)
def test_compound_class_scope_mark_shadowing_abstains(binding: str):
    decorator = "pytest.mark.custom" if "pytest" in binding else "mark.custom"
    indented = textwrap.indent(binding, "    ")
    assert (
        check(f"""
        class TestPolicy:
{indented}

            @{decorator}
            def test_policy(self):
                source = Path("workflow.yml").read_text()
                assert "permissions:" in source
    """)
        == []
    )


@pytest.mark.parametrize("directory", ["fixtures", "golden", "snapshots"])
def test_allows_representation_contract_directories(directory: str):
    assert (
        check(f"""
        def test_policy():
            source = Path("tests/{directory}/workflow.yml").read_text()
            assert "permissions:" in source
    """)
        == []
    )


@pytest.mark.parametrize(
    "read",
    [
        "with Path('workflow.yml').open() as handle:\n        source = handle.read()",
        "with io.open('workflow.yml') as handle:\n        source = handle.readlines()",
    ],
)
def test_flags_import_proven_open_variants(read: str):
    body = textwrap.indent(read, "    ")
    assert len(check(f'def test_policy():\n{body}\n    assert "permissions:" in source\n')) == 1


@pytest.mark.parametrize("suffix", ["json", "jsonc", "sql", "toml"])
def test_flags_source_like_configuration_suffixes(suffix: str):
    assert (
        len(
            check(f"""
        def test_policy():
            source = Path("policy.{suffix}").read_text()
            assert "required" in source
    """)
        )
        == 1
    )


@pytest.mark.parametrize("raw_first", [True, False])
def test_mixed_branch_assignment_is_not_definitely_raw(raw_first: bool):
    first = 'Path("workflow.yml").read_text()' if raw_first else "render_runtime_value()"
    second = "render_runtime_value()" if raw_first else 'Path("workflow.yml").read_text()'
    assert (
        check(f"""
        def test_policy(condition):
            if condition:
                source = {first}
            else:
                source = {second}
            assert "permissions:" in source
    """)
        == []
    )


def test_zero_iteration_loop_does_not_create_definite_raw_taint():
    assert (
        check("""
        def test_policy(items):
            source = render_runtime_value()
            for item in items:
                source = Path("workflow.yml").read_text()
            assert "permissions:" in source
    """)
        == []
    )


def test_zero_iteration_while_does_not_create_definite_raw_taint():
    assert (
        check("""
        def test_policy():
            source = render_runtime_value()
            while False:
                source = Path("workflow.yml").read_text()
            else:
                observe(source)
            assert "permissions:" in source
    """)
        == []
    )


@pytest.mark.parametrize(
    "body",
    [
        "for source in runtime_values:\n        assert 'permissions:' in source",
        "with runtime_context() as source:\n        assert 'permissions:' in source",
        "try:\n        raises()\n    except Exception as source:\n        assert 'permissions:' in source",
        "source, other = runtime_pair()\n    assert 'permissions:' in source",
    ],
)
def test_binding_targets_kill_stale_raw_taint(body: str):
    indented = textwrap.indent(body, "    ")
    assert (
        check(f"""
        def test_policy():
            source = Path("workflow.yml").read_text()
{indented}
    """)
        == []
    )


def test_try_handler_siblings_do_not_share_taint():
    assert (
        check("""
        def test_policy():
            source = render_runtime_value()
            result = render_runtime_value()
            try:
                source = Path("workflow.yml").read_text()
            except OSError:
                result = source
            assert "permissions:" in result
    """)
        == []
    )


def test_match_case_siblings_do_not_share_taint():
    assert (
        check("""
        def test_policy(kind):
            source = render_runtime_value()
            result = render_runtime_value()
            match kind:
                case "source":
                    source = Path("workflow.yml").read_text()
                case "runtime":
                    result = source
            assert "permissions:" in result
    """)
        == []
    )


def test_flags_unittest_method_and_async_test():
    diagnostics = check("""
        class TestPolicy:
            def test_sync(self):
                assert "permissions" in Path("workflow.yml").read_text()

            async def test_async(self):
                source = Path("workflow.yml").read_text()
                assert source.count("permissions:") == 1
    """)
    assert len(diagnostics) == 2


def test_allows_direct_validator_execution():
    assert (
        check("""
        def test_policy():
            source = Path("workflow.yml").read_text()
            assert validate(source) == []
    """)
        == []
    )


def test_skips_non_test_and_generated_paths():
    source = "source = Path('workflow.yml').read_text()\nassert 'x' in source\n"
    assert check(source, "src/policy.py") == []
    assert check(f"# @generated\n{source}", "tests/test_generated.py") == []


def test_malformed_python_is_ignored():
    assert check("def test_x(:") == []


@pytest.mark.parametrize(
    "binding",
    [
        "del PATHS",
        "if FLAG:\n    PATHS = runtime_paths()",
        "for PATHS in runtime_paths():\n    pass",
        "from custom import PATHS",
        "from custom import *",
        "[(PATHS := runtime_paths()) for item in values]",
        "def helper(value=(PATHS := runtime_paths())):\n    pass",
        "helper = lambda value=(PATHS := runtime_paths()): value",
    ],
)
def test_module_tuple_rebinding_abstains(binding: str) -> None:
    assert (
        check(
            f"PATHS = (Path('android.yml'), Path('ios.yml'))\n{binding}\ndef test_policy():\n"
            "    android, ios = (path.read_text() for path in PATHS)\n"
            "    assert 'promotion' in android\n"
        )
        == []
    )


@pytest.mark.parametrize(
    "read",
    [
        "(path.read_text() for path in PATHS if enabled)",
        "(path.read_text() for path in PATHS for item in values)",
        "(path.read_text() async for path in PATHS)",
        "(custom_read(path) for path in PATHS)",
        "(path.read_text() for path in unknown_paths())",
        "(Path('workflow.yml').read_text() for Path in PATHS)",
        "((PATHS := path).read_text() for path in PATHS)",
    ],
)
def test_uncertain_unpacked_reads_abstain(read: str) -> None:
    assert (
        check(
            "PATHS = (Path('android.yml'), Path('ios.yml'))\n"
            "def test_policy():\n"
            f"    android, ios = {read}\n"
            "    assert 'promotion' in android\n"
        )
        == []
    )


def test_unpacked_raw_value_reassignment_kills_taint() -> None:
    assert (
        check("""
        PATHS = (Path('android.yml'), Path('ios.yml'))
        def test_policy():
            android, ios = (path.read_text() for path in PATHS)
            android = runtime_value()
            assert 'promotion' in android
    """)
        == []
    )


@pytest.mark.parametrize(
    "body",
    [
        "match runtime_paths():\n    case PATHS:\n        android, ios = (path.read_text() for path in PATHS)\n        assert 'promotion' in android",
        "try:\n    run()\nexcept RuntimePaths as PATHS:\n    android, ios = (path.read_text() for path in PATHS)\n    assert 'promotion' in android",
    ],
)
def test_capture_binding_shadows_module_tuple(body: str) -> None:
    assert (
        check(f"PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_policy():\n{textwrap.indent(body, '    ')}\n")
        == []
    )


@pytest.mark.parametrize(
    "binding",
    [
        "callback = lambda replacement=(PATHS := runtime_paths()): replacement",
        "def helper(replacement=(PATHS := runtime_paths())):\n    pass",
        "@decorate(PATHS := runtime_paths())\ndef helper():\n    pass",
        "class Helper(base(PATHS := runtime_paths())):\n    pass",
        "[(PATHS := runtime_paths()) for item in values]",
    ],
)
def test_enclosing_expression_shadows_module_tuple(binding: str) -> None:
    body = f"{binding}\nandroid, ios = (path.read_text() for path in PATHS)\nassert 'promotion' in android\n"
    assert (
        check(f"PATHS = (Path('android.yml'), Path('ios.yml'))\ndef test_policy():\n{textwrap.indent(body, '    ')}")
        == []
    )


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("__test__ = False", 0),
        ("__test__: bool = False", 0),
        ("__test__ = True", 1),
        ("__test__ = False\n__test__ = True", 1),
        ("__test__ = True\n__test__ = False", 0),
        ("__test__ = False\n__test__: bool", 0),
        ("__test__ = False\ndel __test__", 1),
        ("__test__ = False\n__test__ |= True", 1),
        ("__test__ = False\ndef __test__():\n    pass", 1),
        ("__test__ = False\ndef configure():\n    __test__ = True", 0),
        ("__test__ = False\nclass Other:\n    __test__ = True", 0),
    ],
)
def test_module_collection_flag_preserves_binding_and_scope(declaration: str, expected: int) -> None:
    source = (
        declaration + "\n"
        "def test_policy():\n"
        "    source = Path('workflow.yml').read_text()\n"
        "    assert 'permissions:' in source\n"
    )
    assert len(check(source)) == expected


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        pytest.param("__test__ = False\nclass Configure:\n    __test__ = True", 0, id="class-local"),
        pytest.param(
            "__test__ = False\nclass Configure:\n    global __test__\n    __test__ = True", 1, id="class-global"
        ),
        pytest.param(
            "__test__ = False\nclass Configure:\n    class Nested:\n        global __test__\n        __test__ = True",
            1,
            id="nested-class-global",
        ),
        pytest.param(
            "__test__ = False\nclass Configure:\n    global __test__\n    class Nested:\n        __test__ = True",
            0,
            id="outer-global-nested-local",
        ),
        pytest.param(
            "__test__ = False\nclass Configure:\n    global __test__\n    import builtins as __test__",
            1,
            id="class-global-import",
        ),
        pytest.param("__test__ = False\ndef configure(flag=(__test__ := True)):\n    pass", 1, id="function-default"),
        pytest.param(
            "__test__ = False\ndef configure(*, flag=(__test__ := True)):\n    pass", 1, id="function-keyword-default"
        ),
        pytest.param(
            "__test__ = False\nasync def configure(flag=(__test__ := True)):\n    pass", 1, id="async-function-default"
        ),
        pytest.param(
            "__test__ = False\n@(__test__ := lambda value: value)\ndef configure():\n    pass",
            1,
            id="function-decorator",
        ),
        pytest.param("__test__ = False\nclass Configure((__test__ := object)):\n    pass", 1, id="class-base"),
        pytest.param(
            "__test__ = False\nclass Configure(metaclass=(__test__ := type)):\n    pass", 1, id="class-keyword"
        ),
        pytest.param(
            "__test__ = False\n@(__test__ := lambda value: value)\nclass Configure:\n    pass", 1, id="class-decorator"
        ),
        pytest.param(
            "__test__ = False\nclass Configure:\n    def configure(flag=(__test__ := True)):\n        pass",
            0,
            id="class-local-method-default",
        ),
        pytest.param(
            "__test__ = False\nclass Configure:\n    global __test__\n    def configure(flag=(__test__ := True)):\n        pass",
            1,
            id="class-global-method-default",
        ),
        pytest.param(
            "__test__ = False\ndef configure():\n    global __test__\n    __test__ = True",
            0,
            id="deferred-function-global",
        ),
        pytest.param(
            "__test__ = False\nclass Configure:\n    def configure(self):\n        global __test__\n        __test__ = True",
            0,
            id="deferred-method-global",
        ),
        pytest.param("__test__ = False\nconfigure = lambda flag=(__test__ := True): flag", 1, id="lambda-default"),
        pytest.param("__test__ = False\nconfigure = lambda: (__test__ := True)", 0, id="deferred-lambda"),
        pytest.param("__test__ = False\n[(__test__ := True) for item in (0,)]", 1, id="eager-comprehension"),
        pytest.param("__test__ = False\n[__test__ for __test__ in (True,)]", 0, id="comprehension-local-target"),
        pytest.param("__test__ = False\n((__test__ := True) for item in (0,))", 0, id="deferred-generator"),
        pytest.param("__test__ = False\nmatch True:\n    case __test__:\n        pass", 1, id="module-pattern-capture"),
        pytest.param(
            "__test__ = False\ntry:\n    raise ValueError\nexcept ValueError as __test__:\n    pass",
            1,
            id="module-exception-capture",
        ),
    ],
)
def test_module_collection_eager_writes_respect_scopes(declaration: str, expected: int) -> None:
    source = (
        declaration + "\n"
        "def test_policy():\n"
        "    source = Path('workflow.yml').read_text()\n"
        "    assert 'permissions:' in source\n"
    )
    assert len(check(source)) == expected


@pytest.mark.parametrize(
    "body",
    [
        'assert "iac/main.tf" in _strings(Path("scripts/check_paths.py"))',
        'strings = {node.value for node in ast.walk(ast.parse(Path("scripts/check_paths.py").read_text())) if isinstance(node, ast.Constant)}\nassert any("main.tf" in value for value in strings)',
        'strings = _strings(Path("scripts/check_paths.py"))\nassert all(value != "x" for value in strings)',
        'assert any(value.startswith("#!") for value in _strings(Path("scripts/check_paths.py")))',
    ],
)
def test_flags_source_string_bag_membership(body: str) -> None:
    diagnostics = check(
        "import ast\ndef _strings(path):\n"
        "    return frozenset(node.value for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Constant) and isinstance(node.value, str))\n"
        f"def test_paths():\n{textwrap.indent(body, '    ')}\n"
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ402"
    assert diagnostics[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    "body",
    [
        'used = {node.attr for node in ast.walk(ast.parse(Path("reports.py").read_text())) if isinstance(node, ast.Attribute)}\nassert used <= {"upload"}\nassert "upload" in used',
        'assert "x" in {node.value for node in ast.walk(ast.parse(render())) if isinstance(node, ast.Constant)}',
        'assert "x" in _strings(tmp_path / "reports.py")',
        'assert _strings(Path("scripts/check_paths.py")) == frozenset({"a"})',
        'assert "x" in _results()',
        'strings = _strings(Path("scripts/check_paths.py"))\nstrings = runtime_value()\nassert "x" in strings',
        'assert "x" in _strings(Path("fixtures/reports.py"))',
        'assert "x" in _strings(Path("golden/reports.py"))',
        'assert "x" in _strings(Path("snapshots/reports.py"))',
        '_strings = lambda path: {"x"}\nassert "x" in _strings(Path("reports.py"))',
        'assert len(_strings(Path("scripts/check_paths.py")))',
        'strings = _strings(Path("scripts/check_paths.py"))\nstrings |= {"a"}\nassert "x" in strings',
        'strings = _strings(Path("scripts/check_paths.py"))\ndef strings():\n    return {"a"}\nassert "x" in strings',
        'strings = _strings(Path("scripts/check_paths.py"))\nfrom runtime import strings\nassert "x" in strings',
        'assert "x" in _literal_strings()',
    ],
)
def test_allows_non_source_and_structural_bags(body: str) -> None:
    diagnostics = check(
        "import ast\nfrom app import handlers\n"
        "def _strings(path):\n"
        "    return frozenset(node.value for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Constant))\n"
        "def _results():\n"
        "    return [node.value for node in ast.walk(ast.parse(inspect.getsource(handlers))) if isinstance(node, ast.Constant)]\n"
        "def _literal_strings():\n"
        '    return {node.value for node in ast.walk(ast.parse(Path("scripts/check_paths.py").read_text())) if isinstance(node, ast.Constant)}\n'
        f"def test_paths(tmp_path):\n{textwrap.indent(body, '    ')}\n"
    )
    assert len(diagnostics) == 0


@pytest.mark.parametrize(
    ("imports", "helper", "body", "expected"),
    [
        (
            "from tests.support import strings_of",
            "",
            'assert "iac/main.tf" in strings_of(ROOT / "scripts/check_paths.py")',
            1,
        ),
        (
            "from app import handlers",
            "def _results():\n    return [node.value for node in ast.walk(ast.parse(inspect.getsource(handlers))) if isinstance(node, ast.Constant) and isinstance(node.value, str)]\n",
            "assert any(wording in result for result in _results())",
            1,
        ),
        (
            "from app import handlers as chat_handlers\nimport importlib\nimport pkgutil",
            'def _results():\n    modules = (importlib.import_module(f"{chat_handlers.__name__}.{module.name}") for module in pkgutil.iter_modules(chat_handlers.__path__))\n    return [node.value for module in modules for node in ast.walk(ast.parse(inspect.getsource(module))) if isinstance(node, ast.Constant) and isinstance(node.value, str)]\n',
            "assert any(wording in result for result in _results())",
            1,
        ),
        (
            "from vendorlib.workflows import warm_transfer",
            "def _library_string_literals(source):\n    return {node.value for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant) and isinstance(node.value, str)}\n",
            'source = _library_string_literals(Path(inspect.getfile(warm_transfer)).read_text())\nfor needle in ("a", "b"):\n    assert any(needle in literal for literal in source)\nsource = _library_string_literals(inspect.getsource(warm_transfer))\nfor needle in ("a", "b"):\n    assert any(needle in literal for literal in source)',
            0,
        ),
    ],
)
def test_project_source_string_bags(tmp_path: Path, imports: str, helper: str, body: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    sources: dict[Path, str] = {}
    for relative, source in {
        "app/__init__.py": "from . import handlers\n",
        "app/handlers.py": "import typing\nRESULT = 'a'\n",
        "tests/__init__.py": "",
        "tests/support.py": "import ast\ndef strings_of(path):\n    return frozenset(node.value for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Constant) and isinstance(node.value, str))\n",
        "tests/test_paths.py": (
            f"import ast\nimport inspect\nfrom pathlib import Path\n{imports}\n"
            f"ROOT = Path(__file__).parents[1]\n{helper}"
            f"def test_paths(wording):\n{textwrap.indent(body, '    ')}\n"
        ),
    }.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        sources[path] = source
    rule = NoRawSourceTextTestOracle()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    test = tmp_path / "tests/test_paths.py"
    diagnostics = rule.check(test, sources[test])
    assert len(diagnostics) == expected
    assert all(diagnostic.code == "SARJ402" for diagnostic in diagnostics)
    assert all(diagnostic.severity is Severity.WARNING for diagnostic in diagnostics)


@pytest.mark.parametrize("read", ["path.read_text()", "path.read_bytes().decode()", "open(path).read()"])
def test_unittest_string_bag_membership(read: str) -> None:
    diagnostics = check(
        "import ast\ndef _strings(path):\n"
        f"    return [node.value for node in ast.walk(ast.parse({read})) if isinstance(node, ast.Constant)]\n"
        "class TestPaths(unittest.TestCase):\n"
        "    def test_paths(self):\n"
        '        self.assertNotIn("x", _strings(Path("scripts/check_paths.py")))\n'
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ402"
    assert diagnostics[0].severity is Severity.WARNING


def test_string_bag_preserves_raw_oracle_origin() -> None:
    diagnostics = check(
        "import ast\n"
        "def test_paths():\n"
        '    source = Path("reports.py").read_text()\n'
        "    strings = {node.value for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant)}\n"
        '    assert "x" in strings\n'
        '    assert "x" in source\n'
        '    assert "y" in strings\n'
    )
    assert len(diagnostics) == 2
    assert [diagnostic.line for diagnostic in diagnostics] == [12, 13]
    assert all(diagnostic.code == "SARJ402" for diagnostic in diagnostics)
    assert all(diagnostic.severity is Severity.WARNING for diagnostic in diagnostics)


@pytest.mark.parametrize(
    "module",
    [
        "ROOT = Path(__file__).parents[1]\nSCRIPT = ROOT / 'deploy.sh'\n",
        "SCRIPT: Path = Path('deploy.sh')\n",
        "ENTRY = Path('entry.py')\nSCRIPT = ENTRY.with_name('deploy.sh')\n",
    ],
)
def test_flags_module_path_constant(module: str) -> None:
    source = f"{module}def test_deploy():\n    assert '--locked' in SCRIPT.read_text()\n"
    assert len(check(source)) == 1


_UNCERTAIN_MODULE_PATHS = (
    "SCRIPT = Path('deploy.sh')\nSCRIPT = runtime_path()\ndef test_deploy():\n    assert 'x' in SCRIPT.read_text()\n",
    "SCRIPT = Path('deploy.sh')\ndef test_deploy(SCRIPT):\n    assert 'x' in SCRIPT.read_text()\n",
    "SCRIPT = Path('deploy.sh')\ndef move():\n    global SCRIPT\n    SCRIPT = runtime_path()\ndef test_deploy():\n    assert 'x' in SCRIPT.read_text()\n",
    "SCRIPT = Path('fixtures/deploy.sh')\ndef test_deploy():\n    assert 'x' in SCRIPT.read_text()\n",
    "import yaml\nSCRIPT = Path(yaml.__file__)\ndef test_deploy():\n    assert 'x' in SCRIPT.read_text()\n",
    "NAME = 'a' + '.sh'\ndef test_deploy(checkout):\n    assert 'x' in (checkout / NAME).read_text()\n",
    "NAME = f'{VERSION}.sh'\ndef test_deploy(checkout):\n    assert 'x' in (checkout / NAME).read_text()\n",
    "MANIFEST = 'pyproject.toml'\ndef test_retire(checkout):\n    assert (checkout / MANIFEST).read_text() == 'x'\n",
)


def test_allows_uncertain_module_path_constant(subtests: pytest.Subtests) -> None:
    for source in _UNCERTAIN_MODULE_PATHS:
        with subtests.test(source=source):
            assert check(source) == []


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("@pytest.fixture\ndef cache(tmp_path):\n    return Cache(tmp_path)\n", 0),
        ("@pytest.fixture()\ndef cache(tmp_path):\n    root = tmp_path / 'repo'\n    yield root\n", 0),
        (
            "@pytest.fixture\ndef cache(base):\n    return base / 'cache'\n@pytest.fixture\ndef base(tmp_path):\n    return tmp_path\n",
            0,
        ),
        ("@pytest.fixture\ndef cache():\n    return Path(__file__).parents[1]\n", 1),
        ("@pytest.fixture\ndef cache(tmp_path):\n    return Path(__file__).parents[1]\n", 1),
        ("@pytest.fixture\ndef cache(tmp_path):\n    root = tmp_path\n    root = REPOSITORY\n    return root\n", 1),
        (
            "@pytest.fixture\ndef cache(tmp_path):\n    if LOCAL:\n        return REPOSITORY\n    return tmp_path\n",
            1,
        ),
        ("@pytest.fixture\ndef cache(tmp_path):\n    root: Path = tmp_path / 'repo'\n    return root\n", 0),
        *(
            (f"@pytest.fixture\ndef cache(tmp_path):\n    root = tmp_path\n    {rebinding}\n    return root\n", 1)
            for rebinding in (
                "root: Path = Path('repo')",
                "root, count = Path('repo'), 1",
                "for root in [Path('repo')]: pass",
                "if LOCAL: root = Path('repo')",
            )
        ),
        ("@pytest.fixture\ndef cache(tmp_path):\n    print(tmp_path := Path('repo'))\n    return tmp_path\n", 1),
        ("@pytest.fixture\ndef cache(tmp_path):\n    return tmp_path if CI else Path('repo')\n", 1),
        (
            "@pytest.fixture\ndef cache(tmp_path):\n    return tmp_path\n@pytest.fixture\ndef cache():\n    return Path('repo')\n",
            1,
        ),
        ("@pytest.fixture\ndef cache(tmp_path):\n    return tmp_path\n@mark.parametrize('cache', [Path('repo')])\n", 1),
        ("@pytest.fixture(name='other')\ndef cache(tmp_path):\n    return tmp_path\n", 1),
        ("def cache(tmp_path):\n    return tmp_path\n", 1),
    ],
)
@pytest.mark.parametrize(
    "body",
    [
        "    assert (cache / 'index.js').read_text() == 'x'\n",
        "    first, second = cache / 'one', cache / 'two'\n    assert (second / 'index.js').read_text() == 'x'\n",
    ],
)
def test_temporary_fixture_paths_are_generated_output(fixture: str, expected: int, body: str) -> None:
    assert len(check(f"{fixture}def test_install(cache):\n{body}")) == expected
