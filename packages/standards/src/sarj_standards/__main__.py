from __future__ import annotations

import atexit
from contextlib import suppress
import gc
import os
from pathlib import Path
import sys
from typing import Protocol

from sarj_standards import __version__


_ROOTED_VERSION_ARGUMENT_COUNT = 3
_COMMIT_MESSAGE_ARGUMENT_COUNT = 2
_INTERRUPTED = 130
_RETRY_PREPARATION_COMPLETE = 3


class _RetryArguments(Protocol):
    cmd: str
    dest: str
    tools_only: bool
    trust_repository_code: bool


def _prepare_oxlint_retry(arguments: list[str]) -> None:
    retry_of = os.environ.get("SARJ_STANDARDS_RETRY_OF", "")  # ruff: ignore[banned-api] -- Bootstrap's trusted retry handoff.
    if not retry_of:
        return
    from typer import Exit  # ruff: ignore[import-outside-top-level] -- only Bootstrap retries pre-parse the check.

    from sarj_standards.cli.main import build_app  # ruff: ignore[import-outside-top-level] -- reuse the check's parser to establish trust.
    from sarj_standards.libs.linting.oxlint_overlay import (  # ruff: ignore[import-outside-top-level] -- only a trusted retry can clean its own artifacts.
        remove_configs_of_retried_check,
    )

    def prepare_retry(args: _RetryArguments) -> int:
        if args.cmd == "check" and args.trust_repository_code and not args.tools_only:
            root = Path(args.dest)
            with suppress(OSError, ValueError):
                if root.is_absolute() and (root / ".sarj-standards.toml").is_file():
                    remove_configs_of_retried_check(root.resolve(), retry_of)
        raise Exit(_RETRY_PREPARATION_COMPLETE)

    try:
        build_app(prepare_retry)(arguments, prog_name="code-standards")
    except SystemExit as exc:
        if exc.code != _RETRY_PREPARATION_COMPLETE:
            if exc.code == _INTERRUPTED:
                sys.stderr.write("error: interrupted\n")
            raise


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv  # sarj-noqa: SARJ533 -- typed CLI forwarding
    if arguments == ["--version"] or (  # sarj-noqa: SARJ533 -- Run metadata and commit hooks before loading the CLI.
        len(arguments) == _ROOTED_VERSION_ARGUMENT_COUNT
        and arguments[0] == "--root"
        and arguments[2] == "--version"
        and Path(arguments[1]).is_absolute()
    ):
        sys.stdout.write(f"code-standards {__version__}\n")
        return 0
    if (
        len(arguments) == _COMMIT_MESSAGE_ARGUMENT_COUNT
        and arguments[0] == "commit-message"
        and not arguments[1].startswith("-")
    ):
        from repo_standards.core.commit_message import (  # ruff: ignore[import-outside-top-level] -- reuse the canonical validator without loading unrelated commands.
            ValidCommitMessage,
            check_commit_message_file,
        )

        result = None
        try:
            if Path.cwd().resolve().is_dir():
                result = check_commit_message_file(Path(arguments[1]), fix_safe=False, allow_temporary=True)
        except KeyboardInterrupt:
            sys.stderr.write("error: interrupted\n")
            return _INTERRUPTED
        except OSError, ValueError:
            pass
        if isinstance(result, ValidCommitMessage):
            from repo_standards.core.subject import subject_advisories  # ruff: ignore[import-outside-top-level] -- keep the accepted commit path independent of the full command graph.

            for advice in subject_advisories(result.header):
                sys.stdout.write(f"Advisory: {advice.code}\n{advice.message}\n{advice.remediation}\n")
            return 0
    _prepare_oxlint_retry(arguments)
    atexit.register(gc.freeze)
    from sarj_standards.cli.main import main as cli_main  # ruff: ignore[import-outside-top-level] -- installed metadata probes do not need the command graph.

    return cli_main(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
