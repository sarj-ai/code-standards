from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, classify_interpreter, unwrap_command
import yaml

from sarj_standards.libs.linting.devops_programs import WORKFLOW_EXPRESSION_RE, ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellSyntaxError,
    parse_shell,
    read_names,
    shell_nodes,
    word_text,
)
from sarj_standards.libs.linting.text_paths import is_dockerfile_name
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import target_kind
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


@dataclass(frozen=True, slots=True, order=True)
class _DisabledCheck:
    line: int
    flag: str


@dataclass(frozen=True, slots=True)
class _PackageManager:
    flags: frozenset[str]
    value_letters: str
    value_options: frozenset[str]
    installs: frozenset[str]
    upgrades: frozenset[str]


_APT: Final = _PackageManager(
    frozenset({"--allow-unauthenticated"}),
    "oct",
    frozenset({"--option", "--config-file", "--target-release", "--default-release"}),
    frozenset({"install", "reinstall", "download", "build-dep"}),
    frozenset({"upgrade", "full-upgrade", "dist-upgrade"}),
)
_RPM: Final = _PackageManager(
    frozenset({"--nogpgcheck", "--no-gpgchecks"}),
    "cdxR",
    frozenset({"--config", "--enablerepo", "--disablerepo", "--repo", "--repoid", "--setopt", "--installroot"})
    | {"--releasever", "--exclude", "--repofrompath", "--forcearch", "--disableplugin", "--enableplugin"},
    frozenset({"install", "reinstall", "downgrade", "groupinstall", "localinstall"}),
    frozenset({"update", "upgrade"}),
)
_APK: Final = _PackageManager(
    frozenset({"--allow-untrusted"}),
    "pXt",
    frozenset({"--repository", "--virtual", "--root", "--arch", "--wait", "--keys-dir", "--repositories-file"})
    | {"--cache-dir", "--cache-max-age", "--progress-fd", "--timeout"},
    frozenset({"add"}),
    frozenset({"upgrade"}),
)
_MANAGERS: Final[Mapping[str, _PackageManager]] = MappingProxyType(
    {"apt": _APT, "apt-get": _APT, "apk": _APK, "yum": _RPM, "dnf": _RPM, "microdnf": _RPM}
)
_WGET_FLAG: Final = "--no-check-certificate"
_FLAGS: Final = frozenset({_WGET_FLAG, *_APT.flags, *_RPM.flags, *_APK.flags})
_SHELLS: Final = frozenset({"sh", "bash", "dash", "zsh"})
_PUBLIC_URL: Final[re.Pattern[str]] = re.compile(
    r"https://(?![\w.-]*\.(?:internal|local|localhost|lan|svc|test)(?:[:/]|\Z))(?:[\w-]+\.)+[A-Za-z]{2,}(?:[:/]|\Z)"
)
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s;])([A-Za-z_]\w*)=[\"']?([^\s\"';]*)")
_REMOTE_URL: Final[re.Pattern[str]] = re.compile(r"https?://(?!localhost|127\.|\[::1\])")
_PACKAGE_NAME: Final[re.Pattern[str]] = re.compile(r"@?[A-Za-z0-9][^/]*(?<!\.apk)(?<!\.deb)(?<!\.rpm)")
_CHECKED: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:sha(?:1|224|256|384|512)sum|shasum|b2sum|gpgv|cosign|minisign|slsa-verifier)\b"
    r"|openssl (?:dgst|sha\d+)\b|gpg2? (?:.* )?--verify\b|gh attestation verify\b|python[\d.]* .*\bhashlib\b)",
    re.DOTALL,
)
_OUTPUT: Final[re.Pattern[str]] = re.compile(r"(?:^| )(?:-[A-Za-z]*O ?|--output-document[= ])(-|/dev/null)")
_LOCAL_REPOSITORY: Final[re.Pattern[str]] = re.compile(
    r"\bdeb[ \t]+(?:\[[^\]\[\n]*\][ \t]*)?file:"
    r"|(?:\bbaseurl\s*=\s*|--repofrompath[= ][^\s,]+,)(?:file:|/)"
)
_ADVICE: Final = "CA certificates instead."
_PACKAGE_ADVICE: Final = "signing key instead. Install an unsigned local package file in its own command."
_EXAMPLE_PATH = "install-tool.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
wget --no-check-certificate -O /usr/local/bin/tool https://example.com/tool-1.2.5
"""
_PACKAGE_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
apk add --allow-untrusted --repository https://packages.example.com/alpine example-agent
"""


@final
class InstallSignatureCheckDisabled(Rule):
    id = "install-signature-check-disabled"
    documentation = RuleMeta(
        code="SARJ349",
        default_level=DefaultLevel.WARNING,
        summary="Keep certificate and signature checks on when installing from the network.",
        rationale=(
            "The certificate or package signature shows that a file comes from its publisher. With the check off, "
            "anyone who controls the network or the mirror can replace the file, and it then runs with the rights "
            "of the build or the host."
        ),
        remediation=(
            "Remove the option. If the check then fails, install ca-certificates or the publisher's signing key first. "
            "When only a local package file is unsigned, install it in a command of its own, so that packages from "
            "a repository are still checked."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.SHELL}),
        file_patterns=(
            "**/*.sh",
            "**/*.bash",
            "**/Dockerfile*",
            "**/*.Dockerfile",
            "**/Makefile",
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            ".github/actions/**/action.yml",
            ".github/actions/**/action.yaml",
        ),
        limitations=(
            (
                "Reports wget --no-check-certificate with a literal https URL on a public host name. Calls that use "
                "--spider or discard the output in /dev/null pass. So does a download in a script, step or RUN that "
                "runs any checksum or signature command, even for another file."
            ),
            (
                "Reports apt and apt-get --allow-unauthenticated, apk --allow-untrusted, and yum, dnf and microdnf "
                "--nogpgcheck when the command upgrades packages or names a package or remote URL. Local package "
                "files pass, and so do apk with only local repositories and the others in a file that names a local one. "
                "dnf group and module installs are not read."
            ),
            (
                "A variable is followed only when every NAME=value assignment of it in the file is a public https URL. "
                "curl --insecure, settings in configuration files and other package managers are not checked, nor are "
                "apt -o APT::Get::AllowUnauthenticated, apt --force-yes and dnf --setopt=gpgcheck=0."
            ),
            (
                "A Dockerfile RUN is reported once per option on its first line. Containerfile is not read. Scripts passed to sh -c and RUN <<EOF bodies are "
                "read, the latter line by line. Other heredoc text, exec-form RUN lines, RUN lines after a SHELL "
                "instruction and steps in other shells are not."
            ),
        ),
        references=(
            "https://www.gnu.org/software/wget/manual/html_node/HTTPS-_0028SSL_002fTLS_0029-Options.html",
            "https://manpages.debian.org/stable/apt/apt-get.8.en.html",
        ),
        examples={
            "certificate-check-off": RuleExample(
                title="The tool is installed from whichever server answers",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
                scenario="certificate",
            ),
            "certificate-check-on": RuleExample(
                title="wget rejects a server without a valid certificate",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE.replace(" --no-check-certificate", "")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
                scenario="certificate",
            ),
            "package-signature-off": RuleExample(
                title="apk accepts an unsigned package from the repository",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _PACKAGE_EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
                scenario="package",
            ),
            "package-signature-on": RuleExample(
                title="The publisher's key is installed before the package",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _EXAMPLE_PATH: _PACKAGE_EXAMPLE.replace(
                        "apk add --allow-untrusted", "cp example.rsa.pub /etc/apk/keys/\napk add"
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
                scenario="package",
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not any(flag in source for flag in _FLAGS):
            return []
        return [
            Finding(
                path,
                disabled.line,
                self.documentation.code,
                f"{disabled.flag} accepts files that did not come from the publisher. Remove it, and install the missing "
                f"{_ADVICE if disabled.flag == _WGET_FLAG else _PACKAGE_ADVICE}",
            )
            for disabled in sorted(set(_unchecked_installs(path, source)))
            if disabled.flag in {_WGET_FLAG, *_APK.flags} or _LOCAL_REPOSITORY.search(source) is None
        ]


def _unchecked_installs(path: Path, source: str) -> Iterator[_DisabledCheck]:
    urls = _url_variables(source)
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        yield from _script_installs(source, 1, urls)
        return
    kind = target_kind(path)
    if kind is None and not is_dockerfile_name(path.name) and path.name.casefold() not in {"makefile", "gnumakefile"}:
        return
    name = path.name if kind is None else f".github/{kind}s/{path.name}"
    try:
        blocks = execution_blocks(name, source)
    except ProgramProjectionError, yaml.YAMLError:
        return
    for block in blocks:
        shell = (block.runtime_shell or block.interpreter).split(maxsplit=1)
        if not block.argv and shell and PurePosixPath(shell[0]).name in {*_SHELLS, "shell"}:
            script = WORKFLOW_EXPRESSION_RE.sub("${expression}", block.source)
            yield from _script_installs(script, block.source_line or block.line, urls)


def _url_variables(source: str) -> dict[str, str]:
    assignments = list(_ASSIGNMENT.finditer(source))
    unknown = {assignment[1] for assignment in assignments if _PUBLIC_URL.match(assignment[2]) is None}
    return {assignment[1]: assignment[2] for assignment in assignments if assignment[1] not in unknown}


def _script_installs(source: str, first: int, urls: Mapping[str, str]) -> Iterator[_DisabledCheck]:
    if not any(flag in source for flag in _FLAGS):
        return
    try:
        nodes = list(shell_nodes(dict(parse_shell(source))))
    except ShellSyntaxError:
        return
    discarded = frozenset(call for node in nodes for call in _discarded_calls(node))
    downloads_checked = any(_checks_file(node) for node in nodes)
    for node in nodes:
        match node:
            case {"Type": "CallExpr", "Args": list() as arguments, "Pos": {"Line": int(line)}}:
                words = _command([_resolved(argument, urls) for argument in arguments])
                flag = _disabled_check(words)
                accepted = downloads_checked or (id(node) in discarded and _output(words) == "-")
                if flag is not None and not (accepted and flag == _WGET_FLAG):
                    yield _DisabledCheck(first + line - 1, flag)
                yield from _script_installs(_payload(words), first + line - 1, urls)
            case _:
                continue


def _checks_file(node: Mapping[str, JsonValue]) -> bool:
    match node:
        case {"Type": "CallExpr", "Args": list() as arguments}:
            words = _command([word_text(argument) for argument in arguments])
            return bool(words) and _CHECKED.match(" ".join([PurePosixPath(words[0]).name, *words[1:]])) is not None
        case {"Hdoc": dict() as body}:
            return "hashlib" in word_text(body)
        case _:
            return False


def _discarded_calls(node: Mapping[str, JsonValue]) -> Iterator[int]:
    match node:
        case {"Cmd": {"Type": "CallExpr"} as call, "Redirs": list() as redirections}:
            if any(map(_discards_stdout, redirections)):
                yield id(call)
        case _:
            return


def _discards_stdout(redirection: JsonValue) -> bool:
    match redirection:
        case {"N": {"Value": str(descriptor)}} if descriptor != "1":
            return False
        case {"Op": ">" | ">>" | ">|" | "&>" | "&>>" | ">&", "Word": dict() as target}:
            return word_text(target) == "/dev/null"
        case _:
            return False


def _output(words: Sequence[str]) -> str:
    option = _OUTPUT.search(" ".join(words))
    return "" if option is None else option[1]


def _resolved(argument: JsonValue, urls: Mapping[str, str]) -> str:
    text = word_text(argument)
    return urls.get(next(read_names(argument), ""), "$") + text[1:] if text.startswith("$") else text


def _command(words: Sequence[str]) -> Sequence[str]:
    try:
        return unwrap_command(words[1:] if words and words[0].startswith("$") else words)
    except UnprovableCommandError:
        return words


def _payload(words: Sequence[str]) -> str:
    if not words or PurePosixPath(words[0]).name not in _SHELLS:
        return ""
    return classify_interpreter(words).payload or ""


def _disabled_check(words: Sequence[str]) -> str | None:
    program = PurePosixPath(words[0]).name if words else ""
    if program == "wget":
        return _WGET_FLAG if _downloads_unverified(words[1:]) else None
    manager = _MANAGERS.get(program)
    if manager is None or not _installs_remote(words[1:], manager):
        return None
    return next((word for word in words if word in manager.flags), None)


def _downloads_unverified(options: Sequence[str]) -> bool:
    return (
        _WGET_FLAG in options
        and "--spider" not in options
        and _output(options) != "/dev/null"
        and any(_PUBLIC_URL.match(option) for option in options)
    )


def _installs_remote(words: Sequence[str], manager: _PackageManager) -> bool:
    action, *operands = [*_operands(words, manager), ""]
    if any(map(_REMOTE_URL.match, operands)):
        return action in manager.installs
    if manager is _APK and ("--no-network" in words or _only_local_repositories(words)):
        return False
    return action in manager.upgrades or (action in manager.installs and any(map(_PACKAGE_NAME.fullmatch, operands)))


def _operands(words: Sequence[str], manager: _PackageManager) -> Iterator[str]:
    expects_value = False
    for word in words:
        if expects_value:
            expects_value = False
        elif word.startswith("-"):
            expects_value = word in manager.value_options or _ends_in_value_letter(word, manager.value_letters)
        else:
            yield word


def _ends_in_value_letter(word: str, letters: str) -> bool:
    return not word.startswith("--") and next(
        (index == len(word) for index, letter in enumerate(word, start=1) if letter in letters), False
    )


def _only_local_repositories(words: Sequence[str]) -> bool:
    repositories = [
        following if word in {"-X", "--repository"} else word.removeprefix("--repository=")
        for word, following in zip(words, [*words[1:], ""], strict=True)
        if word in {"-X", "--repository"} or word.startswith("--repository=")
    ]
    return bool(repositories) and not any(map(_REMOTE_URL.match, repositories))
