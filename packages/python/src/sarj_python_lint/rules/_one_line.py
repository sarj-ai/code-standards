import ast


def on_one_line(expression: ast.expr, source: str) -> str:
    written = ast.get_source_segment(source, expression)
    if written is None or len(written.splitlines()) != 1:
        return ast.unparse(expression)
    return written
