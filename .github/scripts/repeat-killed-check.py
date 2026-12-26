#!/usr/bin/env python3
import os
from typing import Annotated, Final

from sarj_standards_bootstrap.cli import supervise
from sarj_standards_bootstrap.out_of_memory import repeat_note
import typer


__run_by__ = "lefthook.yml"

_PATH_TO_THE_LAUNCHER: Final = "PYTHONPATH"

app: Final = typer.Typer(add_completion=False)


@app.command(context_settings={"ignore_unknown_options": True, "help_option_names": []})
def main(command: Annotated[list[str], typer.Argument()]) -> None:
    environment = {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- the check inherits the hook's environment.
        if name != _PATH_TO_THE_LAUNCHER
    }
    supervise(command, environment, note_before_repeat=repeat_note(command))


if __name__ == "__main__":
    app()
