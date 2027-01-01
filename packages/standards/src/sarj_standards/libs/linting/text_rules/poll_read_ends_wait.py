from functools import reduce
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple, final, override

import yaml

from sarj_standards.libs.linting.devops_programs import ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellSyntaxError,
    command_words,
    expands_list,
    may_carry_options,
    parse_shell,
    read_names,
    shell_nodes,
    word_text,
)
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import PIPEFAIL_SHELL, WorkflowTargetKind, target_kind
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_GH_READS = frozenset({"list", "status", "view"})
_GH_WRITE_FIELDS = re.compile(r"-[fF].*|--(?:field|raw-field|input)(?:=.*)?")
_CURL_OTHER = re.compile(
    r"--(?:config|data|form|json|request|retry|upload-file)(?:[-=].*)?|-[a-zA-Z]*[dFKTX].*",
)
_KUBECTL_VERBS = frozenset(
    {
        "annotate",
        "apply",
        "cp",
        "create",
        "delete",
        "exec",
        "get",
        "label",
        "logs",
        "patch",
        "rollout",
        "run",
        "scale",
        "wait",
    }
)
_GCLOUD_READS = frozenset({"describe", "list"})
_AWS_READ = re.compile(r"(?:describe|get|head|list)-.+")
_AWS_OPERATION = 2
_FAILURES = frozenset({("exit",), ("return",), ("exit", "1"), ("return", "1")})
_EXITS = frozenset({"break", "exit", "return"})
_PASSES_NO_FUNCTION = frozenset({"gh", "git"})
_NAME = re.compile(r"[\w-]+")
_POSITIONAL = frozenset("123456789")
_FAILURE_STATUS = re.compile(r"[1-9]\d*")
_COUNTED = re.compile(r"\d+|\{\d+\.\.\d+(?:\.\.\d+)?\}")
_SET_FLAGS = re.compile(r"-([a-zA-Z]+)")
_UNSET_FLAGS = re.compile(r"\+[a-zA-Z]*[eo][a-zA-Z]*")
_ERREXIT_SHELL = re.compile(r"(?:ba)?sh|(?:/\S*/)?(?:ba)?sh\s(?:.*\s)?-[a-zA-Z]*e[a-zA-Z]*(?:\s.*)?")
_ERREXIT_SHEBANG = re.compile(r"#!.*sh\s+-[a-zA-Z]*e[a-zA-Z]*\s*")
_EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
_NOT_NEWLINE = re.compile(r"[^\n]")
_EXAMPLE_PATH = "wait-for-release.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
for _ in $(seq 1 60); do
  state=$(gh run view "$RUN_ID" --json status --jq .status)
  [ "$state" != completed ] || exit 0
  sleep 10
done
echo "the release did not finish" >&2
exit 1
"""
_FIXED_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
for _ in $(seq 1 60); do
  state=$(gh run view "$RUN_ID" --json status --jq .status) || state=pending
  [ "$state" != completed ] || exit 0
  sleep 10
done
echo "the release did not finish" >&2
exit 1
"""


class _Options(NamedTuple):
    errexit: bool
    pipefail: bool


class _Loop(NamedTuple):
    changed: frozenset[str]
    pipefail: bool
    functions: Mapping[str, JsonValue]


class _Script(NamedTuple):
    options: _Options
    at_call: _Options
    functions: Mapping[str, JsonValue]
    without_errexit: frozenset[str]
    suppressed: bool = False


@final
class PollReadEndsWait(Rule):
    id = "poll-read-ends-wait"
    documentation = RuleMeta(
        code="SARJ348",
        default_level=DefaultLevel.WARNING,
        summary="Keep waiting when one read in a poll loop fails.",
        rationale=(
            "A loop that waits for a remote state reads it many times, so sooner or later one read meets a timeout "
            "or an HTTP 5xx. Under errexit, or with `|| return` and `|| exit`, that single failure stops the script "
            "while the thing it waits for is fine, and a release or a deployment is reported as failed."
        ),
        remediation=(
            "After a failed read, use the value that this loop treats as not ready, such as "
            "`state=$(read_state) || state=pending`, or `|| { sleep 10; continue; }`. The loop needs a limit: count "
            "the attempt before the read, or check a deadline, because continue skips the rest of the body. To stop at "
            "once for an error that waiting cannot fix, say so in a `|| { echo ...; exit 1; }` block."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash", ".github/workflows/*.yml", ".github/workflows/*.yaml"),
        limitations=(
            (
                "Knows reads by gh, gcloud, kubectl get, aws and curl. The loop must be a while, until, C-style or counted "
                "for loop that sleeps and that can end early without an error: by break, exit or return, or by a "
                "condition on a value it reads. A curl call with --retry, an explicit method, a request body or an argument that starts with an unquoted variable abstains, and so "
                "do commands the script wraps in a function of another file. A read that uses a name the loop "
                "changes, such as a page number, abstains."
            ),
            (
                "A bare read is reported when errexit is on at that point, and a read before a pipe also needs pipefail. "
                "A file that turns either off anywhere abstains. A function that is called in a condition or a command "
                "substitution abstains, because it can run without errexit, and so does one whose name is in the "
                "arguments of a command other than git and gh. A function of the same "
                "file is followed one level, from a command substitution in the loop."
            ),
            (
                "Any handler other than exit, return, exit 1 and return 1 is accepted as a decision, and so is a read "
                "in a branch that ends by leaving the loop. Composite actions are not read. An assignment in local, "
                "export or readonly hides the failure and is not reported."
            ),
        ),
        references=("https://www.gnu.org/software/bash/manual/html_node/The-Set-Builtin.html",),
        examples={
            "failed-read-stops-the-wait": RuleExample(
                title="One failed read stops a wait of ten minutes",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "failed-read-waits-again": RuleExample(
                title="A failed read counts as one more attempt",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _FIXED_EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if "sleep" not in source or "done" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "One failed read ends this wait. Use the value the loop treats as not ready instead, for example "
                "state=$(read_state) || state=pending, and keep a limit on the attempts or the time.",
            )
            for line in _lines(path, source)
        ]


def _lines(path: Path, source: str) -> Iterator[int]:
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        errexit = _ERREXIT_SHEBANG.fullmatch(source.partition("\n")[0]) is not None
        yield from _ended_waits(source, _Options(errexit=errexit, pipefail=False))
    elif target_kind(path) is WorkflowTargetKind.WORKFLOW:
        yield from _workflow_lines(source)


def _workflow_lines(source: str) -> Iterator[int]:
    try:
        blocks = execution_blocks(".github/workflows/workflow.yml", source)
    except ProgramProjectionError, yaml.YAMLError:
        return
    for block in blocks:
        shell = block.runtime_shell or ""
        if "sleep" not in block.source or (shell and not _ERREXIT_SHELL.fullmatch(shell)):
            continue
        script = _EXPRESSION.sub(lambda match: _NOT_NEWLINE.sub("x", match[0]), block.source)
        pipefail = block.interpreter != "shell" and PIPEFAIL_SHELL.fullmatch(shell) is not None
        try:
            lines = list(_ended_waits(script, _Options(errexit=True, pipefail=pipefail)))
        except ShellSyntaxError:
            continue
        if block.literal is not None:
            yield from (block.literal.line + line - 1 for line in lines)
        elif lines:
            yield block.line


def _ended_waits(source: str, initial: _Options) -> Iterator[int]:
    tree = parse_shell(source)
    nodes = list(shell_nodes(dict(tree)))
    if any(_turns_off(command_words(node)) for node in nodes):
        return
    functions = _functions(nodes)
    without_errexit = _closure(functions, _condition_calls(nodes))
    match tree:
        case {"Stmts": list() as statements}:
            final = reduce(_after_set, statements, initial)
            yield from _loop_lines(statements, _Script(initial, final, functions, without_errexit))
        case _:
            return


def _turns_off(words: tuple[str, ...]) -> bool:
    return words[:1] == ("set",) and any(map(_UNSET_FLAGS.fullmatch, words[1:]))


def _after_set(options: _Options, statement: JsonValue) -> _Options:
    match statement:
        case {"Cmd": dict() as command} if (words := _before_separator(command_words(command)))[:1] == ("set",):
            short = "".join(match[1] for word in words[1:] if (match := _SET_FLAGS.fullmatch(word)))
            return _Options(
                errexit=options.errexit or "e" in short or "errexit" in words,
                pipefail=options.pipefail or "pipefail" in words,
            )
        case _:
            return options


def _before_separator(words: tuple[str, ...]) -> tuple[str, ...]:
    return words[: words.index("--")] if "--" in words else words


def _functions(nodes: Iterable[Mapping[str, JsonValue]]) -> dict[str, JsonValue]:
    functions: dict[str, JsonValue] = {}
    for node in nodes:
        match node:
            case {"Type": "FuncDecl", "Name": {"Value": str(name)}, "Body": body}:
                functions[name] = body
            case _:
                continue
    return functions


def _condition_calls(nodes: Iterable[Mapping[str, JsonValue]]) -> frozenset[str]:
    return frozenset(
        name
        for node in nodes
        for names in (*map(_called, _conditions(node)), _argument_names(command_words(node)))
        for name in names
    )


def _argument_names(words: tuple[str, ...]) -> list[str]:
    return _NAME.findall(" ".join(words[1:])) if _PASSES_NO_FUNCTION.isdisjoint(words[:1]) else []


def _conditions(node: Mapping[str, JsonValue]) -> Iterator[JsonValue]:
    match node:
        case {"Negated": True, "Cmd": command}:
            yield command
        case {"Type": "BinaryCmd", "Op": "&&" | "||", "X": left}:
            yield left
        case {"Type": "IfClause" | "WhileClause", "Cond": condition}:
            yield condition
        case {"Type": "CmdSubst", "Stmts": statements}:
            yield statements
        case _:
            return


def _called(value: JsonValue) -> Iterator[str]:
    for node in shell_nodes(value):
        yield from command_words(node)[:1]


def _closure(functions: Mapping[str, JsonValue], names: frozenset[str]) -> frozenset[str]:
    reached = names | {called for name in names if name in functions for called in _called(functions[name])}
    return names if reached == names else _closure(functions, reached)


def _loop_lines(statements: Iterable[JsonValue], script: _Script) -> Iterator[int]:
    if script.suppressed:
        script = script._replace(options=script.options._replace(errexit=False))
    for statement in statements:
        match statement:
            case {"Negated": True}:
                continue
            case {"Cmd": {"Type": "FuncDecl", "Name": {"Value": str(name)}, "Body": body}}:
                suppressed = name in script.without_errexit
                yield from _loop_lines([body], script._replace(options=script.at_call, suppressed=suppressed))
            case {"Cmd": {"Type": "WhileClause" | "ForClause", "Do": list() as body} as loop}:
                if _polls(loop):
                    yield from _ending_reads(
                        body, _Loop(_changed_names(loop), script.options.pipefail, script.functions), script.options
                    )
                yield from _loop_lines(body, script)
            case {"Cmd": dict() as command}:
                for branch in _branches(command):
                    yield from _loop_lines(branch, script)
            case _:
                continue
        options = _after_set(script.options, statement)
        script = script._replace(options=options._replace(errexit=options.errexit and not script.suppressed))


def _branches(command: Mapping[str, JsonValue]) -> Iterator[list[JsonValue]]:
    match command:
        case {"Type": "Block" | "Subshell", "Stmts": list() as statements}:
            yield statements
        case {"Type": "IfClause", "Then": list() as statements, **rest}:
            yield statements
            match rest.get("Else"):
                case dict() as alternative:
                    yield from _branches({"Type": "IfClause", **alternative})
                case _:
                    return
        case {"Type": "CaseClause", "Items": list() as items}:
            for item in items:
                match item:
                    case {"Stmts": list() as statements}:
                        yield statements
                    case _:
                        continue
        case _:
            return


def _polls(loop: Mapping[str, JsonValue]) -> bool:
    match loop:
        case {"Type": "ForClause", "Loop": {"Type": "WordIter", "Items": list() as items}} if not all(
            map(_is_counted, items)
        ):
            return False
        case {"Type": "ForClause", "Loop": {"Type": "WordIter" | "CStyleLoop"}, "Do": body}:
            return _sleeps(body) and _leaves(body)
        case {"Type": "WhileClause", "Cond": condition, "Do": body}:
            return (
                "read" not in _called(condition)
                and (_sleeps(body) or _sleeps(condition))
                and (_leaves(body) or not _captured_names(body).isdisjoint(read_names(condition)))
            )
        case _:
            return False


def _is_counted(item: JsonValue) -> bool:
    match item:
        case {"Parts": [{"Type": "CmdSubst", "Stmts": [{"Cmd": dict() as command}]}]}:
            return command_words(command)[:1] == ("seq",)
        case _:
            return _COUNTED.fullmatch(word_text(item)) is not None


def _sleeps(value: JsonValue) -> bool:
    match value:
        case {"Type": "WhileClause" | "ForClause" | "FuncDecl"}:
            return False
        case {"Type": "CallExpr"}:
            return command_words(value)[:1] == ("sleep",)
        case dict():
            return any(map(_sleeps, value.values()))
        case list():
            return any(map(_sleeps, value))
        case _:
            return False


def _leaves(value: JsonValue) -> bool:
    match value:
        case {"Type": "FuncDecl" | "CmdSubst"}:
            return False
        case {"Type": "BinaryCmd"} if (guarded := _before_bare_exit(value)) is not None:
            return _leaves(guarded)
        case {"Type": "CallExpr"}:
            return _leaves_with_an_answer(command_words(value))
        case {"Type": "WhileClause" | "ForClause", "Do": body}:
            return any(
                _leaves_with_an_answer(words)
                for node in shell_nodes(body)
                if (words := command_words(node)) != ("break",)
            )
        case dict():
            return any(map(_leaves, value.values()))
        case list():
            return any(map(_leaves, value))
        case _:
            return False


def _leaves_with_an_answer(words: tuple[str, ...]) -> bool:
    return not _EXITS.isdisjoint(words[:1]) and not any(map(_FAILURE_STATUS.fullmatch, words[1:]))


def _captured_names(value: JsonValue) -> frozenset[str]:
    names: set[str] = set()
    for node in shell_nodes(value):
        match node:
            case {"Name": {"Value": str(name)}, "Value": assigned} if _substitution(assigned) is not None:
                names.add(name)
            case _:
                continue
    return frozenset(names)


def _changed_names(loop: Mapping[str, JsonValue]) -> frozenset[str]:
    return frozenset(_assigned_names(dict(loop)))


def _assigned_names(value: JsonValue) -> Iterator[str]:
    for node in shell_nodes(value):
        match node:
            case {"Type": "WordIter", "Name": {"Value": str(name)}} | {"Name": {"Value": str(name)}, "Value": _}:
                yield name
            case {"Type": "BinaryArithm" | "UnaryArithm", "X": target}:
                yield word_text(target)
            case {"Type": "CallExpr"} if command_words(node)[:1] == ("read",):
                yield from command_words(node)[1:]
            case {"Type": "CallExpr"} if command_words(node)[:2] == ("printf", "-v"):
                yield from command_words(node)
            case {"Type": "CallExpr"} if command_words(node)[:1] == ("shift",):
                yield from _POSITIONAL
            case _:
                continue


def _ending_reads(statements: Iterable[JsonValue], loop: _Loop, options: _Options) -> Iterator[int]:
    for statement in statements:
        match statement:
            case {"Background": True} | {"Negated": True}:
                continue
            case {"Cmd": {"Pos": {"Line": int(line)}} as command}:
                guarded = _before_bare_exit(command)
                ends = guarded is not None or options.errexit
                target: JsonValue = {"Cmd": command} if guarded is None else guarded
                if ends and _fails_with_a_read(target, loop):
                    yield line
                else:
                    for branch in _staying_branches(command):
                        yield from _ending_reads(branch, loop, options)
            case _:
                continue


def _staying_branches(command: Mapping[str, JsonValue]) -> Iterator[Sequence[JsonValue]]:
    for branch in _branches(command):
        last = "".join(command_words(_command(branch[-1]))[:1]) if branch else ""
        if last not in _EXITS:
            yield branch


def _before_bare_exit(command: Mapping[str, JsonValue]) -> JsonValue:
    match command:
        case {"Type": "BinaryCmd", "Op": "||", "X": left, "Y": {"Cmd": dict() as handler}} if (
            command_words(handler) in _FAILURES
        ):
            return left
        case _:
            return None


def _fails_with_a_read(statement: JsonValue, loop: _Loop) -> bool:
    substituted = _substituted(statement)
    match substituted:
        case {"Cmd": dict() as command} if (name := "".join(command_words(command)[:1])) in loop.functions:
            return loop.changed.isdisjoint(read_names(command)) and _function_fails_with_a_read(
                loop.functions[name], loop
            )
        case _:
            return _is_read(statement, loop) or _is_read(substituted, loop)


def _substituted(statement: JsonValue) -> JsonValue:
    match statement:
        case {"Cmd": {"Type": "CallExpr", "Assigns": [*_, {"Value": value}], **rest}} if not rest.get("Args"):
            return _substitution(value)
        case _:
            return None


def _substitution(word: JsonValue) -> JsonValue:
    match word:
        case {"Parts": [{"Type": "DblQuoted", "Parts": list()} as quoted]}:
            return _substitution(quoted)
        case {"Parts": [{"Type": "CmdSubst", "Stmts": [statement]}]}:
            return statement
        case _:
            return None


def _function_fails_with_a_read(body: JsonValue, loop: _Loop) -> bool:
    match body:
        case {"Cmd": {"Type": "Block", "Stmts": [*_, last] as statements}} if not _sleeps(statements):
            guarded = [
                left for statement in _flat(statements) if (left := _before_bare_exit(_command(statement))) is not None
            ]
            return any(
                _is_read(read, loop) for statement in (last, *guarded) for read in (statement, _substituted(statement))
            )
        case _:
            return False


def _flat(statements: Iterable[JsonValue]) -> Iterator[JsonValue]:
    for statement in statements:
        yield statement
        for branch in _branches(_command(statement)):
            yield from _flat(branch)


def _command(statement: JsonValue) -> dict[str, JsonValue]:
    match statement:
        case {"Cmd": dict() as command}:
            return command
        case _:
            return {}


def _is_read(statement: JsonValue, loop: _Loop) -> bool:
    match statement:
        case {"Cmd": {"Type": "BinaryCmd", "Op": "|", "X": left, "Y": right}}:
            return _is_read(right, loop) or (loop.pipefail and _is_read(left, loop))
        case {"Cmd": {"Type": "CallExpr", "Args": list() as arguments} as command}:
            words = command_words(command)
            name = "".join(words[:1])
            read = None if name in loop.functions else _READS.get(name)
            carries_options = may_carry_options if name == "curl" else expands_list
            return (
                read is not None
                and not any(map(carries_options, arguments))
                and loop.changed.isdisjoint(read_names(arguments))
                and read(_before_separator(words[1:]))
            )
        case _:
            return False


def _gh_reads(words: tuple[str, ...]) -> bool:
    match words:
        case ("api", "graphql", *rest):
            return not any("mutation" in word for word in rest)
        case ("api", *rest):
            method = _option(rest, "-X", "--method")
            return method == "GET" if method else not any(map(_GH_WRITE_FIELDS.fullmatch, rest))
        case ("pr" | "run" | "release" | "issue" | "workflow", action, *_):
            return action in _GH_READS
        case _:
            return False


def _option(words: Iterable[str], *names: str) -> str:
    remaining = iter(words)
    for word in remaining:
        if word in names:
            return next(remaining, "")
        for name in names:
            if word.startswith(name):
                return word.removeprefix(name).removeprefix("=")
    return ""


def _curl_reads(words: tuple[str, ...]) -> bool:
    return not any(map(_CURL_OTHER.fullmatch, words))


def _gcloud_reads(words: tuple[str, ...]) -> bool:
    return words[:1] != ("auth",) and not _GCLOUD_READS.isdisjoint(words)


def _kubectl_reads(words: tuple[str, ...]) -> bool:
    return next((word for word in words if word in _KUBECTL_VERBS), "") == "get"


def _aws_reads(words: tuple[str, ...]) -> bool:
    return any(map(_AWS_READ.fullmatch, words[:_AWS_OPERATION]))


_READS = MappingProxyType(
    {"aws": _aws_reads, "curl": _curl_reads, "gcloud": _gcloud_reads, "gh": _gh_reads, "kubectl": _kubectl_reads}
)
