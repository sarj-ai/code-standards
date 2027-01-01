from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal


if TYPE_CHECKING:
    from collections.abc import Sequence


_SHORT_ATTACHED_LENGTH = 2


ProgramKind = Literal["external", "inline", "shell", "stdin", "other", "unknown"]


@dataclass(frozen=True, slots=True)
class PythonScript:
    path: str
    arguments: tuple[str, ...]
    isolated: bool


@dataclass(frozen=True, slots=True)
class InterpreterInvocation:
    kind: ProgramKind
    payload: str | None = None
    forwarded: tuple[str, ...] = ()
    execution_options: frozenset[str] = field(default=frozenset[str](), compare=False)
    python_script: PythonScript | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class ParsedOption:
    invocation: InterpreterInvocation | None = None
    consumed: int = 1
    stdin_mode: bool = False
    command_mode: bool = False


_SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ksh"})
_SHELL_SHORT_FLAGS = frozenset("abefhkmnptuvxBCEHPrDilscoO")
_SHELL_LONG_FLAGS = frozenset(
    {"--norc", "--noprofile", "--posix", "--restricted", "--verbose", "--login", "--noediting"}
)
_SHELL_NAMED_OPTIONS = frozenset(
    {
        "allexport",
        "braceexpand",
        "emacs",
        "errexit",
        "errtrace",
        "functrace",
        "hashall",
        "histexpand",
        "history",
        "ignoreeof",
        "interactive-comments",
        "keyword",
        "monitor",
        "noclobber",
        "noexec",
        "noglob",
        "nolog",
        "notify",
        "nounset",
        "onecmd",
        "physical",
        "pipefail",
        "posix",
        "privileged",
        "verbose",
        "vi",
        "xtrace",
    }
)
_NODE_VALUE_FLAGS = frozenset(
    {
        "--require",
        "--import",
        "--loader",
        "--experimental-loader",
        "--input-type",
        "--conditions",
        "--inspect-port",
        "--openssl-config",
        "--icu-data-dir",
        "--title",
    }
)
_JQ_VALUE_FLAGS = MappingProxyType(
    {"--arg": 2, "--argjson": 2, "--slurpfile": 2, "--rawfile": 2, "--indent": 1, "-L": 1}
)
_RUBY_VALUE_FLAGS = frozenset({"I", "r", "C", "X", "E"})
_RUBY_LONG_VALUE_FLAGS = frozenset(
    {"--encoding", "--external-encoding", "--internal-encoding", "--backtrace-limit", "--enable", "--disable"}
)
_WRAPPER_VALUES = MappingProxyType(
    {
        "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
        "sudo": frozenset(
            {
                "-u",
                "--user",
                "-g",
                "--group",
                "-h",
                "--host",
                "-p",
                "--prompt",
                "-C",
                "--close-from",
                "-T",
                "--command-timeout",
                "-R",
                "--chroot",
                "-D",
                "--chdir",
            }
        ),
        "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
        "dumb-init": frozenset(),
    }
)
_MAX_WRAPPERS = 8


class UnprovableCommandError(ValueError):  # sarj-noqa: SARJ542 -- Abort an unprovable argv interpretation.
    pass


def unwrap_command(
    argv: Sequence[str], *, allow_shell_builtins: bool = True, allowed_wrappers: frozenset[str] | None = None
) -> tuple[str, ...]:
    current = tuple(argv)
    for _ in range(_MAX_WRAPPERS):
        if not current:
            return ()
        command = PurePosixPath(current[0]).name
        if allow_shell_builtins and command in {"exec", "command"}:
            if command == "command" and any(argument in {"-v", "-V"} for argument in current[1:2]):
                return current
            current = current[_command_wrapper_index(current, command) :]
            continue
        if command not in _WRAPPER_VALUES or (allowed_wrappers is not None and command not in allowed_wrappers):
            return current
        allow_shell_builtins = allow_shell_builtins and command != "dumb-init"
        current = current[_value_wrapper_index(current, command) :]
    msg = "command wrapper nesting exceeds analysis bound"
    raise UnprovableCommandError(msg)


def _command_wrapper_index(arguments: Sequence[str], command: str) -> int:
    index = 1
    while index < len(arguments) and arguments[index].startswith("-"):
        argument = arguments[index]
        if argument == "--":
            return index + 1
        if command == "exec" and argument == "-a":
            index += 2
            continue
        if argument not in {"-p", "-c", "-l"}:
            msg = "unsupported command wrapper option"
            raise UnprovableCommandError(msg)
        index += 1
    return index


def _value_wrapper_index(arguments: Sequence[str], command: str) -> int:
    if command == "env":
        return _env_wrapper_index(arguments)
    if command == "dumb-init":
        return _dumb_init_wrapper_index(arguments)
    index = 1
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--":
            index += 1
            break
        if not argument.startswith("-") or argument == "-":
            break
        index += 2 if argument in _WRAPPER_VALUES[command] else 1
    return index + int(command == "timeout")


def _dumb_init_wrapper_index(arguments: Sequence[str]) -> int:
    index = 1
    while index < len(arguments):
        argument = arguments[index]
        if argument in {"-h", "--help", "-V", "--version"}:
            return len(arguments)
        if argument == "--":
            index += 1
            break
        if not argument.startswith("-") or argument == "-":
            break
        if argument not in {"-c", "--single-child", "-v", "--verbose"}:
            msg = "unsupported dumb-init wrapper option"
            raise UnprovableCommandError(msg)
        index += 1
    return index


def _env_wrapper_index(arguments: Sequence[str]) -> int:
    index = 1
    while index < len(arguments) and arguments[index].startswith("-"):
        argument = arguments[index]
        if argument == "-":
            index += 1
            break
        if argument == "--":
            index += 1
            break
        index += _env_option_size(arguments, index)
    while index < len(arguments) and "=" in arguments[index]:
        if arguments[index].startswith("="):
            msg = "env assignment requires a nonempty variable name"
            raise UnprovableCommandError(msg)
        index += 1
    return index


def _env_option_size(arguments: Sequence[str], index: int) -> int:
    argument = arguments[index]
    if argument in {"--help", "--version"}:
        return len(arguments) - index
    if argument in {"-S", "--split-string"} or argument.startswith(("-S", "--split-string=")):
        msg = "env split-string has a separate unproven quoting grammar"
        raise UnprovableCommandError(msg)
    if argument in {"-i", "--ignore-environment", "-v", "--debug"}:
        return 1
    if argument in _WRAPPER_VALUES["env"]:
        value = arguments[index + 1] if index + 1 < len(arguments) else ""
        _validate_env_operand(argument, value)
        return 2
    for option in ("--unset=", "--chdir=", "-u", "-C"):
        if argument.startswith(option):
            _validate_env_operand(option, argument[len(option) :])
            return 1
    msg = "unsupported env wrapper option"
    raise UnprovableCommandError(msg)


def _validate_env_operand(option: str, value: str) -> None:
    if not value or (option in {"-u", "--unset", "--unset="} and "=" in value):
        msg = "env option requires a valid value"
        raise UnprovableCommandError(msg)


def is_python_executable(executable: str) -> bool:
    return re.fullmatch(r"python(?:[23](?:\.\d+)?)?", PurePosixPath(executable).name) is not None


def classify_interpreter(argv: Sequence[str]) -> InterpreterInvocation:
    try:
        arguments = unwrap_command(argv)
    except UnprovableCommandError:
        return InterpreterInvocation("unknown")
    if not arguments:
        return InterpreterInvocation("other")
    executable = PurePosixPath(arguments[0]).name
    if is_python_executable(executable):
        return _python(arguments[1:])
    if executable in _SHELLS:
        return _short_options(
            arguments[1:], source="c", values=frozenset({"o", "O"}), shell_mode=True, shell_name=executable
        )
    if executable in {"node", "nodejs"}:
        return _node(arguments[1:])
    if executable == "jq":
        return _jq(arguments[1:])
    if executable in {"awk", "gawk", "mawk", "nawk"}:
        return _awk(arguments[1:])
    if executable == "ruby":
        return _ruby(arguments[1:])
    if executable == "php":
        match arguments[1:2]:
            case ("--",):
                return InterpreterInvocation("stdin")
            case ("-",):
                return InterpreterInvocation("external")
            case _:
                pass
    if executable in {"perl", "php"}:
        return _short_options(arguments[1:], source={"perl": "eE", "php": "r"}[executable], values=frozenset({"I"}))
    return InterpreterInvocation("other")


def _python(arguments: Sequence[str]) -> InterpreterInvocation:
    index = 0
    while index < len(arguments):
        boundary = _external_boundary(arguments, index)
        if boundary is not None:
            if boundary.kind != "external":
                return boundary
            script = index + int(arguments[index] == "--")
            return replace(
                boundary,
                python_script=PythonScript(
                    arguments[script], tuple(arguments[script + 1 :]), "-I" in arguments[:index]
                ),
            )
        argument = arguments[index]
        if argument == "--check-hash-based-pycs":
            if _following_operand(arguments, index) not in {"default", "always", "never"}:
                return InterpreterInvocation("unknown")
            index += 2
            continue
        if argument.startswith("--"):
            return InterpreterInvocation(
                "external"
                if argument in {"--help", "--version", "--help-env", "--help-xoptions", "--help-all"}
                else "unknown"
            )
        parsed = _python_short_option(argument, _following_operand(arguments, index))
        if parsed.invocation is not None:
            return parsed.invocation
        index += parsed.consumed
    return InterpreterInvocation("stdin")


def _python_short_option(argument: str, following: str | None) -> ParsedOption:
    for cursor, flag in enumerate(argument[1:], 1):
        if flag in {"h", "V"}:
            return ParsedOption(InterpreterInvocation("external"))
        if flag in {"c", "m", "W", "X"}:
            attached = argument[cursor + 1 :]
            operand = attached or following
            if operand is None:
                return ParsedOption(InterpreterInvocation("unknown"))
            if flag == "c":
                return ParsedOption(InterpreterInvocation("inline", operand))
            if flag == "m":
                return ParsedOption(InterpreterInvocation("external", operand))
            return ParsedOption(consumed=1 + int(not attached))
        if flag not in "bBdEhiIOPqRsSuvVx":
            return ParsedOption(InterpreterInvocation("unknown"))
    return ParsedOption()


def _ruby(arguments: Sequence[str]) -> InterpreterInvocation:
    index = 0
    while index < len(arguments):
        boundary = _external_boundary(arguments, index)
        if boundary is not None:
            return boundary
        parsed = _ruby_option(arguments, index)
        if parsed.invocation is not None:
            return parsed.invocation
        index += parsed.consumed
    return InterpreterInvocation("stdin")


def _ruby_option(arguments: Sequence[str], index: int) -> ParsedOption:
    argument = arguments[index]
    if argument.startswith("--"):
        return _ruby_long_option(argument, _following_operand(arguments, index))
    if re.fullmatch(r"-(?:0[0-7]{0,3}|W[0-2]?)", argument):
        return ParsedOption()
    for cursor, flag in enumerate(argument[1:], 1):
        if flag == "h":
            return ParsedOption(InterpreterInvocation("external"))
        if flag in "Fix":
            return ParsedOption()
        if flag == "e" or flag in _RUBY_VALUE_FLAGS:
            if cursor + 1 == len(argument) and _following_operand(arguments, index) is None:
                return ParsedOption(InterpreterInvocation("unknown"))
            return _short_option(arguments, index, source="e", values=_RUBY_VALUE_FLAGS, shell_mode=False)
        if flag not in "acdlnpsSvwU":
            return ParsedOption(InterpreterInvocation("unknown"))
    return ParsedOption()


def _ruby_long_option(argument: str, following: str | None) -> ParsedOption:
    if argument in {"--help", "--version"}:
        return ParsedOption(InterpreterInvocation("external"))
    if argument in {"--debug", "--verbose", "--copyright"}:
        return ParsedOption()
    name, separator, _operand = argument.partition("=")
    if name in _RUBY_LONG_VALUE_FLAGS and (separator or following is not None):
        return ParsedOption(consumed=1 + int(not separator))
    return ParsedOption(InterpreterInvocation("unknown"))


def _short_options(
    arguments: Sequence[str], *, source: str, values: frozenset[str], shell_mode: bool = False, shell_name: str = ""
) -> InterpreterInvocation:
    index = 0
    stdin_mode = False
    command_mode = False
    short_seen = False
    bash_mode = shell_name == "bash"
    validated_shell = shell_name in {"bash", "sh", "dash"}
    execution_options: set[str] = set()
    while index < len(arguments):
        boundary = _external_boundary(arguments, index, plus_options=True)
        if boundary is not None and command_mode:
            index += int(arguments[index] in {"-", "--"})
            if index >= len(arguments):
                return InterpreterInvocation("unknown")
            return InterpreterInvocation(
                "shell", arguments[index], tuple(arguments[index + 2 :]), frozenset(execution_options)
            )
        if boundary is not None:
            return replace(
                InterpreterInvocation("stdin") if stdin_mode else boundary,
                execution_options=frozenset(execution_options),
            )
        argument = arguments[index]
        if argument.startswith("--"):
            parsed = _long_option(arguments, index, shell_mode=shell_mode, bash_mode=bash_mode, short_seen=short_seen)
        else:
            short_seen = True
            parsed = _short_option(
                arguments, index, source=source, values=values, shell_mode=shell_mode, validated_shell=validated_shell
            )
        if parsed.invocation is not None:
            return parsed.invocation
        _record_shell_execution_options(
            execution_options, argument, arguments[index + 1 : index + parsed.consumed], shell_name=shell_name
        )
        stdin_mode = stdin_mode or parsed.stdin_mode
        command_mode = command_mode or parsed.command_mode
        index += parsed.consumed
    return InterpreterInvocation("unknown" if command_mode else "stdin", execution_options=frozenset(execution_options))


def _record_shell_execution_options(
    options: set[str], argument: str, operands: Sequence[str], *, shell_name: str
) -> None:
    if shell_name not in _SHELLS or argument.startswith("--"):
        return
    values = iter(operands)
    for flag in argument[1:]:
        name = "errexit" if flag == "e" else next(values, None) if flag == "o" else None
        if name is None or name not in {"errexit", "pipefail"}:
            continue
        if argument.startswith("-"):
            options.add(name)
        else:
            options.discard(name)


def _long_option(
    arguments: Sequence[str], index: int, *, shell_mode: bool, bash_mode: bool, short_seen: bool
) -> ParsedOption:
    if not bash_mode:
        consumed = 2 if shell_mode and arguments[index] in {"--rcfile", "--init-file"} else 1
        return ParsedOption(consumed=consumed)
    if short_seen:
        return ParsedOption(InterpreterInvocation("unknown"))
    argument = arguments[index]
    if argument in {"--help", "--version"}:
        return ParsedOption(InterpreterInvocation("other"))
    if argument in {"--rcfile", "--init-file"}:
        return (
            ParsedOption(consumed=2)
            if _following_operand(arguments, index) is not None
            else ParsedOption(InterpreterInvocation("unknown"))
        )
    if argument not in _SHELL_LONG_FLAGS:
        return ParsedOption(InterpreterInvocation("unknown"))
    return ParsedOption()


def _short_option(
    arguments: Sequence[str],
    index: int,
    *,
    source: str,
    values: frozenset[str],
    shell_mode: bool,
    validated_shell: bool = False,
) -> ParsedOption:
    if validated_shell:
        return _shell_short_option(arguments, index, values)
    argument = arguments[index]
    for cursor, flag in enumerate(argument[1:], 1):
        if flag in source:
            if shell_mode:
                if not values.isdisjoint(argument[cursor + 1 :]):
                    return ParsedOption(InterpreterInvocation("unknown"))
                return ParsedOption(command_mode=True)
            attached = argument[cursor + 1 :]
            operand = attached or _following_operand(arguments, index)
            return ParsedOption(InterpreterInvocation("inline", operand))
        if flag in values:
            if shell_mode and (flag == "O" or argument[cursor + 1 :] == "c"):
                return ParsedOption(InterpreterInvocation("unknown"))
            return ParsedOption(consumed=1 + int(cursor + 1 == len(argument)))
    return ParsedOption()


def _shell_short_option(arguments: Sequence[str], index: int, values: frozenset[str]) -> ParsedOption:
    flags = arguments[index][1:]
    if any(flag not in _SHELL_SHORT_FLAGS for flag in flags):
        return ParsedOption(InterpreterInvocation("unknown"))
    consumed = 1
    for flag in flags:
        if flag in values:
            operand = _following_operand(arguments, index + consumed - 1)
            if flag == "O" or operand not in _SHELL_NAMED_OPTIONS:
                return ParsedOption(InterpreterInvocation("unknown"))
            consumed += 1
    return ParsedOption(consumed=consumed, stdin_mode="s" in flags, command_mode="c" in flags)


def _node(arguments: Sequence[str]) -> InterpreterInvocation:
    index = 0
    while index < len(arguments):
        boundary = _external_boundary(arguments, index)
        if boundary is not None:
            return boundary
        argument = arguments[index]
        inline = _node_source_option(argument, _following_operand(arguments, index))
        if inline is not None:
            return inline
        index += 2 if argument in _NODE_VALUE_FLAGS or argument in {"-r", "-C"} else 1
    return InterpreterInvocation("stdin")


def _node_source_option(argument: str, following: str | None) -> InterpreterInvocation | None:
    if argument.split("=", 1)[0] in {"--eval", "--print"}:
        operand = argument.split("=", 1)[1] if "=" in argument else following
        return InterpreterInvocation("inline", operand)
    if argument.startswith("--"):
        return None
    for flag in argument[1:]:
        if flag in "ep":
            return InterpreterInvocation("inline")
        if flag in "rC":
            break
    return None


def _external_boundary(
    arguments: Sequence[str], index: int, *, plus_options: bool = False
) -> InterpreterInvocation | None:
    argument = arguments[index]
    if argument == "--":
        return InterpreterInvocation("external" if index + 1 < len(arguments) else "stdin")
    if argument == "-":
        return InterpreterInvocation("stdin")
    prefixes = ("-", "+") if plus_options else ("-",)
    return None if argument.startswith(prefixes) else InterpreterInvocation("external")


def _following_operand(arguments: Sequence[str], index: int) -> str | None:
    return arguments[index + 1] if index + 1 < len(arguments) else None


def _jq(arguments: Sequence[str]) -> InterpreterInvocation:
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if (
            argument in {"-f", "--from-file"}
            or argument.startswith("--from-file=")
            or (argument.startswith("-f") and len(argument) > _SHORT_ATTACHED_LENGTH)
        ):
            return InterpreterInvocation("external")
        if argument.startswith("-") and not argument.startswith("--") and "f" in argument[1:]:
            return InterpreterInvocation("external")
        if argument == "--":
            return InterpreterInvocation("inline" if index + 1 < len(arguments) else "other")
        if not argument.startswith("-"):
            return InterpreterInvocation("inline", argument)
        index += 1 + _JQ_VALUE_FLAGS.get(argument, 0)
    return InterpreterInvocation("other")


def _awk(arguments: Sequence[str]) -> InterpreterInvocation:
    index = 0
    external = False
    while index < len(arguments):
        argument = arguments[index]
        if argument in {"-f", "--file", "-E", "--exec"}:
            external = True
            index += 2
            continue
        if argument.startswith(("--file=", "--exec=")) or (
            argument.startswith(("-f", "-E")) and len(argument) > _SHORT_ATTACHED_LENGTH
        ):
            external = True
        elif (
            argument in {"-e", "--source"}
            or argument.startswith("--source=")
            or (argument.startswith("-e") and len(argument) > _SHORT_ATTACHED_LENGTH)
        ):
            return InterpreterInvocation("inline")
        elif argument in {"-F", "-v", "--field-separator", "--assign"}:
            index += 2
            continue
        elif argument == "--":
            return InterpreterInvocation("external" if external else "inline")
        elif not argument.startswith("-"):
            return InterpreterInvocation("external" if external else "inline", argument)
        index += 1
    return InterpreterInvocation("external" if external else "other")
