from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
import posixpath
import re
from typing import Final

from . import _hcl
from .terraform import is_terraform_override, terraform_blocks


@dataclass(frozen=True, slots=True)
class UnusedModuleOutput:
    path: str
    name: str
    line: int


@dataclass(frozen=True, slots=True)
class UnusedModuleInput:
    path: str
    name: str
    line: int


@dataclass(frozen=True, slots=True)
class DelayedModuleReads:
    path: str
    name: str
    line: int
    data_sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ModuleConsumers:
    outputs: tuple[UnusedModuleOutput, ...]
    inputs: tuple[UnusedModuleInput, ...] | None
    unused_defaults: tuple[UnusedModuleInput, ...] | None
    delayed_reads: tuple[DelayedModuleReads, ...]


@dataclass(frozen=True, slots=True)
class _Output:
    declaration: UnusedModuleOutput
    value: str
    dependencies: tuple[str, ...]
    has_preconditions: bool


@dataclass(frozen=True, slots=True)
class _Call:
    target: str | None
    arguments: Mapping[str, str]
    path: str
    ordering_line: int | None


@dataclass(slots=True)
class _Module:
    inputs: dict[str, UnusedModuleInput] = field(default_factory=dict)
    referenced_inputs: set[str] = field(default_factory=set)
    defaulted_inputs: set[str] = field(default_factory=set)
    outputs: dict[str, _Output] = field(default_factory=dict)
    locals: dict[str, str] = field(default_factory=dict)
    calls: dict[str, _Call] = field(default_factory=dict)
    data_sources: list[str] = field(default_factory=list)
    sinks: list[str] = field(default_factory=list)
    backend: bool = False


@dataclass(slots=True)
class _Instance:
    key: tuple[str, ...]
    module: str
    parent: _Instance | None
    arguments: Mapping[str, str]
    children: dict[str, _Instance | None] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Reference:
    kind: str
    name: str
    fields: tuple[str | None, ...]
    start: int
    end: int


_REFERENCE = re.compile(r"^(module|local|var)\.([^\.]+)(?:\.(.*))?$")
_TEST_SUFFIXES = (".tftest.hcl", ".tftest.json")
_TEST_MODULE = re.compile(r'\bsource"?\s*[=:]\s*"(\.{1,2}/[^"]*)"')
_META_ARGUMENTS = frozenset({"source", "version", "providers", "depends_on", "count", "for_each"})
_NON_VALUES = frozenset({"description", "depends_on"})
_ADDRESS_ATTRIBUTES: Final[Mapping[str, frozenset[str]]] = {
    "moved": frozenset({"from", "to"}),
    "removed": frozenset({"from"}),
    "import": frozenset({"to"}),
}
_NAMED_BLOCKS = frozenset({"module", "variable", "output", "provider", "check"})
_UNNAMED_BLOCKS = frozenset({"locals", "terraform", "moved", "removed", "import"})
_PROJECTING_FUNCTIONS = frozenset({"try", "coalesce", "merge", "sensitive", "nonsensitive"})
_MAX_INSTANCES = 20_000
_MAX_DEPTH = 128


def unused_module_outputs(
    sources: Mapping[str, str],
    *,
    external_outputs: Collection[tuple[str, str]] = (),
    internal_modules: Collection[str] = (),
) -> tuple[UnusedModuleOutput, ...]:
    return module_consumers(sources, external_outputs=external_outputs, internal_modules=internal_modules).outputs


def module_consumers(
    sources: Mapping[str, str],
    *,
    external_outputs: Collection[tuple[str, str]] = (),
    internal_modules: Collection[str] = (),
) -> ModuleConsumers:
    modules = _modules(sources)
    flow = _Flow(modules, frozenset(external_outputs), _closed_world(modules, internal_modules))
    outputs = flow.unused()
    delayed_reads = _delayed_reads(modules)
    if any(is_terraform_override(PurePosixPath(path)) for path in sources) or not _complete_inputs(modules):
        return ModuleConsumers(outputs, inputs=None, unused_defaults=None, delayed_reads=delayed_reads)
    return ModuleConsumers(
        outputs, _unused_inputs(flow), _unused_defaults(modules, _tested_modules(sources)), delayed_reads
    )


def _delayed_reads(modules: Mapping[str, _Module]) -> tuple[DelayedModuleReads, ...]:
    return tuple(
        DelayedModuleReads(call.path, name, call.ordering_line, data_sources)
        for module in modules.values()
        for name, call in module.calls.items()
        if call.ordering_line is not None
        and call.target is not None
        and (data_sources := _data_sources(modules, call.target))
    )


def _data_sources(modules: Mapping[str, _Module], directory: str) -> tuple[str, ...]:
    module = modules[directory]
    return (
        *module.data_sources,
        *(
            f"module.{name}.{address}"
            for name, call in module.calls.items()
            if call.target is not None
            for address in _data_sources(modules, call.target)
        ),
    )


def _modules(sources: Mapping[str, str]) -> dict[str, _Module]:
    modules: dict[str, _Module] = {}
    for path, source in sorted(sources.items()):
        if not path.endswith((".tf", ".tf.json")):
            continue
        if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts:
            message = f"Terraform source is outside the selected repository: {path}"
            raise ValueError(message)
        directory = str(PurePosixPath(path).parent)
        module = modules.setdefault(directory, _Module())
        try:
            blocks = terraform_blocks(PurePosixPath(path), source)
        except ValueError as exc:
            message = f"Cannot establish Terraform consumers in {path}: {exc}"
            raise ValueError(message) from exc
        for block in blocks:
            _collect(module, block, path=path, directory=directory)
    return modules


def _closed_world(modules: Mapping[str, _Module], declared: Collection[str]) -> frozenset[str]:
    called = {call.target for module in modules.values() for call in module.calls.values() if call.target is not None}
    internal: set[str] = set()
    for entry in declared:
        if not entry.endswith("/**"):
            internal.add(entry)
            continue
        below = {path for path in called if path.startswith(entry.removesuffix("**"))}
        if not below:
            message = f"No local module call reaches a module below the declared folder: {entry}"
            raise ValueError(message)
        internal |= below
    return frozenset(internal)


def _unused_inputs(flow: _Flow) -> tuple[UnusedModuleInput, ...]:
    return tuple(
        declaration
        for directory, module in sorted(flow.modules.items())
        for name, declaration in sorted(module.inputs.items())
        if directory in flow.internal and name in module.referenced_inputs and (directory, name) not in flow.used_inputs
    )


def _tested_modules(sources: Mapping[str, str]) -> frozenset[str]:
    tested: set[str] = set()
    for path, source in sources.items():
        if not path.endswith(_TEST_SUFFIXES):
            continue
        folders = tuple(str(folder) for folder in PurePosixPath(path).parents)
        tested.update(folders)
        tested.update(
            posixpath.normpath(posixpath.join(folder, match[1]))
            for folder in folders
            for match in _TEST_MODULE.finditer(source)
        )
    return frozenset(tested)


def _unused_defaults(modules: Mapping[str, _Module], tested: frozenset[str]) -> tuple[UnusedModuleInput, ...]:
    supplied: dict[str, frozenset[str]] = {}
    for module in modules.values():
        for call in module.calls.values():
            if call.target is not None:
                arguments = frozenset(call.arguments)
                supplied[call.target] = supplied.get(call.target, arguments) & arguments
    return tuple(
        modules[directory].inputs[name]
        for directory, names in sorted(supplied.items())
        if not modules[directory].backend and directory not in tested
        for name in sorted(names & modules[directory].defaulted_inputs)
    )


def _complete_inputs(modules: Mapping[str, _Module]) -> bool:
    for module in modules.values():
        if not module.referenced_inputs.issubset(module.inputs):
            return False
        for call in module.calls.values():
            if call.target is not None and not call.arguments.keys() <= modules[call.target].inputs.keys():
                return False
    return True


def _collect(module: _Module, block: _hcl.Block, *, path: str, directory: str) -> None:
    _validate_declaration(block, path=path)
    module.referenced_inputs.update(_input_names(block))
    match block.type:
        case "locals":
            _add_locals(module, block, path=path)
        case "output":
            _add_output(module, block, path=path)
        case "module":
            _add_call(module, block, path=path, directory=directory)
        case "variable":
            name = block.labels[0]
            if name in module.inputs:
                message = f"Duplicate Terraform variable {name} in {path}"
                raise ValueError(message)
            module.inputs[name] = UnusedModuleInput(path, name, block.line)
            if _falls_back_only_when_omitted(block):
                module.defaulted_inputs.add(name)
            module.sinks.extend(_validation_expressions(block))
        case _:
            module.sinks.extend(_sinks(block))
            if block.type == "data":
                module.data_sources.append(".".join(("data", *block.labels)))
            if block.type == "terraform":
                module.backend |= _declares_backend(block)


def _falls_back_only_when_omitted(block: _hcl.Block) -> bool:
    nullable = block.attribute("nullable")
    return block.attribute("default") is not None and (nullable is None or nullable.value == "true")


def _input_names(block: _hcl.Block) -> set[str]:
    return {
        reference.name
        for value in _sinks(block)
        for expression in (value, *_hcl.template_expressions(value))
        for reference in _references(_hcl.tokens(expression))
        if reference.kind == "var"
    }


def _validate_declaration(block: _hcl.Block, *, path: str) -> None:
    if block.type in _NAMED_BLOCKS:
        expected = 1
    elif block.type in {"resource", "data"}:
        expected = 2
    elif block.type in _UNNAMED_BLOCKS:
        expected = 0
    else:
        expected = None
    if expected is not None and len(block.labels) != expected:
        message = f"Invalid Terraform {block.type} label count in {path}: expected {expected}"
        raise ValueError(message)
    _validate_attributes(block, path=path)


def _validate_attributes(block: _hcl.Block, *, path: str) -> None:
    seen: set[str] = set()
    for attribute in block.attributes:
        if attribute.name in seen:
            message = f"Duplicate Terraform attribute {attribute.name} in {path}"
            raise ValueError(message)
        seen.add(attribute.name)
    for child in block.blocks:
        _validate_attributes(child, path=path)


def _validation_expressions(block: _hcl.Block) -> tuple[str, ...]:
    expressions = [attribute.value for attribute in block.attributes if attribute.name == "validation"]
    for child in block.blocks:
        expressions.extend(_sinks(child))
    return tuple(expressions)


def _declares_backend(block: _hcl.Block) -> bool:
    return any(child.type in {"backend", "cloud"} for child in block.blocks) or any(
        attribute.name in {"backend", "cloud"} for attribute in block.attributes
    )


def _add_locals(module: _Module, block: _hcl.Block, *, path: str) -> None:
    for attribute in block.attributes:
        if attribute.name in module.locals:
            message = f"Duplicate Terraform local {attribute.name} in {path}"
            raise ValueError(message)
        module.locals[attribute.name] = attribute.value


def _add_output(module: _Module, block: _hcl.Block, *, path: str) -> None:
    name = block.labels[0]
    value = block.attribute("value")
    if name in module.outputs or value is None or not value.value.strip():
        message = f"Ambiguous Terraform output {name} in {path}"
        raise ValueError(message)
    dependencies = tuple(
        attribute.value for attribute in block.attributes if attribute.name not in {*_NON_VALUES, "value"}
    )
    dependencies += tuple(expression for child in block.blocks for expression in _sinks(child))
    module.outputs[name] = _Output(
        UnusedModuleOutput(path, name, block.line),
        value.value,
        dependencies,
        _has_output_preconditions(block),
    )


def _has_output_preconditions(block: _hcl.Block) -> bool:
    if block.child("precondition") is not None:
        return True
    attribute = block.attribute("precondition")
    return attribute is not None and attribute.value not in {"null", "[]"}


def _add_call(module: _Module, block: _hcl.Block, *, path: str, directory: str) -> None:
    name = block.labels[0]
    source = block.attribute("source")
    literal = _hcl.literal_string(source.value) if source is not None else None
    if source is None or literal is None or name in module.calls:
        message = f"Cannot establish the source of module {name} in {path}"
        raise ValueError(message)
    target = posixpath.normpath(posixpath.join(directory, literal)) if literal.startswith(("./", "../")) else None
    if target is not None and (target == ".." or target.startswith("../")):
        message = f"Local module {name} in {path} leaves the selected repository"
        raise ValueError(message)
    arguments = {
        attribute.name: attribute.value for attribute in block.attributes if attribute.name not in _META_ARGUMENTS
    }
    module.calls[name] = _Call(target, arguments, path, _ordering_line(block))
    module.sinks.extend(attribute.value for attribute in block.attributes if attribute.name in {"count", "for_each"})
    module.sinks.extend(
        expression
        for attribute in block.attributes
        if attribute.name == "depends_on"
        for expression in _ordering_values(attribute.value)
    )
    if target is None:
        module.sinks.extend(arguments.values())


def _ordering_line(block: _hcl.Block) -> int | None:
    if (ordering := block.attribute("depends_on")) is None:
        return None
    entries = _hcl.comma_parts(_hcl.tokens(ordering.value)[1:-1])
    return ordering.line if any(not entry[0].startswith("data.") for entry in entries if entry) else None


def _sinks(block: _hcl.Block) -> tuple[str, ...]:
    excluded = {"depends_on"} | _ADDRESS_ATTRIBUTES.get(block.type, frozenset())
    values = tuple(attribute.value for attribute in block.attributes if attribute.name not in excluded)
    dependencies = tuple(
        expression
        for attribute in block.attributes
        if attribute.name == "depends_on"
        for expression in _ordering_values(attribute.value)
    )
    return values + dependencies + tuple(expression for child in block.blocks for expression in _sinks(child))


def _ordering_values(source: str) -> tuple[str, ...]:
    parts = _hcl.tokens(source)
    return tuple(
        " ".join(parts[reference.start : reference.end])
        for reference in _references(parts)
        if reference.kind != "module" or reference.fields
    )


def _references(parts: tuple[str, ...]) -> tuple[_Reference, ...]:
    result: list[_Reference] = []
    for start, lexeme in enumerate(parts):
        match = _REFERENCE.fullmatch(lexeme)
        if match is None:
            continue
        result.append(_reference_at(parts, start=start, kind=match[1], name=match[2], suffix=match[3] or ""))
    return tuple(result)


def _reference_at(parts: tuple[str, ...], *, start: int, kind: str, name: str, suffix: str) -> _Reference:
    fields: list[str | None] = list(_attributes(suffix))
    end = start + 1
    instance_index = kind == "module" and not fields
    while end < len(parts):
        if parts[end] == "[":
            close = _selector_end(parts, start=end)
            if not instance_index:
                fields.append(_index_key(parts[end + 1 : close - 1]))
            instance_index = False
            end = close
        elif parts[end] == "*" and instance_index:
            instance_index = False
            end += 1
        elif parts[end] == "." and end + 1 < len(parts):
            fields.extend(_attributes(parts[end + 1]))
            end += 2
            instance_index = False
        else:
            break
    return _Reference(kind, name, tuple(fields), start, end)


def _attributes(value: str) -> tuple[str, ...]:
    return tuple(part for part in value.split(".") if part)


def _index_key(parts: tuple[str, ...]) -> str | None:
    return _hcl.literal_string(parts[0]) if len(parts) == 1 else None


def _selector_end(parts: tuple[str, ...], *, start: int) -> int:
    depth = 1
    close = start + 1
    while close < len(parts) and depth:
        depth += (parts[close] == "[") - (parts[close] == "]")
        close += 1
    if depth:
        message = "Unbalanced Terraform reference selector"
        raise ValueError(message)
    return close


class _Flow:
    def __init__(
        self, modules: Mapping[str, _Module], external: frozenset[tuple[str, str]], internal: frozenset[str]
    ) -> None:
        self.modules = modules
        self.external = external
        self.internal = internal
        self.instances: list[_Instance] = []
        self.used: set[tuple[str, str]] = set()
        self.used_inputs: set[tuple[str, str]] = set()
        self.visited: set[tuple[tuple[str, ...], str, str, tuple[str | None, ...]]] = set()
        self.active: set[tuple[tuple[str, ...], str, str]] = set()

    def unused(self) -> tuple[UnusedModuleOutput, ...]:
        if missing := self.internal - self.modules.keys():
            message = f"Closed-world Terraform module contracts name absent modules: {', '.join(sorted(missing))}"
            raise ValueError(message)
        roots = self._roots()
        for path in sorted(roots):
            self._instantiate(path, (path,), None, {}, ())
        if {instance.module for instance in self.instances} != self.modules.keys():
            message = "Terraform local module graph contains an unreachable cycle"
            raise ValueError(message)
        for instance in self.instances:
            module = self.modules[instance.module]
            for expression in module.sinks:
                self._expression(expression, instance)
            for name, output in module.outputs.items():
                if (
                    instance.module in roots
                    or instance.module not in self.internal
                    or (instance.module, name) in self.external
                    or output.has_preconditions
                ):
                    self._output(instance, name, ())
        return tuple(
            output.declaration
            for path, module in sorted(self.modules.items())
            for name, output in sorted(module.outputs.items())
            if path in self.internal and (path, name) not in self.used
        )

    def _roots(self) -> set[str]:
        targets: set[str] = set()
        for module in self.modules.values():
            targets.update(call.target for call in module.calls.values() if call.target is not None)
        missing = targets - self.modules.keys()
        if missing:
            message = f"Local Terraform modules are absent from the selected source tree: {', '.join(sorted(missing))}"
            raise ValueError(message)
        roots = self.modules.keys() - targets
        roots |= {path for path, module in self.modules.items() if module.backend}
        for path, name in self.external:
            if path not in self.modules or name not in self.modules[path].outputs:
                message = f"External Terraform contract does not name an existing output: {path}.{name}"
                raise ValueError(message)
        return roots

    def _instantiate(
        self,
        path: str,
        key: tuple[str, ...],
        parent: _Instance | None,
        arguments: Mapping[str, str],
        ancestors: tuple[str, ...],
    ) -> _Instance:
        if path in ancestors or len(ancestors) >= _MAX_DEPTH or len(self.instances) >= _MAX_INSTANCES:
            message = f"Terraform local module graph is recursive or exceeds its bounded expansion at {path}"
            raise ValueError(message)
        instance = _Instance(key, path, parent, arguments)
        self.instances.append(instance)
        for name, call in self.modules[path].calls.items():
            if call.target is None:
                instance.children[name] = None
            else:
                instance.children[name] = self._instantiate(
                    call.target, (*key, name), instance, call.arguments, (*ancestors, path)
                )
        return instance

    def _expression(self, source: str, instance: _Instance, projection: tuple[str | None, ...] = ()) -> None:
        parts = _hcl.strip_outer_parentheses(_hcl.tokens(source))
        references = _references(parts)
        if references and references[0].start == 0 and references[0].end == len(parts):
            self._reference(references[0], instance, projection)
            for reference in references[1:]:
                self._reference(reference, instance, ())
            return
        if projection and self._project_expression(parts, instance, projection):
            return
        for reference in references:
            self._reference(reference, instance, ())
        for expression in _hcl.template_expressions(source):
            self._expression(expression, instance)

    def _project_expression(
        self, parts: tuple[str, ...], instance: _Instance, projection: tuple[str | None, ...]
    ) -> bool:
        branches = _hcl.conditional_branches(parts)
        if branches:
            condition_length = len(parts) - sum(len(branch) for branch in branches) - 2
            self._expression(" ".join(parts[:condition_length]), instance)
            for branch in branches:
                self._expression(" ".join(branch), instance, projection)
            return True
        selected = projection[0] if projection else None
        members = _hcl.object_members(parts) if selected is not None else None
        if members is not None and selected is not None:
            value = members.get(selected)
            if value is not None:
                self._expression(" ".join(value), instance, projection[1:])
            return True
        arguments = (
            _hcl.call_arguments(parts) if projection and parts[:1] and parts[0] in _PROJECTING_FUNCTIONS else None
        )
        if arguments is not None:
            for argument in arguments:
                self._expression(" ".join(argument), instance, projection)
            return True
        return False

    def _reference(self, reference: _Reference, instance: _Instance, projection: tuple[str | None, ...]) -> None:
        fields = (*reference.fields, *projection)
        if reference.kind == "module":
            if reference.name not in instance.children:
                message = f"Terraform reference names an undeclared module: {instance.module}.{reference.name}"
                raise ValueError(message)
            child = instance.children[reference.name]
            if child is None:
                return
            if fields and fields[0] is not None:
                self._output(child, fields[0], fields[1:])
            else:
                for name in self.modules[child.module].outputs:
                    self._output(child, name, ())
        elif reference.kind == "local":
            module = self.modules[instance.module]
            if reference.name not in module.locals:
                message = f"Terraform reference names an undeclared local: {instance.module}.{reference.name}"
                raise ValueError(message)
            self._follow(instance, "local", reference.name, module.locals[reference.name], fields)
        else:
            self.used_inputs.add((instance.module, reference.name))
            if instance.parent is not None and reference.name in instance.arguments:
                self._follow(
                    instance.parent,
                    "input",
                    ".".join((*instance.key, reference.name)),
                    instance.arguments[reference.name],
                    fields,
                )

    def _output(self, instance: _Instance, name: str, projection: tuple[str | None, ...]) -> None:
        output = self.modules[instance.module].outputs.get(name)
        if output is None:
            message = f"Terraform reference names an undeclared output: {instance.module}.{name}"
            raise ValueError(message)
        self.used.add((instance.module, name))
        self._follow(instance, "output", name, output.value, projection)
        if output.dependencies:
            self._follow(instance, "output-metadata", name, " ".join(output.dependencies), ())

    def _follow(
        self, instance: _Instance, kind: str, name: str, expression: str, projection: tuple[str | None, ...]
    ) -> None:
        identity = (instance.key, kind, name)
        key = (*identity, projection)
        if key in self.visited:
            return
        if identity in self.active or len(self.active) >= _MAX_DEPTH:
            message = f"Terraform value references form a cycle at {instance.module}.{name}"
            raise ValueError(message)
        self.active.add(identity)
        self._expression(expression, instance, projection)
        self.active.remove(identity)
        self.visited.add(key)
