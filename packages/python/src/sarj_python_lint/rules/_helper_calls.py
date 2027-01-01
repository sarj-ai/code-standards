import ast
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._closed_helpers import call_matches, direct_call


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._private_default_edits import Function


_FORWARDER_PASSES_EVERY_ARGUMENT: Final[Mapping[str, bool]] = MappingProxyType(
    {"asyncio.to_thread": True, "functools.partial": False}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class HelperCall:
    arguments: ast.Call
    is_direct: bool
    is_complete: bool


def helper_call(
    reference: ast.Name | ast.Attribute, function: Function, context: PythonFileContext, *, receivers: int = 0
) -> HelperCall | None:
    call = _direct(reference, context) or _forwarded(reference, context)
    if call is None or not call_matches(function, call.arguments, receivers=receivers, is_complete=call.is_complete):
        return None
    return call


def _direct(reference: ast.Name | ast.Attribute, context: PythonFileContext) -> HelperCall | None:
    call = direct_call(reference, context)
    return None if call is None else HelperCall(arguments=call, is_direct=True, is_complete=True)


def _forwarded(reference: ast.Name | ast.Attribute, context: PythonFileContext) -> HelperCall | None:
    match context.parents.get(reference):
        case ast.Call(func=ast.Name() | ast.Attribute() as forwarder, args=[first, *rest], keywords=keywords) if (
            first is reference and not any(isinstance(argument, ast.Starred) for argument in rest)
        ):
            pass
        case _:
            return None
    for name, is_complete in _FORWARDER_PASSES_EVERY_ARGUMENT.items():
        if context.resource_provenance.imported(forwarder, name):
            arguments = ast.Call(func=reference, args=rest, keywords=keywords)
            return HelperCall(arguments=arguments, is_direct=False, is_complete=is_complete)
    return None
