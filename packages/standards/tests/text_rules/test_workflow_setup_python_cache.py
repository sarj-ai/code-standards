from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_setup_python_cache import WorkflowSetupPythonCache
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_ACTION = Path(".github/actions/test-python/action.yml")
_RULE = WorkflowSetupPythonCache()


def test_documented_examples_verify() -> None:
    rule = selected(RuleSelector.parse("text:workflow-setup-python-cache"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_uncached_setup_python_before_install(subtests: pytest.Subtests) -> None:
    commands = (
        "pip install -r requirements.txt",
        "pip3 install --requirement=requirements-dev.txt",
        "pip install -rrequirements.txt",
        "python -m pip install --force-reinstall dist/*.whl -r tests/requirements.txt",
        "python -mpip install -r requirements.txt",
        "python -Im pip install -r requirements.txt",
        "python3.14 -I -m pip install -c constraints.txt -r requirements.txt",
        "pip --root-user-action ignore install -r requirements.txt",
        "pip install -Ur requirements.txt",
        "pip install -e .",
        "pip install -e '.[dev,test]'",
        'pip install ".[preview,dev]"',
        "pip install ./backend",
        "pip install --group lint",
        "pip install --require-hashes -r requirements.lock",
        "poetry install",
        "poetry install --no-root --with dev",
        "poetry --directory backend install",
        "pipenv install --dev",
        "pipenv --python 3.14 install",
        "pipenv sync --system",
        "if [ -f requirements.txt ]; then pip install -r requirements.txt; fi",
        "pip install -r ${{ inputs.requirements }} 2>&1 | tee install.log",
        "|\n          pip install -r requirements.txt && cat <<'EOF' >> \"$GITHUB_STEP_SUMMARY\"\n          done\n          EOF",
    )
    for install_cmd in commands:
        with subtests.test(install_cmd):
            source = (
                "on: push\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/checkout@v4\n"
                "      - uses: actions/setup-python@v5\n"
                "        with:\n"
                "          python-version: '3.14'\n"
                f"      - run: {install_cmd}\n"
            )
            [finding] = _RULE.check(_WORKFLOW, source)
            assert finding.code == "SARJ367"
            assert finding.line == 7


def test_reports_composite_action_without_cache() -> None:
    source = (
        "name: Test Python\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - uses: actions/setup-python@v5\n"
        "      with:\n"
        "        python-version: '3.14'\n"
        "    - shell: bash\n"
        "      run: poetry install\n"
    )
    [finding] = _RULE.check(_ACTION, source)
    assert finding.code == "SARJ367"
    assert finding.line == 5


def test_reports_unrelated_actions_cache_step() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/cache@v4\n"
        "        with:\n"
        "          path: .git\n"
        "          key: git-history\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "      - uses: actions/cache/restore@v4\n"
        "        with:\n"
        "          path: ${{ runner.temp }}/standards-results\n"
        "          key: results\n"
        "      - run: pip install -r requirements.txt\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 10


def test_reports_cache_mismatch_between_setup_python_and_install() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "          cache: poetry\n"
        "      - run: pip install -r requirements.txt\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_reports_cache_restored_after_install_and_deduplicates_per_setup() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "      - run: pip install -r requirements.txt\n"
        "      - run: pip install -r requirements-dev.txt\n"
        "      - uses: actions/cache@v4\n"
        "        with:\n"
        "          path: ~/.cache/pip\n"
        "          key: pip-late\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_accepts_cached_setup_python(subtests: pytest.Subtests) -> None:
    cases = (
        ("pip", "          python-version: '3.14'\n          cache: pip\n", "pip install -r requirements.txt"),
        ("poetry", "          python-version: '3.14'\n          cache: poetry\n", "poetry install"),
        ("pipenv", "          python-version: '3.14'\n          cache: pipenv\n", "pipenv install"),
        ("expression", "          python-version: '3.14'\n          cache: ${{ matrix.pm }}\n", "poetry install"),
    )
    for label, setup_with, install_cmd in cases:
        with subtests.test(label):
            source = (
                "on: push\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-python@v5\n"
                "        with:\n"
                f"{setup_with}"
                f"      - run: {install_cmd}\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_explicit_python_cache_action_before_install(subtests: pytest.Subtests) -> None:
    paths = (
        "~/.cache/pip",
        "~/.cache/pypoetry",
        ".venv",
        "${{ steps.pip-dir.outputs.cache_dir }}",
        "${{ inputs.cache-path }}",
    )
    for cache_path in paths:
        with subtests.test(cache_path):
            source = (
                "on: push\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-python@v5\n"
                "        with:\n"
                "          python-version: '3.14'\n"
                "      - uses: actions/cache@v4\n"
                "        with:\n"
                f"          path: {cache_path}\n"
                "          key: pip-${{ hashFiles('requirements.txt') }}\n"
                "      - run: pip install -r requirements.txt\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_primary_cached_pm_with_secondary_install() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "          cache: poetry\n"
        "      - run: poetry install\n"
        "      - run: pip install -r docs/requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_second_setup_python_with_cache_before_install() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "      - run: python scripts/check.py\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "          cache: pip\n"
        "      - run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_ignores_adhoc_uv_offline_and_no_cache_commands(subtests: pytest.Subtests) -> None:
    commands = (
        "python -m pip install --upgrade pip",
        "pip install build==1.6.1 twine==7.0.0 typer==0.27.3",
        "pip install --force-reinstall dist/*.whl",
        "pip install ./dist/pkg-1.0.0-py3-none-any.whl",
        "pip install --log-file ./pip.log ruff",
        "python -c '-m' pip install -r requirements.txt",
        "python - -m pip install -r requirements.txt",
        "pip install --no-cache-dir -r requirements.txt",
        "PIP_NO_CACHE_DIR=1 pip install -r requirements.txt",
        "pip install --no-index --find-links wheelhouse -r requirements.txt",
        "pip install --dry-run -r requirements.txt",
        "pip install --help",
        "pip list",
        "uv pip install -r requirements.txt",
        "uv sync --locked",
        "poetry install --only-root",
        "poetry install --no-cache",
        "poetry run pytest",
        "pipenv run pytest",
        'echo "pip install -r requirements.txt"',
        "# pip install -r requirements.txt",
        "|\n          cat <<'EOF'\n          pip install -r requirements.txt\n          EOF",
    )
    for run_block in commands:
        with subtests.test(run_block):
            source = (
                "on: push\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-python@v5\n"
                "        with:\n"
                "          python-version: '3.14'\n"
                f"      - run: {run_block}\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_pip_no_cache_dir_env_scope_and_overrides() -> None:
    workflow_disabled = (
        "on: push\n"
        "env:\n"
        "  PIP_NO_CACHE_DIR: '1'\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "      - run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, workflow_disabled) == []

    job_disabled = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    env:\n"
        "      PIP_NO_CACHE_DIR: 'true'\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, job_disabled) == []

    step_disabled = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - env:\n"
        "          PIP_NO_CACHE_DIR: '1'\n"
        "        run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, step_disabled) == []

    step_overrides_workflow = (
        "on: push\n"
        "env:\n"
        "  PIP_NO_CACHE_DIR: '1'\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - env:\n"
        "          PIP_NO_CACHE_DIR: '0'\n"
        "        run: pip install -r requirements.txt\n"
    )
    [finding] = _RULE.check(_WORKFLOW, step_overrides_workflow)
    assert finding.line == 8

    inline_overrides_workflow = (
        "on: push\n"
        "env:\n"
        "  PIP_NO_CACHE_DIR: '1'\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - run: PIP_NO_CACHE_DIR=0 pip install -r requirements.txt\n"
    )
    [finding] = _RULE.check(_WORKFLOW, inline_overrides_workflow)
    assert finding.line == 8


def test_reports_null_empty_and_boolean_cache_inputs(subtests: pytest.Subtests) -> None:
    for raw_cache in ("", "null", '""', "false", "true"):
        with subtests.test(raw_cache or "<empty>"):
            source = (
                "on: push\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-python@v5\n"
                "        with:\n"
                "          python-version: '3.14'\n"
                f"          cache: {raw_cache}\n"
                "      - run: pip install -r requirements.txt\n"
            )
            [finding] = _RULE.check(_WORKFLOW, source)
            assert finding.line == 6


def test_reports_first_uncached_setup_when_second_setup_is_cached() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.12'\n"
        "      - run: pip install -r requirements.txt\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "          cache: pip\n"
        "      - run: pip install -r requirements.txt\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_accepts_local_python_cache_action_and_omitted_cache_path() -> None:
    local_action = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - uses: ./.github/actions/python-cache\n"
        "      - run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, local_action) == []

    setup_before_checkout_cached = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - uses: actions/checkout@v4\n"
        "      - uses: actions/cache@v4\n"
        "        with:\n"
        "          path: ~/.cache/pip\n"
        "          key: pip-${{ hashFiles('requirements.txt') }}\n"
        "      - run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, setup_before_checkout_cached) == []


def test_ignores_disabled_steps_unrelated_files_and_malformed_yaml() -> None:
    disabled = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "      - if: false\n"
        "        run: pip install -r requirements.txt\n"
    )
    assert _RULE.check(_WORKFLOW, disabled) == []
    assert (
        _RULE.check(
            Path("config/ci.yml"),
            "jobs:\n  a:\n    steps:\n      - uses: actions/setup-python@v5\n      - run: pip install -r req.txt\n",
        )
        == []
    )
    assert _RULE.check(_WORKFLOW, "jobs: [\n  uses: actions/setup-python@v5\n") == []


def test_only_reports_uncached_job_when_sibling_job_is_cached() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  cached:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "          cache: pip\n"
        "      - run: pip install -r requirements.txt\n"
        "  uncached:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        "          python-version: '3.14'\n"
        "      - run: pip install -r requirements.txt\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 14
