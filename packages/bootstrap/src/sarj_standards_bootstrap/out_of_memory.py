from pathlib import Path
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Sequence


KERNEL_COUNTERS: Final = Path("/proc/vmstat")
_OUT_OF_MEMORY_KILLS: Final = "oom_kill"


def out_of_memory_kills() -> int | None:
    try:
        lines = KERNEL_COUNTERS.read_text(encoding="utf-8").splitlines()
        return next((int(value) for name, value in map(str.split, lines) if name == _OUT_OF_MEMORY_KILLS), None)
    except OSError, ValueError:
        return None


def repeat_note(arguments: Sequence[str]) -> str | None:
    options = arguments[: arguments.index("--")] if "--" in arguments else arguments
    if any(option.startswith("--format") for option in options):
        return None
    note = "The same check starts once more in a few seconds; only the output below this line counts."
    if "--fix" not in options:
        return note
    if "--staged" not in options:
        return None
    return f"{note} If it now finds unstaged content, that can be safe fixes of the first run: review and stage them."
