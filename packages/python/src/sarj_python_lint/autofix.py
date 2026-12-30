from sarj_python_lint.rules._runtime_registry import record_internal_imports


with record_internal_imports():
    from sarj_python_lint._autofix import (
        fix_paths as fix_paths,
        fix_source as fix_source,
        fix_source_around as fix_source_around,
    )
