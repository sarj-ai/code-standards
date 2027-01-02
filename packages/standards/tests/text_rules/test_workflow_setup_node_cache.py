from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_setup_node_cache import WorkflowSetupNodeCache
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_ACTION = Path(".github/actions/build/action.yml")
_RULE = WorkflowSetupNodeCache()


def test_documented_examples_verify() -> None:
    rule = selected(RuleSelector.parse("text:workflow-setup-node-cache"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_uncached_setup_node_before_install(subtests: pytest.Subtests) -> None:
    commands = (
        "npm ci",
        "npm ci --ignore-scripts --no-audit --no-fund",
        "npm --prefix frontend ci",
        "npm install",
        "npm i --no-audit",
        "yarn install --immutable --mode=skip-build",
        "corepack yarn@4.19.0 --cwd typescript install --immutable",
        "yarn --frozen-lockfile",
        "pnpm install --frozen-lockfile --ignore-scripts",
        "pnpm install --filter @app/web --frozen-lockfile",
        "CI=true pnpm i",
        "if [ -f package.json ]; then npm ci; fi",
        "npm --prefix ${{ inputs.dir }} ci",
        "pnpm --dir ${DIR} install --frozen-lockfile",
        "yarn --cwd ${{ inputs.dir }} install --immutable",
        "pnpm -f install",
        "yarn install --immutable 2>&1",
        "pnpm install --frozen-lockfile 2>&1 | tee install.log",
        "npm install > install.log",
        "|\n          npm ci && cat <<'EOF' >> \"$GITHUB_STEP_SUMMARY\"\n          done\n          EOF",
    )
    for install_cmd in commands:
        with subtests.test(install_cmd):
            source = (
                "on: push\n"
                "jobs:\n"
                "  build:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/checkout@v4\n"
                "      - uses: actions/setup-node@v4\n"
                "        with:\n"
                "          node-version: 24\n"
                f"      - run: {install_cmd}\n"
            )
            [finding] = _RULE.check(_WORKFLOW, source)
            assert finding.code == "SARJ361"
            assert finding.line == 7


def test_reports_explicitly_disabled_package_manager_cache() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v7\n"
        "        with:\n"
        "          node-version-file: .node-version\n"
        "          package-manager-cache: false\n"
        "      - run: npm ci --ignore-scripts\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.code == "SARJ361"
    assert finding.line == 6


def test_reports_composite_action_without_cache() -> None:
    source = (
        "name: Build web\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - uses: actions/setup-node@v4\n"
        "      with:\n"
        "        node-version: 24\n"
        "    - shell: bash\n"
        "      run: yarn install --immutable\n"
    )
    [finding] = _RULE.check(_ACTION, source)
    assert finding.code == "SARJ361"
    assert finding.line == 5


def test_reports_unrelated_actions_cache_step() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/cache@v4\n"
        "        with:\n"
        "          path: .git\n"
        "          key: git-history\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "      - uses: actions/cache/restore@v4\n"
        "        with:\n"
        "          path: ${{ runner.temp }}/standards-results\n"
        "          key: results\n"
        "      - run: npm ci\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 10


def test_reports_cache_mismatch_between_setup_node_and_install() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "          cache: npm\n"
        "      - run: yarn install --immutable\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_reports_package_manager_cache_true_with_yarn() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v7\n"
        "        with:\n"
        "          node-version: 24\n"
        "          package-manager-cache: true\n"
        "      - run: yarn install --immutable\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_reports_cache_restored_after_install_and_deduplicates_per_setup() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "      - run: npm ci\n"
        "      - run: npm ci --prefix docs\n"
        "      - uses: actions/cache@v4\n"
        "        with:\n"
        "          path: ~/.npm\n"
        "          key: npm-late\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 6


def test_accepts_cached_setup_node(subtests: pytest.Subtests) -> None:
    cases = (
        ("npm", "          node-version: 24\n          cache: npm\n", "npm ci"),
        ("yarn", "          node-version: 24\n          cache: yarn\n", "yarn install --immutable"),
        ("pnpm", "          node-version: 24\n          cache: pnpm\n", "pnpm install --frozen-lockfile"),
        ("expression", "          node-version: 24\n          cache: ${{ matrix.pm }}\n", "pnpm install"),
        ("package-manager-cache", "          node-version: 24\n          package-manager-cache: true\n", "npm ci"),
    )
    for label, setup_with, install_cmd in cases:
        with subtests.test(label):
            source = (
                "on: push\n"
                "jobs:\n"
                "  build:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-node@v4\n"
                "        with:\n"
                f"{setup_with}"
                f"      - run: {install_cmd}\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_explicit_js_cache_action_before_install(subtests: pytest.Subtests) -> None:
    paths = (
        "~/.npm",
        ".yarn/cache",
        "node_modules",
        "${{ steps.pnpm-store.outputs.pnpm_cache_dir }}",
        "${{ inputs.cache-path }}",
    )
    for cache_path in paths:
        with subtests.test(cache_path):
            source = (
                "on: push\n"
                "jobs:\n"
                "  build:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-node@v4\n"
                "        with:\n"
                "          node-version: 24\n"
                "      - uses: actions/cache@v4\n"
                "        with:\n"
                f"          path: {cache_path}\n"
                "          key: deps-${{ hashFiles('yarn.lock') }}\n"
                "      - run: yarn install --immutable\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_primary_cached_pm_with_secondary_example_install() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  check:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: pnpm/action-setup@v4\n"
        "      - uses: actions/setup-node@v6\n"
        "        with:\n"
        "          node-version: 22\n"
        "          cache: pnpm\n"
        "      - run: pnpm install --frozen-lockfile\n"
        "      - working-directory: example/consumer-test\n"
        "        run: npm ci\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_second_setup_node_with_cache_before_install() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  deploy:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "      - run: node scripts/check.mjs\n"
        "      - uses: pnpm/action-setup@v4\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "          cache: pnpm\n"
        "      - run: pnpm install --frozen-lockfile\n"
    )
    assert _RULE.check(_WORKFLOW, source) == []


def test_ignores_non_lockfile_and_offline_commands(subtests: pytest.Subtests) -> None:
    commands = (
        "npm install --global npm@12.2.3 --ignore-scripts",
        "npm i -g corepack@0.37.0",
        "npm install --save-dev typescript@7.1.2",
        "npm run build",
        "yarn workspace app build",
        "pnpm test",
        "bun install --frozen-lockfile",
        "npm ci --offline",
        "yarn install --offline",
        "pnpm install --offline",
        "npm install --prefer-online",
        "npm install --dry-run",
        "npm install --package-lock-only",
        "npm ci --help",
        "npm install --registry=${{ vars.REG }} --offline",
        "npm install --registry=${REG} typescript@7.1.2",
        "npm install --prefix=${PREFIX} --global typescript",
        "npm ci --cache=$(mktemp -d) --offline",
        "pnpm install -f typescript",
        "pnpm install -f --offline",
        'echo "run npm ci"',
        "# npm ci",
        "|\n          cat <<'EOF'\n          npm ci\n          EOF",
        "|\n          cat <<'EOF'\n          trailing \\\n          EOF\n          echo done",
    )
    for run_block in commands:
        with subtests.test(run_block):
            source = (
                "on: push\n"
                "jobs:\n"
                "  build:\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - uses: actions/setup-node@v4\n"
                "        with:\n"
                "          node-version: 24\n"
                f"      - run: {run_block}\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_ignores_disabled_steps_unrelated_files_and_malformed_yaml() -> None:
    disabled = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v4\n"
        "      - if: false\n"
        "        run: npm ci\n"
    )
    assert _RULE.check(_WORKFLOW, disabled) == []
    assert (
        _RULE.check(
            Path("config/ci.yml"), "jobs:\n  a:\n    steps:\n      - uses: actions/setup-node@v4\n      - run: npm ci\n"
        )
        == []
    )
    assert _RULE.check(_WORKFLOW, "jobs: [\n  uses: actions/setup-node@v4\n") == []


def test_only_reports_uncached_job_when_sibling_job_is_cached() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  cached:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "          cache: npm\n"
        "      - run: npm ci\n"
        "  uncached:\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v4\n"
        "        with:\n"
        "          node-version: 24\n"
        "      - run: npm ci\n"
    )
    [finding] = _RULE.check(_WORKFLOW, source)
    assert finding.line == 14
