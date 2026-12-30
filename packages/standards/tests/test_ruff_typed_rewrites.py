from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from pydantic import BaseModel, RootModel
import pytest


_CONFIG = Path(__file__).parents[1] / "src/sarj_standards/configs/ruff.strict.toml"


class RuffDiagnostic(BaseModel):
    code: str


class RuffReport(RootModel[list[RuffDiagnostic]]):
    pass


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "def same(left: str, right: str) -> bool:\n    return left == right\n",
            id="typed-comparison",
        ),
        pytest.param(
            "def views(names: list[str], ages: list[int]) -> list[str]:\n"
            "    return [view(name, age) for name, age in zip(names, ages, strict=True)]\n",
            id="typed-pairs",
        ),
    ],
)
def test_ruff_accepts_code_that_keeps_its_types(tmp_path: Path, source: str) -> None:
    path = tmp_path / "service.py"
    path.write_text(source, encoding="utf-8")

    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--config",
            str(_CONFIG),
            "--no-cache",
            "--output-format",
            "json",
            str(path),
        ),
        capture_output=True,
        text=True,
        check=False,
    )

    codes = {finding.code for finding in RuffReport.model_validate_json(result.stdout).root}
    assert codes.isdisjoint({"FURB118", "FURB140"})
