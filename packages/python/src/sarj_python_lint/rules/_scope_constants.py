import ast
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections import Counter
    from collections.abc import Callable, Sequence


def function_header_exprs(decorators: Sequence[ast.expr], args: ast.arguments) -> tuple[ast.expr, ...]:
    kw_defaults = tuple(default for default in args.kw_defaults if default is not None)
    return (*decorators, *args.defaults, *kw_defaults)


def parameter_names(args: ast.arguments) -> frozenset[str]:
    all_args = (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
    return frozenset(arg.arg for arg in all_args if arg is not None)


def record_binding_or_mutation(
    node: ast.AST,
    writes: Counter[str],
    mutated: set[str],
    assigned_values: dict[str, ast.expr],
    *,
    record_target_writes: Callable[[ast.expr, Counter[str], set[str]], None],
    record_mutating_call: Callable[[ast.Call, set[str]], None],
) -> None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            writes[name] += 1
            assigned_values[name] = value
        case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
            writes[name] += 1
            assigned_values[name] = value
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            for target in targets:
                record_target_writes(target, writes, mutated)
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
        ):
            record_target_writes(target, writes, mutated)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    record_target_writes(item.optional_vars, writes, mutated)
        case ast.ExceptHandler(name=name) if name is not None:
            writes[name] += 1
        case ast.NamedExpr(target=ast.Name(id=name)):
            writes[name] += 1
        case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name) | ast.MatchMapping(rest=str() as name):
            writes[name] += 1
        case ast.TypeAlias(name=ast.Name(id=name)):
            writes[name] += 1
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            for name in names:
                writes[name] += 2
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            for alias in aliases:
                writes[alias.asname or alias.name.split(".", 1)[0]] += 1
        case ast.Call():
            record_mutating_call(node, mutated)
        case _:
            pass
