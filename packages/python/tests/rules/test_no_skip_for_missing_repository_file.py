from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_skip_for_missing_repository_file import NoSkipForMissingRepositoryFile


if TYPE_CHECKING:
    from pathlib import Path


_CI = "CI = os.environ.get('CI')\n"
_IMPORTS = "import os\nimport shutil\nimport sys\nfrom pathlib import Path\n\nimport pytest\n\n"
_DATA = 'DATA = Path(__file__).resolve().parents[1] / "docs" / "limits.json"\n'


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    (root / ".git").mkdir(parents=True)
    return root


def _missing(root: Path, body: str, *, test: str = "tests/test_limits.py") -> list[str]:
    findings = NoSkipForMissingRepositoryFile().check(root / test, _IMPORTS + body)
    return [finding.message.split("`")[1] for finding in findings]


def _guard(condition: str, *, before: str = "", parameters: str = "") -> str:
    return f"{_DATA}\ndef test_limits({parameters}):\n{before}    if {condition}:\n        pytest.skip('missing')\n"


def _path(expression: str) -> str:
    return f"\ndef test_limits(tmp_path):\n    path = {expression}\n    if not path.exists():\n        pytest.skip('missing')\n"


_REPORTED = {
    "exists": _guard("not DATA.exists()"),
    "is_file": _guard("not DATA.is_file()"),
    "is_dir": _guard("not DATA.is_dir()"),
    "another prerequisite as well": _guard("shutil.which('node') is None or not DATA.exists()"),
    "else branch": f"{_DATA}\ndef test_limits():\n    if DATA.exists():\n        check()\n    else:\n        pytest.skip('missing')\n",
    "one of two files": _guard("not (DATA.exists() and Path('/models/a').exists())"),
    "fixture": f"{_DATA}\n@pytest.fixture\ndef limits():\n    if not DATA.exists():\n        pytest.skip('missing')\n    return DATA\n",
    "module": f"{_DATA}\nif not DATA.exists():\n    pytest.skip('missing', allow_module_level=True)\n",
    "method": f"{_DATA}\nclass TestLimits:\n    def test_limits(self):\n        if not DATA.exists():\n            pytest.skip('missing')\n",
    "decorator": f"{_DATA}\n@pytest.mark.skipif(not DATA.exists(), reason='missing')\ndef test_limits():\n    check()\n",
    "shared mark": f"{_DATA}needs_data = pytest.mark.skipif(not DATA.exists(), reason='missing')\n",
    "two guards for one file": (
        f"{_DATA}\n@pytest.mark.skipif(not DATA.exists(), reason='missing')\ndef test_first():\n    check()\n\n\n"
        "def test_limits():\n    if not DATA.is_file():\n        pytest.skip('missing')\n"
    ),
    "import alias": f"from pytest import skip as leave\n{_DATA}\ndef test_limits():\n    if not DATA.exists():\n        leave('missing')\n",
}

_SILENT = {
    "present file": _guard("DATA.exists()"),
    "else branch of a missing file": (
        f"{_DATA}\ndef test_limits():\n    if not DATA.exists():\n        check()\n    else:\n        pytest.skip('present')\n"
    ),
    "present file in a mark": f"{_DATA}\nmark = pytest.mark.skipif(DATA.exists(), reason='present')\n",
    "both conditions needed": _guard("not DATA.exists() and sys.platform == 'win32'"),
    "one of two files is enough": _guard("not (DATA.exists() or Path('/models/a').exists())"),
    "platform": _guard("sys.platform != 'linux'"),
    "user": _guard("os.geteuid() == 0"),
    "credential": _guard("not os.environ.get('API_KEY')"),
    "network": _guard("not reachable('example.com')"),
    "program": _guard("shutil.which('node') is None"),
    "fails when a flag is set, else skips": (
        f"{_DATA}\ndef test_limits():\n    if STRICT:\n        check()\n    elif not DATA.exists():\n"
        "        pytest.skip('missing')\n"
    ),
    "raises when a flag is set, then skips": (
        f"{_DATA}\ndef test_limits():\n    if not DATA.exists():\n        if STRICT:\n"
        "            raise FileNotFoundError(DATA)\n        pytest.skip('missing')\n"
    ),
    "writes the file, then skips": (
        f"{_DATA}\ndef test_limits():\n    if not DATA.exists():\n        written = DATA.write_text(render())\n"
        "        pytest.skip('written, run again')\n"
    ),
    "another test requires the file": (
        _guard("not DATA.exists()") + "\ndef test_committed():\n    assert DATA.is_file()\n"
    ),
    "the module requires the file": (
        _guard("not DATA.exists()")
        + "\nif STRICT and not (Path(__file__).parents[1] / 'docs/limits.json').exists():\n    raise RuntimeError('missing')\n"
    ),
    "else branch with more statements": (
        f"{_DATA}\ndef test_limits():\n    if DATA.exists():\n        check()\n    else:\n        build()\n"
        "        pytest.skip('missing')\n"
    ),
    "checked first, with a named result": _guard(
        "missing", before="    missing = not DATA.exists()\n    assert not (missing and STRICT)\n"
    ),
    "knows CI": _CI + _guard("not DATA.exists()", before="    if CI:\n        return check(DATA)\n"),
    "knows CI in a mark": f"{_DATA}{_CI}\nmark = pytest.mark.skipif(not DATA.exists() and not CI, reason='missing')\n",
    "imports a flag for CI": "from tests.env import CI\n"
    + _guard("not DATA.exists()", before="    if CI:\n        return\n"),
    "knows GitHub Actions": _guard("not DATA.exists()", before="    local = 'GITHUB_ACTIONS' not in os.environ\n"),
    "another object's exists": _guard("not store.exists()"),
    "exists with arguments": _guard("not DATA.exists(follow_symlinks=False)"),
    "another value named __file__": _guard(
        "not (Path(__file__).parent / 'a.json').exists()", before="    __file__ = find()\n"
    ),
    "other method": _guard("not DATA.read_text()"),
    "other call": f"{_DATA}\ndef test_limits():\n    if not DATA.exists():\n        report('missing')\n",
    "skip of another library": f"{_DATA}\ndef test_limits(cursor):\n    if not DATA.exists():\n        cursor.skip(1)\n",
}

_REPOSITORY_PATHS = {
    "parent": ("Path(__file__).parent / 'limits.json'", "tests/limits.json"),
    "chained parents": ("Path(__file__).parents[1].parent / 'repository' / 'a.json'", "a.json"),
    "absolute": ("Path(__file__).absolute().parent.joinpath('data', 'a.json')", "tests/data/a.json"),
    "dots": ("Path(__file__).parent / '..' / 'docs' / 'a.json'", "docs/a.json"),
}

_OTHER_PATHS = {
    "absolute path": "Path('/models/a.bin')",
    "absolute part": "Path(__file__).parent / '/models/a.bin'",
    "relative path": "Path('docs/a.json')",
    "process": "Path('/proc/self/fd')",
    "temporary": "tmp_path / 'a.json'",
    "temporary below the test": "Path(__file__).parent / tmp_path",
    "git folder": "Path(__file__).parents[1] / '.git'",
    "git file": "Path(__file__).parents[1] / '.git' / 'HEAD'",
    "null byte": "Path(__file__).parent / 'a\\0b' / 'c'",
    "lone surrogate": "Path(__file__).parent / 'a\\ud800'",
    "repository": "Path(__file__).parents[1]",
    "number": "Path(__file__).parent / 5",
    "very deep": "Path(__file__).parent" + " / 'a'" * 2000,
    "environment": "Path(os.environ['DATA'])",
    "environment below the test": "Path(__file__).parent / os.environ['DATA']",
    "outside the repository": "Path(__file__).parents[2] / 'other-repository' / 'a.json'",
    "above the file system": "Path(__file__).parents[99] / 'a.json'",
    "installed package": "Path(yaml.__file__).parent / 'a.json'",
    "computed": "Path(find(__file__)) / 'a.json'",
    "path that refers to itself": "path / __file__",
}


def test_reports_a_skip_for_a_missing_repository_file(repository: Path, subtests: pytest.Subtests) -> None:
    for name, body in _REPORTED.items():
        with subtests.test(name):
            assert set(_missing(repository, body)) == {"docs/limits.json"}


@pytest.mark.parametrize(
    ("test", "path", "file"),
    [
        pytest.param(
            "chat/tests/unit/test_contract.py",
            "Path(__file__).resolve().parents[2].parent / 'sidecar' / 'scenario' / 'scenario.json'",
            "sidecar/scenario/scenario.json",
            id="parents-then-parent",
        ),
        pytest.param(
            "apps/integration/tests/test_manifest.py",
            "(Path(__file__).resolve().parents[3] / 'libraries' / 'common' / 'v3.py')",
            "libraries/common/v3.py",
            id="module-in-another-package",
        ),
        pytest.param(
            "python/common/tests/unit/test_drift.py",
            "Path(__file__).resolve().parents[4] / 'apps/web/src/fields.tsx'",
            "apps/web/src/fields.tsx",
            id="whole-path-in-one-string",
        ),
        pytest.param(
            "python/worker/tests/test_settings.py",
            "Path(__file__).parents[3] / 'iac' / 'judges.json'",
            "iac/judges.json",
            id="path-without-resolve",
        ),
    ],
)
def test_reports_paths_as_drift_tests_write_them(repository: Path, test: str, path: str, file: str) -> None:
    module_level = (
        f"SOURCE = {path}\n\ndef test_drift():\n    if not SOURCE.exists():\n        pytest.skip('missing')\n"
    )

    assert _missing(repository, module_level, test=test) == [file]
    assert _missing(repository, _path(path), test=test) == [file]


def test_reports_a_drift_test_with_the_file_name_as_a_parameter(repository: Path) -> None:
    body = (
        "AGENTS = Path(__file__).resolve().parents[1] / 'agents'\n\n"
        "@pytest.mark.parametrize(('file', 'manifest'), [('chat.py', CHAT), ('onboarding.py', ONBOARDING)], ids=['a', 'b'])\n"
        "def test_drift(file: str, manifest: frozenset[str]):\n    path = AGENTS / file\n"
        "    if not path.exists():\n        pytest.skip('missing')\n"
    )

    assert _missing(repository, body) == ["agents/chat.py"]


def test_accepts_other_conditions_and_guards_that_fail_in_ci(repository: Path, subtests: pytest.Subtests) -> None:
    for name, body in _SILENT.items():
        with subtests.test(name):
            assert _missing(repository, body) == []


def test_resolves_paths_built_from_the_test_file(repository: Path, subtests: pytest.Subtests) -> None:
    for name, (expression, target) in _REPOSITORY_PATHS.items():
        with subtests.test(name):
            assert _missing(repository, _path(expression)) == [target]


def test_accepts_paths_that_the_repository_does_not_own(repository: Path, subtests: pytest.Subtests) -> None:
    for name, expression in _OTHER_PATHS.items():
        with subtests.test(name):
            assert _missing(repository, _path(expression)) == []


@pytest.mark.parametrize(
    ("decorator", "targets"),
    [
        pytest.param("'name', ['a.py', 'b.py']", ["docs/a.py"], id="one-parameter"),
        pytest.param("('name', 'size'), [('a.py', 1), pytest.param('b.py', 2, id='b')]", ["docs/a.py"], id="two"),
        pytest.param("'size, name', [(1, 'a.py')]", ["docs/a.py"], id="names-in-one-string"),
        pytest.param("'name', ['a.py', 'b.log']", [], id="one-value-is-ignored"),
        pytest.param("'name', ['a.py', PRIVATE]", [], id="one-value-is-unknown"),
        pytest.param("'name', []", [], id="no-values"),
        pytest.param("'name', NAMES", [], id="unknown-values"),
        pytest.param("'name', ['a.py'], indirect=True", [], id="fixture-gets-the-value"),
        pytest.param("('name', 'size'), [('a.py',)]", [], id="wrong-length"),
        pytest.param("'size', ['a.py']", [], id="other-parameter"),
        pytest.param("'name', [('a.py',)]", [], id="value-is-a-tuple"),
        pytest.param("'name', [Path(__file__), 'a.py']", ["tests/test_limits.py"], id="absolute-value"),
    ],
)
def test_reads_literal_parameter_values(repository: Path, decorator: str, targets: list[str]) -> None:
    (repository / ".gitignore").write_text("*.log\n")
    body = (
        f"@pytest.mark.parametrize({decorator})\ndef test_limits(name, size):\n"
        "    path = Path(__file__).parents[1] / 'docs' / name\n    if not path.exists():\n        pytest.skip('missing')\n"
    )

    assert _missing(repository, body) == targets


@pytest.mark.parametrize(
    ("ignored", "file", "reported"),
    [
        pytest.param("", "docs/a.json", True, id="nothing-ignored"),
        pytest.param("*.json", "docs/a.json", False, id="suffix"),
        pytest.param("a.json", "docs/a.json", False, id="name-at-any-depth"),
        pytest.param("/a.json", "docs/a.json", True, id="name-only-at-the-root"),
        pytest.param("docs/", "web/docs/a.json", False, id="folder-at-any-depth"),
        pytest.param("docs/*.json", "docs/a.json", False, id="path"),
        pytest.param("docs/*.json", "docs/deep/a.json", True, id="path-does-not-cross-folders"),
        pytest.param("docs/**/a.json", "docs/very/deep/a.json", False, id="path-across-folders"),
        pytest.param("docs/*\n!docs/a.json", "docs/a.json", True, id="exception"),
        pytest.param("!docs/a.json\ndocs/*", "docs/a.json", False, id="last-line-wins"),
        pytest.param("*\n!*/\n!*.py", "docs/a.json", False, id="folder-exception-leaves-files-ignored"),
        pytest.param("*\n!*/\n!*.py", "docs/a.py", True, id="folder-exception-reaches-files"),
        pytest.param("\\!a.json", "!a.json", False, id="escaped-exclamation-mark"),
        pytest.param("\\#a.json", "#a.json", False, id="escaped-hash"),
        pytest.param("\\#b.json", "docs/a.json", True, id="escaped-hash-of-another-file"),
        pytest.param("#*", "#a.json", True, id="comment"),
        pytest.param("[^b].json", "a.json", False, id="negated-set"),
        pytest.param("\ufeffdocs/", "docs/a.json", False, id="byte-order-mark"),
        pytest.param("b\\*.json", "docs/a.json", False, id="escape-that-is-not-understood"),
        pytest.param("docs/\n!docs/a.json", "docs/a.json", False, id="no-exception-below-an-ignored-folder"),
        pytest.param("", "node_modules/a/index.js", False, id="node-modules"),
        pytest.param("", "web/dist/a.js", False, id="built"),
        pytest.param("", ".venv/bin/python", False, id="virtual-environment"),
        pytest.param("", ".cache/a.json", False, id="cache"),
        pytest.param("", "models/a.onnx", False, id="model"),
        pytest.param("!build", "build/a.json", True, id="committed-build-folder"),
    ],
)
def test_accepts_files_that_git_ignores(repository: Path, ignored: str, file: str, reported: bool) -> None:
    (repository / ".gitignore").write_text(f"{ignored}\n\n", encoding="utf-8")

    assert _missing(repository, _path(f"Path(__file__).parents[1] / '{file}'")) == ([file] if reported else [])


@pytest.mark.parametrize(
    "file", ["site-packages/a.py", "venv/a.py", "__pycache__/a.pyc", "build/a.js", "a.gguf", "a.pt", "a.safetensors"]
)
def test_accepts_usual_output_folders_and_model_weights(repository: Path, file: str) -> None:
    assert _missing(repository, _path(f"Path(__file__).parent / 'data' / '{file}'")) == []


def test_reads_many_values_quickly(repository: Path) -> None:
    names = [f"n{number}" for number in range(300)]
    marks = "".join(f"@pytest.mark.parametrize('{name}', {names})\n" for name in "abcd")
    body = marks + _path("Path(__file__).parent / a / b / c / d").replace("tmp_path", "a, b, c, d")[1:]

    assert _missing(repository, body) == ["tests/n0/n0/n0/n0"]


@pytest.mark.parametrize("path", ["Path(__file__).parent / 'a\\0b' / 'c'", "path / __file__"])
def test_reports_other_files_beside_an_unusable_path(repository: Path, path: str) -> None:
    body = _path(path) + _REPORTED["exists"]

    assert _missing(repository, body) == ["docs/limits.json"]


def test_reads_values_only_from_parametrize(repository: Path) -> None:
    body = (
        "@pytest.mark.files('name', ['a.py'])\n" + _path("Path(__file__).parent / name").replace("tmp_path", "name")[1:]
    )

    assert _missing(repository, body) == []


def test_needs_every_value_to_be_a_path(repository: Path) -> None:
    body = (
        "@pytest.mark.parametrize('path', [Path(__file__).parent / 'a.py', 'docs/b.py'])\n"
        "def test_limits(path):\n    if not Path(path).exists():\n        pytest.skip('missing')\n"
    )

    assert _missing(repository, body) == []


def test_reads_the_ignore_file_beside_the_target(repository: Path) -> None:
    (repository / "docs").mkdir()
    (repository / "docs" / ".gitignore").write_text("/a.json\n")

    assert _missing(repository, _path("Path(__file__).parents[1] / 'docs' / 'a.json'")) == []
    assert _missing(repository, _path("Path(__file__).parents[1] / 'docs' / 'deep' / 'a.json'")) == ["docs/deep/a.json"]


def test_answers_the_same_whether_the_file_exists(repository: Path) -> None:
    (repository / "docs").mkdir()
    (repository / "docs" / "limits.json").write_text("{}")

    assert _missing(repository, _REPORTED["exists"]) == ["docs/limits.json"]


def test_accepts_generated_tests(repository: Path) -> None:
    source = "# Code generated by a tool. DO NOT EDIT.\n" + _IMPORTS + _REPORTED["exists"]

    assert NoSkipForMissingRepositoryFile().check(repository / "tests" / "test_limits.py", source) == []


def test_accepts_a_suppression(repository: Path) -> None:
    body = _REPORTED["exists"].rstrip() + "  # sarj-noqa: SARJ848 -- the file comes with a private submodule\n"

    assert _missing(repository, body) == []
