from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.gcloud_secret_out_file import GcloudSecretOutFile
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_READ = "gcloud secrets versions access latest --secret=api-env"


def _lines(source: str, path: str = "pull.sh") -> list[int]:
    return [finding.line for finding in GcloudSecretOutFile().check(Path(path), source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:gcloud-secret-out-file"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "command",
    [
        f"{_READ} > .env",
        f"{_READ} >| .env",
        f"{_READ} &> .env",
        f"{_READ} 1> .env",
        f'{_READ} >"$target_dir/.env" 2>/dev/null',
        f"sudo {_READ} > /etc/app/key.pem",
        "/usr/bin/gcloud --project=example secrets versions access 7 --secret=api-env > key.json",
        f"if ! {_READ} > .env; then exit 1; fi",
        f"pull() {{ {_READ} > .env; }}",
        f"umask 022; {_READ} > .env",
        f"{_READ} > /dev/shm/key.json",
        f'pull() {{ local out="$folder/.env"; {_READ} > "$out"; }}',
        f"scratch=$(mktemp); {_READ} > .env",
        f"{_READ} \\\n  --project=example \\\n  > .env",
    ],
)
def test_reports_a_secret_saved_by_a_redirect(command: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{command}\n") == [2]


@pytest.mark.parametrize(
    "command",
    [
        f"{_READ} --out-file=.env",
        f"{_READ} --out-file .env > pull.log",
        f"{_READ} > /dev/null",
        f"{_READ} 2> errors.log",
        f"{_READ} >> .env",
        f"{_READ} >&2",
        f"value=$({_READ} 2>/dev/null)",
        f"{_READ} | jq -r .key > key.txt",
        f"{_READ} --format='get(payload.data)' > payload.b64",
        f"{_READ} > >(docker login --password-stdin)",
        "gcloud secrets versions describe latest --secret=api-env > version.yaml",
        "gcloud secrets list > secrets.txt",
        f"umask 077; {_READ} > .env",
        f"umask 0177; {_READ} > .env",
        f"umask go=; {_READ} > .env",
        f"umask 066; {_READ} > .env",
        f"umask go-rwx; {_READ} > .env",
        f"{_READ} > /dev/stderr",
        f'{_READ} > "$(mktemp)"',
        f'download=$(/usr/bin/mktemp); {_READ} > "$download"',
        f'fetch() {{ local out="$2"; {_READ} > "$out"; }}',
        f"umask u=rwx,go=; {_READ} > .env",
        f"umask g=,o=; {_READ} > .env",
        f"(umask 077 && {_READ} > .env)",
        f'download=$(mktemp); {_READ} > "$download"',
        f'folder=$(mktemp -d); {_READ} > "$folder/app.env"',
        f'folder=$(mktemp -d); file=$folder/app.env; {_READ} > "$file"',
        f'fetch() {{ {_READ} > "$2"; }}',
        f'echo "{_READ} > .env"',
        f"# {_READ} > .env",
        f"if {_READ} > .env",
    ],
)
def test_accepts_private_and_other_output(command: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{command}\n") == []


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        ("Makefile", f".env:\n\t@{_READ} > $@\n", [2]),
        ("Makefile", f"pull:\n\t@echo start\n\t{_READ} \\\n\t  > $(ENV_FILE)\n", [3]),
        ("Makefile", f"pull:\n\tumask 077; {_READ} > .env\n", []),
        ("Makefile", f".env:\n\t{_READ} --out-file=$@\n", []),
        ("Makefile", f"private:\n\tumask 077; {_READ} > a\nshared:\n\t{_READ} > b\n", [4]),
        ("Dockerfile", f"FROM alpine\nRUN {_READ} > .env\n", []),
        ("cloudbuild.yaml", f"steps:\n  - name: gcloud\n    script: {_READ} > .env\n", []),
        ("notes.md", f"{_READ} > .env\n", []),
    ],
)
def test_reads_scripts_and_makefiles(path: str, source: str, expected: list[int]) -> None:
    assert _lines(source, path) == expected


@pytest.mark.parametrize(
    ("output", "exit_code"),
    [pytest.param("> .env", 1, id="redirect"), pytest.param("--out-file=.env", 0, id="out-file")],
)
def test_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str, exit_code: int) -> None:
    monkeypatch.chdir(tmp_path)
    script = Path("pull.sh")
    script.write_text(f"#!/usr/bin/env bash\n{_READ} {output}\n", encoding="utf-8")

    assert textlint.run([str(script)], rule_ids=frozenset({GcloudSecretOutFile.id})) == exit_code
