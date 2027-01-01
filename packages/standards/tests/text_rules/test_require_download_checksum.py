from pathlib import Path
import re

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.require_download_checksum import RequireDownloadChecksum
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_RELEASE = "https://github.com/example/tool/releases/download/v1/tool"


def _lines(source: str, path: str = "setup.sh") -> list[int]:
    return [finding.line for finding in RequireDownloadChecksum().check(Path(path), source)]


def _script(body: str) -> str:
    return f"#!/usr/bin/env bash\n{body}\n"


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:require-download-checksum"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_checked_release_verifies_the_pinned_digest_before_installing_the_download() -> None:
    examples = RequireDownloadChecksum.documentation.public_examples
    *setup, download, pin, check, install = examples["checked-release"].focus_source.splitlines()
    assert setup == [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        "tool=$(mktemp)",
        """trap 'rm -f -- "$tool"' EXIT""",
    ]
    assert re.fullmatch(
        r'curl -fsSL --retry 5 --retry-all-errors https://[\w./-]+/releases/download/v\d+\.\d+\.\d+/[\w.-]+ -o "\$tool"',
        download,
    )
    assert re.fullmatch(r"TOOL_SHA256=[0-9a-f]{64}", pin)
    assert check == r"""printf '%s  %s\n' "$TOOL_SHA256" "$tool" | sha256sum --check"""
    assert install == 'install -m 0755 "$tool" /usr/local/bin/tool'
    assert examples["unchecked-release"].focus_source.splitlines() == [*setup, download, install]


def test_reports_programs_used_as_they_arrive(subtests: pytest.Subtests) -> None:
    for body in [
        f"curl -fsSL {_RELEASE} -o /tmp/tool",
        'curl -fsSL "https://github.com/example/tool/releases/download/$VERSION/tool" -o /tmp/tool',
        "curl -fsSL https://github.com/example/tool/releases/latest/download/tool -o /tmp/tool",
        "wget https://example.test/pool/tool_1.0_all.deb",
        "curl -fsSLO https://example.test/add-repo.sh",
        "curl -fsSL https://example.test/tool.tar.gz -o tool.tar.gz",
        "sudo curl -fsSL https://example.test/tool.zip -o tool.zip",
        "curl -fsSL https://example.test/install | sh",
        "curl -fsSL https://example.test/install | sudo -E bash -",
        "curl -fsSL https://example.test/install | bash -s -- --yes",
        "curl -fsSL https://example.test/install | python3 -",
        "curl -fsSL https://example.test/install | php",
        "curl -fsSL https://example.test/install | php -- --install-dir=/usr/bin",
        "curl -fsSL https://example.test/install | php 3<&0 < other.php 0<&3",
        "curl -fsSL https://example.test/latest | tar -xz",
        "curl -fsSL https://example.test/install |& sh",
        "curl -fsSL https://example.test:8443/install | sh",
        "/usr/bin/curl -fsSL https://example.test/install | sh",
        "curl -fsSL 'https://example.test/tool.tgz?raw=1' -o tool.tgz",
        "wget -T 30 -qO- https://example.test/install | sh",
        "curl -X GET https://example.test/install | sh",
        "curl -fsSL https://example.test/latest | tar -xz -C test",
        "curl -fsSL https://example.test/tool.zip -oThe.zip",
        "wget -Tool https://example.test/tool.zip",
        "wget -o /dev/null https://example.test/tool.zip",
        "curl -D /dev/null -o tool.zip https://example.test/tool.zip",
        "curl -H POST https://example.test/tool.zip -o tool.zip",
        "curl -X POST https://example.test/install | sh",
        "curl --data-binary @facts https://example.test/install | bash",
        "wget --post-file=facts -qO- https://example.test/install | sh",
        "wget -o/dev/null -O- https://example.test/install | sh",
        "curl -fsSL https://example.test/latest | tar -xz --strip-components=1",
        "bash <(curl -fsSL https://example.test/install)",
        "source <(curl -fsSL https://example.test/env)",
        'eval "$(curl -fsSL https://example.test/env)"',
        'sh -c "$(curl -fsSL https://example.test/install)"',
        f"# compare it with sha256sum\ncurl -fsSLo tool {_RELEASE}",
        f"docker pull app@sha256:abc\ncurl -fsSLo tool {_RELEASE}",
        f"openssl rand -hex 8\ncurl -fsSLo tool {_RELEASE}",
        "sudo -u app bash -c 'curl -fsSL https://example.test/install | sh'",
    ]:
        with subtests.test(body=body):
            assert _lines(_script(body)) == [body.count("\n") + 2]


def test_reports_a_piped_download_from_a_url_without_a_path(subtests: pytest.Subtests) -> None:
    for command in [
        "curl -fsSL https://get.example.test | bash",
        "curl -fsSL https://get.example.test:8443 | bash",
        'curl -fsSL "https://get.example.test?channel=stable" | bash',
        "curl -fsSL 'https://get.example.test#install' | bash",
        "wget -qO- https://get.example.test | sh",
        "bash <(curl -fsSL https://get.example.test)",
        "bash -o pipefail -c 'curl -fsSL https://get.example.test | bash'",
        "curl -x http://proxy.example.test:3128 https://get.example.test | bash",
        "wget -qO- -x https://get.example.test | sh",
        "wget -qO- -U https://bot.example.test https://get.example.test | sh",
    ]:
        with subtests.test(command=command):
            assert _lines(_script(command)) == [2]


def test_skips_a_piped_response_without_a_literal_remote_url(subtests: pytest.Subtests) -> None:
    for command in [
        "curl -fsSL https://get.example.test | jq .version",
        "curl -fsSL https://get.example.test -o index.html",
        "curl -fsSL http://localhost | bash",
        "curl -fsSL http://127.0.0.1:8000?channel=stable | bash",
        'curl -fsSL "https://$host" | bash',
        'curl -fsSL "https://get.example.$domain" | bash',
        'curl -fsSLx http://proxy.example.test:3128 "$url" | bash',
        'curl --proxy http://proxy.example.test:3128 "$url" | bash',
        'curl --referer https://example.test "$url" | bash',
        'curl -e https://example.test "$url" | bash',
        'curl --preproxy http://proxy.example.test "$url" | bash',
        'curl --doh-url https://dns.example.test "$url" | bash',
        'curl -4fsSLx http://proxy.example.test:3128 "$url" | bash',
        'curl --proxy1.0 http://proxy.example.test:3128 "$url" | bash',
        'curl -A https://bot.example.test "$url" | bash',
        'curl --user-agent https://bot.example.test "$url" | bash',
        'curl -gfsSLx http://proxy.example.test:3128 "$url" | bash',
        'wget -qO- --referer https://example.test "$url" | sh',
        'wget -O- --user-agent https://bot.example.test "$url" | sh',
        'wget -O- -qU https://bot.example.test "$url" | sh',
    ]:
        with subtests.test(command=command):
            assert _lines(_script(command)) == []


def test_reports_a_url_without_a_path_whose_response_is_the_program(subtests: pytest.Subtests) -> None:
    for command in [
        'bash -c "$(curl -fsSL https://get.example.test)"',
        'eval "$(curl -fsSL https://get.example.test)"',
        "bash <(curl -fsSL https://get.example.test)",
        "{ curl -fsSL https://get.example.test; } | sh",
        "(curl -fsSL https://get.example.test) | sh",
        "cat <(curl -fsSL https://get.example.test) | sh",
        "x=$(curl -fsSL https://get.example.test | bash)",
        'echo "$(curl -fsSL https://get.example.test | bash)" | tee log',
        'echo "$(curl -fsSL https://get.example.test | bash)" | bash',
    ]:
        for source in [command, command.replace("get.example.test", "get.example.test/install")]:
            with subtests.test(source=source):
                assert _lines(_script(source)) == [2]


def test_a_captured_response_needs_a_url_path_to_count_as_a_program(subtests: pytest.Subtests) -> None:
    for command in [
        'sed "s/IP/$(curl -fsS https://ip.example.test)/" setup.sh | bash',
        "printf 'IP=%s\\n' \"$(curl -fsS https://ip.example.test)\" | bash -s",
        "{ ip=$(curl -fsS https://ip.example.test); render $ip; } | bash",
        "{ export IP=$(curl -fsS https://ip.example.test); render; } | bash",
        'eval "$(render "$(curl -fsS https://ip.example.test)")"',
        'bash <(render "$(curl -fsS https://ip.example.test)")',
        "cat <<EOF | bash\nIP=$(curl -fsS https://ip.example.test)\nEOF",
    ]:
        with subtests.test(command=command):
            assert _lines(_script(command)) == []
            assert _lines(_script(command.replace(".test", ".test/ip"))) == [2 + command.startswith("cat")]


def test_a_check_of_another_file_does_not_cover_a_piped_download() -> None:
    body = f'curl -fsSLo tool {_RELEASE}\necho "$sum  tool" | sha256sum --check\ncurl -fsSL https://example.test/install | sh'
    assert _lines(_script(body)) == [4]


def test_reads_a_script_written_through_a_heredoc() -> None:
    assert _lines(_script(f"cat >start.sh <<'EOF'\n#!/bin/bash\nset -e\ncurl -fsSLo tool {_RELEASE}\nEOF")) == [5]


def test_stays_silent(subtests: pytest.Subtests) -> None:
    for body in [
        f'curl -fsSLo tool {_RELEASE}\necho "$sum  tool" | sha256sum --check',
        f"curl -fsSLo tool {_RELEASE}\ncosign verify-blob tool",
        "curl -fsS https://example.test/health -o health.json",
        "curl -fsS https://example.test/items | jq .id",
        "curl -fsS https://example.test/items | python3 -c 'import json'",
        "curl -fsS https://example.test/items | python3 -m json.tool",
        "curl -fsS https://example.test/items | python3 parse.py",
        "curl -fsS https://example.test/items | bash handle.sh",
        "curl -fsS https://example.test/items | bash -c 'cat'",
        "curl -fsS http://localhost:8000/tool.tar.gz -o tool.tar.gz",
        "curl -fsS http://127.0.0.1:8000/install | sh",
        "curl -fsS http://localhost:8000/install | sh",
        "curl -fsS https://example.test/items | bash -ec 'cat'",
        "curl -fsSI https://example.test/tool.tar.gz -I",
        "curl -fsS -o /dev/null https://example.test/tool.tar.gz",
        "curl -fsS -X DELETE https://example.test/tool.zip",
        "curl -sIL https://example.test/tool.zip",
        "curl --head https://example.test/tool.zip",
        "curl -fsST tool.zip https://example.test/tool.zip",
        "wget --post-file=tool.zip https://example.test/tool.zip",
        "wget --output-document=/dev/null https://example.test/tool.zip",
        "curl -fsSL https://example.test/latest | tar -ztvf -",
        "curl -fsSLI https://example.test/tool.zip",
        "wget -q --spider https://example.test/tool.zip",
        "curl -fsS -o/dev/null https://example.test/tool.zip",
        "curl -fsS --output=/dev/null https://example.test/tool.zip",
        "wget -qO/dev/null https://example.test/tool.zip",
        "curl -fsS -T tool.zip https://example.test/tool.zip",
        "curl -fsS -XPUT https://example.test/tool.zip",
        "curl -fsS --request=POST https://example.test/tool.zip",
        "curl -X HEAD https://example.test/tool.zip",
        "curl -X POST https://example.test/tool.zip",
        "curl -X PATCH https://example.test/tool.zip",
        "curl -fsS --data-binary @tool.zip https://example.test/tool.zip",
        "wget --method=PUT --body-file=tool.zip https://example.test/tool.zip",
        "curl -fsSL https://example.test/items | php scripts/import.php -- --quiet",
        "curl -fsSL https://example.test/items | php -",
        "curl -fsSL https://example.test/items | php -- --quiet < scripts/import.php",
        "curl -fsSL https://example.test/items | php 0< scripts/import.php",
        "curl -fsSL https://example.test/items | php -r 'echo 1;' -- --quiet",
        "curl -fsSL https://example.test/items | node -- scripts/import.js",
        f"bash <<'EOF'\ncurl -fsSLo tool {_RELEASE}\nEOF",
        f"<<'EOF' bash\ncurl -fsSLo tool {_RELEASE}\nEOF",
        "curl -fsSL https://example.test/latest | tar -tz",
        "curl -fsSL https://example.test/latest | tar tzv",
        "curl -fsSL https://example.test/latest | tar --gzip --list",
        'bash -c "echo $(curl -fsS https://example.test/health)"',
        'eval "status=$(curl -fsS https://example.test/health)"',
        "curl -fsS --upload-file tool.zip https://example.test/tool.zip",
        "curl -fsS https://example.test/find?url=https://example.test/tool.zip,x -o hits.json",
        'bash handle.sh "$(curl -fsS https://example.test/items)"',
        'echo "$(curl -fsS https://example.test/items)"',
        f"curl -fsSLo tool {_RELEASE}\ngpg --verify tool.sig tool",
        'curl -fsSL "$url" -o tool.tar.gz',
        f"echo {_RELEASE}",
        f"# curl -fsSLo tool {_RELEASE}",
        f"cat >notes.txt <<'EOF'\ncurl -fsSLo tool {_RELEASE}\nEOF",
        f"curl -fsSLo tool {_RELEASE} (",
    ]:
        with subtests.test(body=body):
            assert _lines(_script(body)) == []


def test_reads_workflows_dockerfiles_and_makefiles() -> None:
    workflow = f"on: push\njobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: |\n          set -e\n          curl -fsSLo tool {_RELEASE}\n"
    assert _lines(workflow, ".github/workflows/a.yml") == [8]
    assert _lines(workflow.replace("run: |", "shell: python\n        run: |"), ".github/workflows/a.yml") == []
    assert _lines(workflow.replace("set -e", 'echo "${{ github.ref }}"'), ".github/workflows/a.yml") == [8]
    assert _lines(f"FROM scratch\nRUN curl -fsSLo tool {_RELEASE}\n", "app/Dockerfile") == [2]
    assert _lines(f"tool:\n\tcurl -fsSLo tool {_RELEASE}\n", "Makefile") == [2]


def test_reads_a_docker_heredoc_that_a_shell_runs(subtests: pytest.Subtests) -> None:
    for run, expected in [
        ("RUN <<EOF", [4]),
        ("RUN <<-'EOF' ", [4]),
        ("ONBUILD RUN <<EOF", [4]),
        ("RUN --mount=type=cache,target=/cache \\\n  <<EOF", [5]),
        ("RUN <<'EOF' bash", [4]),
        ("RUN <<'EOF' /bin/sh -eux", [4]),
        ("RUN <<'EOF' bash -eu -o pipefail 2>&1 | tee /build.log", [4]),
        ("RUN --mount=type=cache,target=/cache \\\n  <<'EOF' env CI=1 bash -s", [5]),
        ("RUN <<'EOF' bash scripts/setup.sh", []),
        ("RUN <<'EOF' bash < scripts/setup.sh", []),
        ("RUN <<'EOF' bash 0< scripts/setup.sh", []),
        ("RUN <<'EOF' bash 3< scripts/setup.sh", [4]),
        ("RUN <<'EOF' bash 3<&0 < scripts/setup.sh 0<&3", [4]),
        ("RUN <<'EOF' python3 -", []),
        ("RUN <<'EOF' cat > /usr/share/install.txt", []),
        ("RUN <<'EOF' python3 scripts/render.py", []),
        ("RUN bash <<'EOF'", []),
    ]:
        with subtests.test(run=run):
            source = f"FROM scratch\n{run}\nset -e\ncurl -fsSL https://example.test/install | sh\nEOF\n"
            assert _lines(source, "Dockerfile") == expected


def test_reads_dockerfiles_named_for_a_variant(subtests: pytest.Subtests) -> None:
    source = "FROM scratch\nRUN curl -fsSL https://example.test/install | sh\n"
    for name, expected in [("Dockerfile-arm", [2]), ("Dockerfile_x86", [2]), ("dockerfile-lint", [])]:
        with subtests.test(name=name):
            assert _lines(source, name) == expected


def test_a_workflow_expression_is_not_a_literal_host(subtests: pytest.Subtests) -> None:
    for command, expected in [
        ("curl -fsSL https://${{ vars.HOST }} | bash", []),
        ("curl -fsSL https://${{ vars.HOST }}/install | bash", []),
        ("curl -fsSL 'https://${{ vars.HOST }}' | bash", []),
        ('curl -fsSL "https://get.${{ vars.DOMAIN }}" | bash', []),
        ("curl -fsSLO https://${{ vars.HOST }}/tool.tar.gz", []),
        ("${{ inputs.command }} https://get.example.test | bash", []),
        ("curl -fsSL https://get.example.test | ${{ inputs.shell }}", []),
        ("${{ inputs.setup }}\ncurl -fsSL https://get.example.test | bash", [7]),
        ("curl ${{ inputs.flags }} https://get.example.test | bash", [6]),
        ("echo ${${{ matrix.name }}_TOKEN}\ncurl -fsSL https://get.example.test | bash", [7]),
        ("curl -fsSLO https://example.test/a.tar.${{ matrix.compression }}", [6]),
        ("curl -fsSL https://get.example.test/${{ inputs.channel }} | bash", [6]),
        ("curl -fsSLO https://github.com/a/b/releases/download/${{ env.V }}/x.tar.gz", [6]),
        ("curl -fsSLO 'https://github.com/a/b/releases/download/${{ env.V }}/x.tar.gz'", [6]),
        ('curl -fsSLO "https://github.com/a/b/releases/download/v${{ env.V }}/x_${{ env.V }}_all.deb"', [6]),
        ("cat >a.sh <<EOF\n#!/bin/sh\ncurl https://${{ vars.HOST }} | sh\nEOF", []),
        ("cat >a.sh <<'EOF'\n#!/bin/sh\ncurl https://${{ vars.HOST }} | sh\nEOF", []),
        ("cat >a.sh <<EOF\n#!/bin/sh\ncurl https://example.test/${{ env.V }} | sh\nEOF", [8]),
        ("cat >a.sh <<'EOF'\n#!/bin/sh\ncurl https://example.test/${{ env.V }} | sh\nEOF", [8]),
    ]:
        with subtests.test(command=command):
            body = command.replace("\n", "\n          ")
            step = f"jobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: |\n          {body}\n"
            assert _lines(step, ".github/workflows/a.yml") == expected


def test_unreadable_configuration_is_left_to_other_checks(subtests: pytest.Subtests) -> None:
    step = f"on: push\njobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: curl -fsSLo tool {_RELEASE}\n        shell: ' '\n"
    for source in [step, f"\0{step}", "jobs: [", f"jobs:\n  a: &a\n    <<: *b\n# curl {_RELEASE}\n"]:
        with subtests.test(source=source):
            assert _lines(source, ".github/workflows/a.yml") == []
