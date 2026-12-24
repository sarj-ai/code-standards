from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "prefer-dataclass-slots"
_POLICY = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    region: str = "eu"

    def allows(self, region: str) -> bool:
        return region == self.region


def load_policy() -> Policy:
    return Policy()
"""


def _fixed(root: Path, *, user: str = "", source: str = _POLICY, user_path: str = "tests/test_policy.py") -> str:
    (root / ".git").mkdir()
    module = root / "app" / "policy.py"
    module.parent.mkdir()
    module.write_text(source, encoding="utf-8")
    other = root / user_path
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text(user, encoding="utf-8")
    return fix_source(module, source, rule_ids=[_RULE])


@pytest.mark.parametrize(
    "user",
    [
        pytest.param("", id="no-other-user"),
        pytest.param(
            "from app.policy import Policy\n\n\ndef test_it() -> None:\n    assert Policy(region='me').region\n",
            id="constructed",
        ),
        pytest.param(
            "import argparse\nfrom app.policy import load_policy\n\n\ndef main() -> None:\n"
            "    options = argparse.ArgumentParser().parse_args()\n    print(vars(options), load_policy())\n",
            id="vars-of-something-else",
        ),
        pytest.param(
            "import app.policy as module\n\n\ndef test_it(monkeypatch) -> None:\n"
            "    monkeypatch.setattr(module, 'load_policy', lambda: module.Policy())\n",
            id="patches-the-module",
        ),
        pytest.param(
            "from app.policy import Policy\n\n\ndef test_it(monkeypatch) -> None:\n"
            "    monkeypatch.setattr(Policy, 'allows', lambda self, region: True)\n",
            id="patches-a-method-on-the-class",
        ),
        pytest.param(
            "from app.policy import load_policy\n\n\ndef build(client: object) -> None:\n"
            "    response = client.send(load_policy())\n    response.status = 200\n",
            id="sets-an-attribute-of-a-derived-value",
        ),
        pytest.param(
            "def dump(policy):\n    return vars(policy)\n",
            id="unrelated-file-with-the-same-word",
        ),
    ],
)
def test_public_class_gets_slots_when_nothing_needs_its_dict(tmp_path: Path, user: str) -> None:
    fixed = _fixed(tmp_path, user=user)

    assert fixed == _POLICY.replace("frozen=True", "frozen=True, slots=True")
    assert fix_source(tmp_path / "app" / "policy.py", fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize(
    ("user", "reason"),
    [
        pytest.param(
            "from app.policy import load_policy\n\n\ndef test_it() -> None:\n    assert vars(load_policy())\n",
            "line 5 reads __dict__",
            id="vars-of-a-returned-instance",
        ),
        pytest.param(
            "from app.policy import load_policy\n\n\ndef test_it() -> None:\n"
            "    found = load_policy()\n    again = found\n    assert again.__dict__\n",
            "line 7 reads __dict__",
            id="dict-through-local-names",
        ),
        pytest.param(
            "import pytest\nfrom app.policy import Policy\n\n\n@pytest.fixture\ndef rules() -> Policy:\n"
            "    return Policy()\n\n\ndef test_it(rules) -> None:\n    assert vars(rules)\n",
            "line 11 reads __dict__",
            id="vars-of-a-fixture",
        ),
        pytest.param(
            "import json\nfrom app.policy import load_policy\n\nprint(json.dumps(load_policy(), default=vars))\n",
            "line 4 passes on a function",
            id="vars-as-a-callback",
        ),
        pytest.param(
            "from app.policy import load_policy\n\n\ndef dump(value):\n    return value.__dict__\n\n\n"
            "print(dump(load_policy()))\n",
            "reads __dict__",
            id="helper-that-reads-its-argument",
        ),
        pytest.param(
            "from app.policy import load_policy\n\n\ndef test_it(monkeypatch) -> None:\n"
            "    monkeypatch.setattr(load_policy(), 'allows', lambda region: True)\n",
            "line 5 may set allows on an instance",
            id="patches-a-method-on-an-instance",
        ),
        pytest.param(
            "from app.policy import load_policy\n\n\ndef copy(name: str) -> None:\n"
            "    setattr(load_policy(), name, 1)\n",
            "line 5 sets an attribute by a computed name",
            id="computed-setattr",
        ),
        pytest.param(
            "from app.policy import Policy\n\npolicy = Policy()\npolicy.note = 'x'\n",
            "line 4 sets note, which is not a field",
            id="undeclared-attribute",
        ),
        pytest.param(
            "from app.policy import Policy\n\n\ndef mark(policy: Policy) -> None:\n    policy.allows = print\n",
            "line 5 sets allows, which is not a field",
            id="replaced-method-on-a-parameter",
        ),
        pytest.param(
            "import weakref\nfrom app.policy import load_policy\n\nseen = weakref.WeakSet()\nseen.add(load_policy())\n",
            "line 5 references instances weakly",
            id="weak-container",
        ),
        pytest.param(
            "import weakref\nfrom app.policy import load_policy\n\nseen = weakref.ref(load_policy())\n",
            "line 4 keeps or references instances with ref",
            id="weak-reference",
        ),
        pytest.param(
            "from pickle import dumps\nfrom app.policy import load_policy\n\ndumps(load_policy())\n",
            "line 4 keeps or references instances with dumps",
            id="pickled",
        ),
        pytest.param(
            "from app import policy\n\n\nclass Strict(policy.Policy):\n    pass\n",
            "line 4 subclasses Policy",
            id="subclass",
        ),
        pytest.param("from app.policy import Policy as Rules\n", "imports Policy as Rules", id="renamed-import"),
        pytest.param(
            "from app.policy import Policy\n\nprint(Policy.region)\n",
            "line 3 reads or sets Policy.region on the class",
            id="class-level-default",
        ),
        pytest.param("from app.policy import Policy\nprint(\n", "can't be parsed", id="unreadable-user"),
    ],
)
def test_public_class_is_left_alone_and_the_reason_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], user: str, reason: str
) -> None:
    assert _fixed(tmp_path, user=user) == _POLICY
    message = capsys.readouterr().err
    assert message.startswith(f"{tmp_path / 'app' / 'policy.py'}:5: SARJ712 not fixed: tests/test_policy.py: ")
    assert reason in message


def test_helper_in_another_module_that_reads_its_argument_refuses(tmp_path: Path) -> None:
    helper = tmp_path / "app" / "serialize.py"
    helper.parent.mkdir()
    helper.write_text("def dump(value: object) -> dict[str, object]:\n    return vars(value)\n", encoding="utf-8")
    user = "from app.policy import load_policy\nfrom app.serialize import dump\n\nprint(dump(load_policy()))\n"
    module = tmp_path / "app" / "policy.py"
    (tmp_path / ".git").mkdir()
    module.write_text(_POLICY, encoding="utf-8")
    (tmp_path / "main.py").write_text(user, encoding="utf-8")

    assert fix_source(module, _POLICY, rule_ids=[_RULE]) == _POLICY


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("    def region_default(self) -> str:\n        return type(self).region\n", id="type-of-self"),
        pytest.param("    @classmethod\n    def default(cls) -> str:\n        return cls.region\n", id="classmethod"),
        pytest.param("    def name(self) -> str:\n        return __class__.__name__\n", id="class-cell"),
    ],
)
def test_class_that_reads_its_own_class_attributes_is_left_alone(tmp_path: Path, body: str) -> None:
    source = f"from dataclasses import dataclass\n\n\n@dataclass\nclass Policy:\n    region: str = 'eu'\n\n{body}"

    assert _fixed(tmp_path, source=source) == source


def test_outside_a_repository_only_private_and_final_classes_are_fixed(tmp_path: Path) -> None:
    module = tmp_path / "policy.py"
    private = _POLICY.replace("Policy", "_Policy")
    module.write_text(_POLICY, encoding="utf-8")

    assert fix_source(module, _POLICY, rule_ids=[_RULE]) == _POLICY
    assert "slots=True" in fix_source(module, private, rule_ids=[_RULE])


def test_attribute_typed_as_the_class_refuses_in_a_file_that_names_neither(tmp_path: Path) -> None:
    record = "from app.policy import Policy\n\n\nclass Record:\n    rules: Policy\n"
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "record.py").write_text(record, encoding="utf-8")
    (tmp_path / "summary.py").write_text("def total(entry: Entry) -> int:\n    return len(vars(entry.rules))\n")
    (tmp_path / ".git").mkdir()
    module = tmp_path / "app" / "policy.py"
    module.write_text(_POLICY, encoding="utf-8")

    assert fix_source(module, _POLICY, rule_ids=[_RULE]) == _POLICY
