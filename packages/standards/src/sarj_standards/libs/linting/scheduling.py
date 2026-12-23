from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import FIRST_COMPLETED, FIRST_EXCEPTION, ThreadPoolExecutor, wait
from threading import Event
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.diagnostics import Completion, ExecutionIssue, ToolReport

from .execution_plan import AnalysisPlan, AnalyzeGroup as AnalyzeGroup, GroupKind, GroupTask, analysis_jobs
from .process import (
    ProcessCancelledError,
    current_cancellation,
    initialize_process_cancellation,
    raise_if_cancelled,
)


if TYPE_CHECKING:
    from concurrent.futures import Future
    from pathlib import Path


_MAX_WORKER_EXCEPTION_DETAILS: Final = 8


def analyze_groups(
    root: Path,
    native: AnalyzeGroup,
    external: AnalyzeGroup,
    *,
    jobs: int,
    repository: AnalyzeGroup | None = None,
) -> tuple[ToolReport, ...]:
    validated_jobs = analysis_jobs(jobs)
    plan = AnalysisPlan(GroupTask(GroupKind.NATIVE, native), GroupTask(GroupKind.EXTERNAL, external), validated_jobs)
    repository_task = None if repository is None else GroupTask(GroupKind.REPOSITORY, repository)
    if plan.jobs == 1:
        reports = (*_run_group(plan.native, root), *_run_group(plan.external, root))
        return reports if repository_task is None else (*reports, *_run_group(repository_task, root))
    cancellation = current_cancellation() or Event()
    workers = ThreadPoolExecutor(
        max_workers=2,
        thread_name_prefix="standards",
        initializer=initialize_process_cancellation,
        initargs=(cancellation,),
    )
    submitted: dict[GroupKind, Future[tuple[ToolReport, ...]]] = {}
    try:
        for group in (plan.native, plan.external):
            submitted[group.kind] = workers.submit(_run_group, group, root)
        if repository_task is not None:
            submitted[repository_task.kind] = _submit_repository_group(workers, repository_task, root, submitted)
        reports = _group_reports(submitted)
    except (KeyboardInterrupt, SystemExit) as interruption:
        _finish_interruption(workers, submitted, cancellation, interruption, root)
        raise
    except BaseException as failure:
        cancellation.set()
        try:
            workers.shutdown(wait=True, cancel_futures=True)
        except (KeyboardInterrupt, SystemExit) as interruption:
            _finish_interruption(workers, submitted, cancellation, interruption, root)
            raise
        try:
            _attach_worker_outcomes(failure, submitted, root)
        except BaseException:  # ruff: ignore[catch-exception-or-base-exception] -- preserve the original worker failure if cleanup detail formatting fails or is interrupted.
            failure.add_note("Worker cleanup evidence could not be fully collected; cleanup remains unconfirmed.")
        raise
    else:
        try:
            workers.shutdown(wait=True)
        except (KeyboardInterrupt, SystemExit) as interruption:
            _finish_interruption(workers, submitted, cancellation, interruption, root)
            raise
        return reports


def _submit_repository_group(
    workers: ThreadPoolExecutor,
    task: GroupTask,
    root: Path,
    submitted: Mapping[GroupKind, Future[tuple[ToolReport, ...]]],
) -> Future[tuple[ToolReport, ...]]:
    wait(submitted.values(), return_when=FIRST_COMPLETED)
    _raise_completed_failure(submitted)
    return workers.submit(_run_group, task, root)


def _group_reports(submitted: Mapping[GroupKind, Future[tuple[ToolReport, ...]]]) -> tuple[ToolReport, ...]:
    wait(submitted.values(), return_when=FIRST_EXCEPTION)
    _raise_completed_failure(submitted)
    return tuple(report for future in submitted.values() for report in future.result())


def _raise_completed_failure(submitted: Mapping[GroupKind, Future[tuple[ToolReport, ...]]]) -> None:
    for future in submitted.values():
        if future.done():
            future.result()


def _finish_interruption(
    workers: ThreadPoolExecutor,
    submitted: Mapping[GroupKind, Future[tuple[ToolReport, ...]]],
    cancellation: Event,
    interruption: BaseException,
    root: Path,
) -> None:
    cancellation.set()
    try:
        workers.shutdown(wait=True, cancel_futures=True)
    except BaseException as cleanup_error:  # ruff: ignore[catch-exception-or-base-exception] -- preserve the original caller interruption if joining fails or is interrupted again.
        interruption.add_note("Analysis worker shutdown was interrupted or failed; remaining cleanup is unconfirmed.")
        try:
            _attach_worker_error(interruption, cleanup_error, "worker shutdown", root)
        except BaseException:  # ruff: ignore[catch-exception-or-base-exception] -- malformed custom exception details cannot replace the original interruption.
            interruption.add_note("Worker shutdown failure details could not be fully collected.")
    try:
        _attach_worker_outcomes(interruption, submitted, root)
    except BaseException:  # ruff: ignore[catch-exception-or-base-exception] -- preserve interruption even if formatting fails or collection is interrupted again.
        interruption.add_note("Worker cleanup evidence could not be fully collected; cleanup remains unconfirmed.")


def _attach_worker_outcomes(
    interruption: BaseException,
    submitted: Mapping[GroupKind, Future[tuple[ToolReport, ...]]],
    root: Path,
) -> None:
    for kind, result in submitted.items():
        if not result.done():
            interruption.add_note(f"{kind.value} worker has not completed; its cleanup is unconfirmed.")
            continue
        if not result.cancelled() and (error := result.exception()) is not None:
            _attach_worker_error(interruption, error, f"{kind.value} worker", root)


def _attach_worker_error(interruption: BaseException, error: BaseException, label: str, root: Path) -> None:
    pending = [(label, error)]
    seen = {id(interruption)}
    while pending and len(seen) <= _MAX_WORKER_EXCEPTION_DETAILS:
        current_label, current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if not isinstance(current, ProcessCancelledError):
            message = f"{current_label}: {type(current).__name__}: {current}".replace(str(root), ".")
            interruption.add_note(message)
        if hasattr(  # sarj-noqa: SARJ557 -- Exception notes are optional until add_note is called; preserve available failure details.
            current, "__notes__"
        ):
            for note in current.__notes__:
                interruption.add_note(f"{current_label}: {note}".replace(str(root), "."))
        if current.__context__ is not None:
            pending.append((f"{current_label} context", current.__context__))
        if current.__cause__ is not None:
            pending.append((f"{current_label} cause", current.__cause__))
    if pending:
        interruption.add_note("Additional worker exception-chain detail was truncated after eight distinct exceptions.")


def _run_group(task: GroupTask, root: Path) -> tuple[ToolReport, ...]:
    raise_if_cancelled(current_cancellation())
    try:
        return task.analyze()
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        cancellation = current_cancellation()
        if cancellation is not None and cancellation.is_set():
            raise
        message = f"{type(exc).__name__}: {exc}".replace(str(root), ".")
        issue = ExecutionIssue(task.kind.value, "execution-failure", message)
        return (ToolReport(task.kind.value, Completion.FAILED, issues=(issue,)),)
