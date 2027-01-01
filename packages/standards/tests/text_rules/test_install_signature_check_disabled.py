from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.install_signature_check_disabled import InstallSignatureCheckDisabled
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_DOWNLOAD = "wget --no-check-certificate https://example.com/tool"
_VARIABLE = 'wget --no-check-certificate "${TOOLS}/tool"'
_WORKFLOW = ".github/workflows/ci.yml"
_STEP = "jobs:\n  build:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: |\n          set -eu\n          "


def _lines(source: str, name: str = "install.sh") -> list[int]:
    return [finding.line for finding in InstallSignatureCheckDisabled().check(Path(name), source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:install-signature-check-disabled"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_unverified_downloads(subtests: pytest.Subtests) -> None:
    for source in (
        _DOWNLOAD,
        'wget --no-check-certificate -qO- "https://example.com:8443/install.sh" | sh',
        "sudo /usr/bin/wget --no-check-certificate -O tool https://example.com/$version/tool",
        "$sudo wget --no-check-certificate https://example.com",
        f"{_DOWNLOAD} # TODO: add a sha256sum check",
        f"{_DOWNLOAD}; git rev-parse --verify HEAD; echo sha256sum; command -v sha256sum",
        f"{_DOWNLOAD} >/dev/null",
        f"{_DOWNLOAD} -o /dev/null",
        f"{_DOWNLOAD} -O- 2>/dev/null",
        f"{_DOWNLOAD} -O- >page",
        f"{_DOWNLOAD} -O-; true >/dev/null",
        f"bash -c '{_DOWNLOAD}'",
        "export TOOLS=https://example.com; bash -c 'wget --no-check-certificate $TOOLS/tool'",
    ):
        with subtests.test(source=source):
            assert _lines(f"set -eu\n{source}\n") == [2]


def test_accepts_verified_or_local_downloads(subtests: pytest.Subtests) -> None:
    for source in (
        "wget -O tool https://example.com/tool # not --no-check-certificate",
        "wget --no-check-certificate --spider https://example.com/health",
        "wget --no-check-certificate -qO/dev/null https://example.com/health",
        "wget --no-check-certificate https://localhost:8443/tool",
        "wget --no-check-certificate https://127.0.0.1/tool",
        "wget --no-check-certificate https://registry/tool",
        "wget --no-check-certificate https://files.svc/tool",
        "wget --no-check-certificate https://files.example.internal/tool",
        'wget --no-check-certificate "$url"',
        "TOOLS=https://example.com\nwget --no-check-certificate $TOOLS.internal/tool",
        f"{_DOWNLOAD}\necho '$digest  tool' | sha256sum --check",
        f"{_DOWNLOAD}\ngpg --verify tool.sig tool",
        f"{_DOWNLOAD}\nsudo gpg2 --batch --verify tool.sig tool",
        f'{_DOWNLOAD}\n[ "$(/usr/bin/openssl sha256 tool)" = "$digest" ]',
        f"{_DOWNLOAD}\nopenssl dgst -sha256 tool",
        f"{_DOWNLOAD}\nslsa-verifier verify-artifact tool",
        f"{_DOWNLOAD}\ngh attestation verify tool --owner example",
        f"{_DOWNLOAD}\npython3 -c 'import hashlib'",
        f"{_DOWNLOAD}\npython3 - <<'EOF'\nimport hashlib\nEOF",
        f"{_DOWNLOAD} -qO- >/dev/null 2>&1",
        f"{_DOWNLOAD} -q -O - &>/dev/null",
        f"{_DOWNLOAD} --output-document=- 1>/dev/null",
        f"echo '{_DOWNLOAD}'",
        f"cat <<'EOF'\n{_DOWNLOAD}\nEOF",
        f"{_DOWNLOAD} 'unclosed",
        'bash "$script" --no-check-certificate',
        "command --no-check-certificate https://example.com/tool",
        "$tool # not wget --no-check-certificate",
    ):
        with subtests.test(source=source):
            assert _lines(source) == []


def test_follows_variables_that_only_hold_public_urls(subtests: pytest.Subtests) -> None:
    for assignments, expected in (
        ("TOOLS=https://example.com", [2]),
        ("export A=1 TOOLS='https://example.com';", [2]),
        ("TOOLS=https://a.example.com TOOLS=https://b.example.com", [2]),
        ("TOOLS=https://example.com TOOLS=https://localhost", []),
        ("TOOLS=https://localhost TOOLS=https://example.com", []),
        ('TOOLS=https://example.com TOOLS="$1"', []),
        ("./configure --TOOLS=https://example.com", []),
        ("TOOLS=https://tools.example.internal", []),
        ("OTHER_TOOLS=https://example.com", []),
    ):
        with subtests.test(assignments=assignments):
            assert _lines(f"{assignments}\n{_VARIABLE}\n") == expected


def test_reports_unsigned_packages(subtests: pytest.Subtests) -> None:
    for source in (
        "DEBIAN_FRONTEND=noninteractive apt-get install -y --allow-unauthenticated curl",
        "apt -o Acquire::Retries=3 --allow-unauthenticated install curl",
        "apt-get reinstall --allow-unauthenticated curl",
        "apt-get download --allow-unauthenticated curl",
        "apt-get build-dep --allow-unauthenticated curl",
        "apt-get dist-upgrade --allow-unauthenticated",
        "mv agent.deb /tmp/\napt-get install -y --allow-unauthenticated curl",
        "dpkg -i agent.deb\n/usr/bin/agent\napt-get install -y --allow-unauthenticated curl",
        "yum --nogpgcheck -y --enablerepo elrepo-kernel install kernel-ml",
        "yum install --nogpgcheck https://example.com/agent.rpm",
        "microdnf update --nogpgcheck",
        "dnf install --no-gpgchecks agent-$version",
        "apk add --allow-untrusted --repository http://$mirror/alpine agent",
        "apk add --allow-untrusted -X ./packages -X https://example.com/alpine agent",
        "apk add --allow-untrusted --repository=./packages https://example.com/agent.apk",
        "apk -U --allow-untrusted add bash /root/agent.apk",
        "apk upgrade --allow-untrusted",
        "apk upgrade --allow-untrusted # baseurl=file:///packages",
        "dnf install --nogpgcheck --repofrompath=tools,https://example.com/rpm agent",
        "apk add --allow-untrusted -tbuild agent",
        "apt-get install --allow-unauthenticated --assume-no curl",
        "apt-get install --allow-unauthenticated curl\nsha256sum --check digests",
    ):
        with subtests.test(source=source):
            assert _lines(source) == [1]


def test_accepts_signed_or_local_packages(subtests: pytest.Subtests) -> None:
    for source in (
        "apt-get install -y curl # not --allow-unauthenticated",
        "apt-get update --allow-unauthenticated",
        "apt-get remove --allow-unauthenticated curl",
        "apt-get install --allow-unauthenticated ./agent.deb",
        "apt-get install --allow-unauthenticated -t trixie-backports ./agent.deb",
        "apk add --allow-untrusted ./agent.apk",
        "apk add --allow-untrusted agent-$version.apk",
        'apk add --allow-untrusted "$package"',
        "apk add --allow-untrusted -t .build /tmp/*.apk",
        "apk add --allow-untrusted -Ut build agent.apk",
        "apk add --allow-untrusted --virtual build agent.apk",
        "apk add --allow-untrusted -X ./packages agent",
        "apk add --allow-untrusted --repository=./packages agent",
        "apk add --allow-untrusted --repository http://localhost:8000 agent",
        "apk add --allow-untrusted --no-network agent",
        "apk add --allow-untrusted -X https://example.com/alpine ./agent.apk",
        "apk add --allow-untrusted packages/agent",
        "apk del --allow-untrusted agent",
        "yum remove --nogpgcheck https://example.com/agent.rpm",
        "yum localinstall --nogpgcheck agent.rpm",
        "yum install --nogpgcheck -c yum.conf agent.rpm",
        "gcloud run deploy api --allow-unauthenticated",
        "dnf install --nogpgcheck --repofrompath=local,/packages agent",
        "printf 'baseurl=file:///packages' >local.repo\nyum install --nogpgcheck agent",
        "echo 'deb [trusted=yes] file:/packages ./' >local.list\napt-get install --allow-unauthenticated agent",
    ):
        with subtests.test(source=source):
            assert _lines(source) == []


def test_reads_commands_in_build_files(subtests: pytest.Subtests) -> None:
    for name, source, expected in (
        ("Dockerfile", f"FROM debian\nRUN set -eu; \\\n  {_DOWNLOAD}\n", [2]),
        ("Dockerfile", f"FROM debian\nRUN {_DOWNLOAD} && {_DOWNLOAD}-data\n", [2]),
        ("Dockerfile", f"FROM debian\nRUN <<EOF\nset -eu\n{_DOWNLOAD}\nEOF\n", [4]),
        ("Dockerfile", f"FROM debian\nRUN <<EOF cat >notes\n{_DOWNLOAD}\nEOF\n", []),
        ("Dockerfile", f"FROM debian\nENV A=1 \\\n  TOOLS=https://example.com\nRUN {_VARIABLE}\n", [4]),
        ("Dockerfile", f"FROM debian\nHEALTHCHECK CMD {_DOWNLOAD} -qO- >/dev/null || exit 1\n", []),
        ("api.Dockerfile", f"FROM debian\nRUN {_DOWNLOAD}\nRUN sha256sum tool\n", [2]),
        ("Makefile", f"tool:\n\t{_DOWNLOAD}\n", [2]),
        (_WORKFLOW, f"{_STEP}{_DOWNLOAD}-${{{{ github.sha }}}}\n", [7]),
        (_WORKFLOW, f"{_STEP}apk add --allow-untrusted ${{{{ inputs.package }}}}\n", []),
        (_WORKFLOW, f"{_STEP}{_DOWNLOAD}\n        shell: pwsh\n", []),
        (_WORKFLOW, f"jobs: &jobs [*jobs]\n# {_DOWNLOAD}\n", []),
        (
            ".github/actions/setup/action.yml",
            f"runs:\n  using: composite\n  steps:\n    - run: {_DOWNLOAD}\n      shell: bash\n",
            [4],
        ),
        ("cloudbuild.yaml", f"steps:\n  - name: debian\n    script: {_DOWNLOAD}\n", []),
    ):
        with subtests.test(name=name, source=source):
            assert _lines(source, name) == expected


def test_names_the_option_and_the_fix(subtests: pytest.Subtests) -> None:
    for source, option, advice in (
        (_DOWNLOAD, "--no-check-certificate", "CA certificates instead."),
        ("yum install --nogpgcheck agent ./local.rpm", "--nogpgcheck", "local package file in its own command."),
    ):
        with subtests.test(source=source):
            (finding,) = InstallSignatureCheckDisabled().check(Path("install.sh"), source)
            assert finding.message.startswith(f"{option} ")
            assert finding.message.endswith(advice)
