from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field, RootModel

from sarj_standards.libs.linting import external


CONFIGS = Path(external.__file__).resolve().parents[2] / "configs"


class Finding(BaseModel):
    file_path: str = Field(alias="filePath")


class Findings(RootModel[tuple[Finding, ...]]):
    pass


def run(root: Path, *argv: str) -> external.ProcessOutput:
    return external.DEFAULT_EXECUTOR.run(external.process_request(argv, cwd=root))


def test_committed_files_only_rules_skip_exactly_the_ignored_files(tmp_path: Path) -> None:
    assert run(tmp_path, "git", "init", "--template=").returncode == 0
    (tmp_path / ".gitignore").write_text("/key.pem\nignored/\n")
    for directory in (tmp_path, tmp_path / "ignored", tmp_path / "open"):
        directory.mkdir(exist_ok=True)
        (directory / "key.pem").write_text("probe\n")
    assert run(tmp_path, "git", "add", "--force", "key.pem").returncode == 0
    script = tmp_path / "scan.mjs"
    script.write_text(
        f"import {{scanSecurity}} from {json.dumps((CONFIGS / 'react-doctor-scan.mjs').as_uri())};\n"
        "const core={classifySecurityScanFile:p=>p.endsWith('key.pem')?{bucket:'priority',isGeneratedBundleByName:false}:null,"
        "shouldReadSecurityScanContent:()=>true,REACT_DOCTOR_SCAN_RULES:[{id:'probe',key:'react-doctor/probe',"
        "rule:{severity:'error',committedFilesOnly:true,scan:()=>[{message:'m',line:1,column:1}]}}]};\n"
        f"console.log(JSON.stringify(scanSecurity({json.dumps(str(tmp_path))},core,{{}})));\n"
    )
    output = run(tmp_path, "node", str(script))
    assert output.returncode == 0, output.stderr
    findings = Findings.model_validate_json(output.stdout).root
    assert sorted(finding.file_path for finding in findings) == ["key.pem", "open/key.pem"]
