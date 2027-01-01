from typing import TYPE_CHECKING, final

from sarj_python_lint._python_target import PythonTargetFacts
from sarj_python_lint.feature_flag_options import FeatureFlagFacts
from sarj_python_lint.rules._fastapi_access import FastapiAccessFacts
from sarj_python_lint.rules._first_party import FirstPartyFacts
from sarj_python_lint.rules._local_source import LocalSourceFacts
from sarj_python_lint.rules._nominal_project import NominalProjectFacts
from sarj_python_lint.rules._parametrize_readers import ParametrizeReaderFacts
from sarj_python_lint.rules._paths import GeneratedPathFacts
from sarj_python_lint.rules._production_modules import CheckoutFacts
from sarj_python_lint.rules._pytest_config import PytestConfigFacts
from sarj_python_lint.vendor_boundary_options import VendorBoundaryFacts


if TYPE_CHECKING:
    from sarj_python_lint._prepared_sources import PreparedSourceInputs
    from sarj_python_lint.rules._caught_builtin_calls import CaughtBuiltinCalls
    from sarj_python_lint.rules._exception_classes import ExceptionClassFacts
    from sarj_python_lint.rules._project_index import ProjectIndexSet
    from sarj_python_lint.rules._public_defaults import RepositoryCallers


@final
class AnalysisSession:
    def __init__(self, *, source_inputs: PreparedSourceInputs | None = None) -> None:
        self.project: ProjectIndexSet | None = None
        self.exception_classes: dict[ProjectIndexSet, ExceptionClassFacts] = {}
        self.caught_builtin_calls: dict[ProjectIndexSet, CaughtBuiltinCalls] = {}
        self.repository_callers: dict[ProjectIndexSet | None, RepositoryCallers] = {}
        self.source_inputs = source_inputs
        self.lazy_project_sources = source_inputs is None
        self.single_file_analysis = False
        self.judged_rule_codes: frozenset[str] = frozenset()
        self.first_party = FirstPartyFacts()
        self.fastapi_access = FastapiAccessFacts()
        self.local_source = (
            LocalSourceFacts() if source_inputs is None else LocalSourceFacts(source_inputs=source_inputs)
        )
        self.checkouts = CheckoutFacts()
        self.python_target = PythonTargetFacts()
        self.pytest_config = PytestConfigFacts()
        self.parametrize_readers = ParametrizeReaderFacts()
        self.generated_paths = GeneratedPathFacts()
        self.nominal_project = NominalProjectFacts(self.generated_paths)
        self.feature_flags = FeatureFlagFacts()
        self.vendor_boundaries = VendorBoundaryFacts()
