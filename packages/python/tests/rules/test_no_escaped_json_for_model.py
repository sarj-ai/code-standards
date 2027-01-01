from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze


_RULE = "no-escaped-json-for-model"


def _function(*statements: str, decorator: str = "") -> str:
    body = "\n".join(f"    {statement}" for statement in statements)
    return f"import json\n\n\n{decorator}\ndef build(value, call_id, flag):\n{body}\n"


_REPORTED = {
    "tool-message": _function('return {"role": "tool", "content": json.dumps(value)}'),
    "user-message": _function('send(role="user", content=json.dumps(value, indent=2))'),
    "content-list": _function('context.add_message(role="user", content=[json.dumps(value)])'),
    "text-part": _function('return {"type": "text", "text": json.dumps(value)}'),
    "tool-result-block": _function('return {"type": "tool_result", "content": json.dumps(value)}'),
    "function-output": _function('send(type="function_call_output", output=json.dumps(value))'),
    "livekit-output": _function("return llm.FunctionCallOutput(call_id=call_id, output=json.dumps(value))"),
    "mcp-text": _function('return [TextContent(type="text", text=json.dumps(value))]'),
    "prompt-argument": _function('ask(model="m", prompt=f"Sort: {json.dumps(value)}")'),
    "named-text": _function("text = json.dumps(value)", 'return {"role": "user", "content": text}'),
    "named-prompt": _function('text = f"Orders: {json.dumps(value)}"', "Agent(instructions=text)"),
    "joined-text": _function('return {"role": "user", "content": "Orders: " + json.dumps(value)}'),
    "choice": _function('return {"role": "user", "content": json.dumps(value) if flag else ""}'),
    "shortened": _function('return {"role": "user", "content": json.dumps(value)[:4000]}'),
    "arabic-literal": _function('return {"role": "user", "content": json.dumps({"goal": "سفر"})}'),
    "tool-answer": _function("return json.dumps(value)", decorator='@server.tool(name="orders")'),
    "livekit-tool-answer": _function("return json.dumps(value)", decorator="@function_tool"),
    "returned-sentence": _function(
        'return f"Here are the available countries:\\n\\n{json.dumps(value)}\\n\\nEach has an id."'
    ),
    "imported-dumps": (
        'from json import dumps as encode\n\n\ndef build(value):\n    return {"role": "tool", "content": encode(value)}\n'
    ),
}
_SILENT = {
    "readable": _function('return {"role": "tool", "content": json.dumps(value, ensure_ascii=False)}'),
    "chosen-escapes": _function('return {"role": "tool", "content": json.dumps(value, ensure_ascii=True)}'),
    "unpacked-options": _function('return {"role": "tool", "content": json.dumps(value, **OPTIONS)}'),
    "request-body": _function("post(content=json.dumps(value).encode())"),
    "database-row": _function('return {"id": call_id, "content": json.dumps(value)}'),
    "other-role": _function('return {"role": "editor", "content": json.dumps(value)}'),
    "other-type": _function('return {"type": "file", "text": json.dumps(value)}'),
    "call-arguments": _function("return FunctionCall(call_id=call_id, arguments=json.dumps(value))"),
    "ascii-literal": _function('return {"role": "tool", "content": json.dumps({"ok": True, "left": [1]})}'),
    "schema": _function('ask(model="m", prompt=f"Answer in this form: {json.dumps(Answer.model_json_schema())}")'),
    "negative-literal": _function('return {"role": "tool", "content": json.dumps({"code": -1})}'),
    "delivery-instructions": _function("create_order(instructions=json.dumps(value))"),
    "confirmation": _function('confirm(prompt=f"Delete {json.dumps(value)}?")'),
    "lowercase-sql": _function("return f\"select id from orders where tags = '{json.dumps(value)}'\""),
    "script": _function('return f"// This file is generated\\nwindow.CONFIG = {json.dumps(value)};"'),
    "error-text": _function('return f"The payment gateway rejected the request: {json.dumps(value)}"'),
    "inner-function": (
        "import json\n\n\ndef size(rows):\n    def encode(row):\n        return json.dumps(row)\n\n"
        '    return str(sum(len(encode(row)) for row in rows))\n\n\nMESSAGE = {"role": "user", "content": size(ROWS)}\n'
    ),
    "plain-return": _function("return json.dumps(value)"),
    "other-decorator": _function("return json.dumps(value)", decorator="@cached"),
    "label": _function('return f"orders:{call_id}:{json.dumps(value)}"'),
    "event-stream": _function('return f"event: new order was made\\ndata: {json.dumps(value)}\\n\\n"'),
    "markup": _function('return f"<p>Here are your orders now</p><script>{json.dumps(value)}</script>"'),
    "other-library": (
        'import orjson as json\n\n\ndef build(value):\n    return {"role": "tool", "content": json.dumps(value)}\n'
    ),
    "assigned-twice": _function(
        "text = json.dumps(value)", 'text = "none"', 'return {"role": "user", "content": text}'
    ),
}


def _lines(path: Path) -> list[int]:
    return [finding.line for finding in analyze([_RULE], [path])]


@pytest.mark.parametrize("source", _REPORTED.values(), ids=_REPORTED.keys())
def test_reports_escaped_json_a_model_reads(tmp_path: Path, source: str) -> None:
    path = tmp_path / "messages.py"
    path.write_text(source, encoding="utf-8")
    assert len(_lines(path)) == 1


@pytest.mark.parametrize("source", _SILENT.values(), ids=_SILENT.keys())
def test_accepts_readable_json_and_text_for_programs(tmp_path: Path, source: str) -> None:
    path = tmp_path / "messages.py"
    path.write_text(source, encoding="utf-8")
    assert _lines(path) == []


@pytest.mark.parametrize(
    ("options", "expected"), [("", [5]), (", ensure_ascii=False", [])], ids=["escaped", "readable"]
)
def test_follows_a_helper_from_a_local_module(tmp_path: Path, options: str, expected: list[int]) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "1"\n', encoding="utf-8")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "frames.py").write_text(
        f'import json\n\n\ndef json_text(value):\n    if value is None:\n        return ""\n    return json.dumps(value{options})\n',
        encoding="utf-8",
    )
    path = package / "agent.py"
    path.write_text(
        "from app.frames import json_text\n\n\ndef record(value):\n    return FunctionCallOutput(output=json_text(value))\n",
        encoding="utf-8",
    )
    assert _lines(path) == expected


def test_reports_one_encoding_once_when_two_messages_use_it(tmp_path: Path) -> None:
    path = tmp_path / "messages.py"
    path.write_text(
        _function("text = json.dumps(value)", 'return [{"role": "tool", "content": text}, TextContent(text=text)]'),
        encoding="utf-8",
    )
    assert _lines(path) == [6]


def test_reports_a_same_file_helper_at_its_call(tmp_path: Path) -> None:
    path = tmp_path / "messages.py"
    path.write_text(
        'import json\n\n\ndef encode(value):\n    return json.dumps(value)\n\n\nMESSAGE = {"role": "tool", "content": encode(ORDERS)}\n',
        encoding="utf-8",
    )
    assert _lines(path) == [8]
