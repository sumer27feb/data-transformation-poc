import asyncio
import json
import unittest

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import BackgroundTasks

from app.models.job_execution import (
    JobExecution,
    JobExecutionCreate,
    ExecutionStatus,
    ExecutionFailure,
    ExecutionSummary,
    ExecutionOutputs,
)

from app.services.execution_repository import (
    ExecutionRepository,
    ExecutionSnapshot,
    ExecutionConflictError,
)

from app.execution.workspace_manager import (
    WorkspaceManager,
)

from app.execution.docker_runner import (
    DockerRunner,
)

from app.execution.orchestrator import (
    ExecutionOrchestrator,
)

from app.execution.execution_manager import (
    ExecutionManager,
    ExecutionBusyError,
    ExecutionRuntimeBlockedError,
    ExecutionManagerStateError,
    ExecutionSubmissionError,
    ExecutionCancellationError,
    ExecutionCancellationSignalError,
)

from test_orchestrator import (
    make_execution,
    make_output_file,
    CHECKSUM,
    INPUT_CHECKSUM,
    CONTAINER_ID,
)


MODULE = "app.execution.execution_manager"


# ============================================================
# Test fixtures
# ============================================================

def execution_in_status(
    status,
    *,
    initial=None,
    cancel_requested=False,
    failure_code="TEST_FAILURE",
):

    execution = (
        initial
        if initial is not None
        else make_execution()
    )

    data = execution.model_dump(mode="python")

    now = max(
        datetime.now(timezone.utc),
        execution.updated_at + timedelta(seconds=1),
    )

    data.update(
        status=status,
        updated_at=now,
        cancel_requested=cancel_requested,
    )

    if status in {
        ExecutionStatus.PREPARING,
        ExecutionStatus.RUNNING,
        ExecutionStatus.PERSISTING,
        ExecutionStatus.SUCCEEDED,
    }:

        data["started_at"] = execution.created_at

    if status in {
        ExecutionStatus.RUNNING,
        ExecutionStatus.PERSISTING,
        ExecutionStatus.SUCCEEDED,
    }:

        data["input"]["checksum"] = INPUT_CHECKSUM
        data["runtime"]["container_id"] = CONTAINER_ID

    if status in {
        ExecutionStatus.SUCCEEDED,
        ExecutionStatus.FAILED,
        ExecutionStatus.CANCELLED,
    }:

        data["finished_at"] = now

    if status == ExecutionStatus.FAILED:

        data["failure"] = ExecutionFailure(
            stage=execution.status,
            code=failure_code,
            message="Simulated execution failure.",
            occurred_at=now,
        )

    if status == ExecutionStatus.SUCCEEDED:

        prefix = f"processed/{execution.execution_id}"

        data["summary"] = ExecutionSummary(
            input_count=10,
            accepted_count=6,
            rejected_count=4,
        )

        data["outputs"] = ExecutionOutputs(
            accepted=make_output_file(
                f"{prefix}/accepted.ndjson",
                "application/x-ndjson",
            ),
            rejected=make_output_file(
                f"{prefix}/rejected.ndjson",
                "application/x-ndjson",
            ),
            summary=make_output_file(
                f"{prefix}/summary.json",
                "application/json",
            ),
        )

        data["log_file"] = make_output_file(
            f"metadata/job_executions/"
            f"{execution.execution_id}/execution.log",
            "text/plain",
        )

    return JobExecution.model_validate(data)


# ============================================================
# Execution manager tests
# ============================================================

class TestExecutionManager(unittest.TestCase):

    def setUp(self):

        self.initial = make_execution()

        self.execution_id = self.initial.execution_id

        self.repository = Mock(
            spec=ExecutionRepository
        )

        self.workspace_manager = Mock(
            spec=WorkspaceManager
        )

        self.docker_runner = Mock(
            spec=DockerRunner
        )

        self.orchestrator = Mock(
            spec=ExecutionOrchestrator
        )

        self.manager = ExecutionManager(
            repository=self.repository,
            workspace_manager=self.workspace_manager,
            docker_runner=self.docker_runner,
            orchestrator=self.orchestrator,
        )

        self.artifact = SimpleNamespace(
            artifact_id=self.initial.artifact.artifact_id,
            version=self.initial.artifact.version,
            checksum=self.initial.artifact_checksum,
            source=self.initial.source,
            target=self.initial.target,
            mapping=self.initial.mapping,
            spark_version="3.5.0",
        )

        self.request = JobExecutionCreate(
            name="Execution manager test",
            description="R7 test",
            artifact=self.initial.artifact,
            input_key=self.initial.input.key,
        )

        self.artifact_patch = patch(
            f"{MODULE}.get_artifact",
            return_value=self.artifact,
        )

        self.get_artifact = self.artifact_patch.start()

        self.addCleanup(
            self.artifact_patch.stop
        )

        self.workspace_manager.inspect_input.return_value = (
            self.initial.input
        )

        self.repository.create_execution.side_effect = (
            lambda execution: ExecutionSnapshot(
                execution=execution,
                etag='"created"',
            )
        )

        self.repository.update_execution.side_effect = (
            lambda execution, expected_etag: ExecutionSnapshot(
                execution=execution,
                etag='"updated"',
            )
        )

        self.repository.list_active_executions.return_value = []

        self.repository.list_executions.return_value = []

    def set_snapshot(self, execution):

        self.repository.get_execution_snapshot.return_value = (
            ExecutionSnapshot(
                execution=execution,
                etag='"current"',
            )
        )

        self.repository.get_execution.return_value = execution

    def reserve(self):

        self.manager._reserve_execution_slot(
            self.execution_id
        )

    def assert_available(self):

        self.assertTrue(self.manager.is_available)
        self.assertFalse(self.manager.is_busy)
        self.assertFalse(self.manager.is_blocked)
        self.assertIsNone(
            self.manager.get_active_execution_id()
        )

    def assert_blocked(self):

        self.assertFalse(self.manager.is_available)
        self.assertFalse(self.manager.is_busy)
        self.assertTrue(self.manager.is_blocked)
        self.assertIsNotNone(
            self.manager.get_blocked_reason()
        )

    # ========================================================
    # R7.2 — Execution slot
    # ========================================================

    def test_01_initial_state(self):

        self.assert_available()

    def test_02_reserve_slot(self):

        self.reserve()

        self.assertTrue(self.manager.is_busy)

        self.assertEqual(
            self.manager.get_active_execution_id(),
            self.execution_id,
        )

    def test_03_reject_second_reservation(self):

        self.reserve()

        with self.assertRaises(ExecutionBusyError):

            self.manager._reserve_execution_slot(
                uuid4()
            )

    def test_04_release_slot(self):

        self.reserve()

        self.manager._release_execution_slot(
            self.execution_id
        )

        self.assert_available()

    def test_05_wrong_owner_cannot_release(self):

        self.reserve()

        with self.assertRaises(
            ExecutionManagerStateError
        ):

            self.manager._release_execution_slot(
                uuid4()
            )

        self.assertTrue(self.manager.is_busy)

    def test_06_wrong_owner_assertion(self):

        self.reserve()

        with self.assertRaises(
            ExecutionManagerStateError
        ):

            self.manager._assert_execution_slot_owner(
                uuid4()
            )

    def test_07_block_runtime(self):

        self.manager._block_runtime(
            "Unsafe runtime."
        )

        self.assert_blocked()

        with self.assertRaises(
            ExecutionRuntimeBlockedError
        ):

            self.manager._reserve_execution_slot(
                uuid4()
            )

    def test_08_atomic_block_and_release(self):

        self.reserve()

        self.manager._block_and_release_execution_slot(
            self.execution_id,
            "Termination unconfirmed.",
        )

        self.assert_blocked()

    def test_09_concurrent_reservation(self):

        worker_count = 8

        barrier = Barrier(worker_count)

        def reserve_worker():

            execution_id = uuid4()

            barrier.wait(timeout=10)

            try:

                self.manager._reserve_execution_slot(
                    execution_id
                )

                return execution_id

            except ExecutionBusyError:

                return None

        with ThreadPoolExecutor(
            max_workers=worker_count
        ) as executor:

            results = list(
                executor.map(
                    lambda _: reserve_worker(),
                    range(worker_count),
                )
            )

        winners = [
            result
            for result in results
            if result is not None
        ]

        self.assertEqual(len(winners), 1)

        self.assertEqual(
            self.manager.get_active_execution_id(),
            winners[0],
        )

    # ========================================================
    # R7.3 — Submission metadata
    # ========================================================

    def test_10_create_queued_execution(self):

        execution = (
            self.manager._create_queued_execution(
                self.request
            )
        )

        self.assertEqual(
            execution.status,
            ExecutionStatus.QUEUED,
        )

        self.assertTrue(self.manager.is_busy)

        self.assertEqual(
            execution.execution_id,
            self.manager.get_active_execution_id(),
        )

        self.repository.create_execution.assert_called_once()

    def test_11_artifact_provenance_preserved(self):

        execution = (
            self.manager._create_queued_execution(
                self.request
            )
        )

        self.assertEqual(
            execution.artifact,
            self.initial.artifact,
        )

        self.assertEqual(
            execution.artifact_checksum,
            self.initial.artifact_checksum,
        )

        for field in (
            "source",
            "target",
            "mapping",
            "input",
        ):

            self.assertEqual(
                getattr(execution, field),
                getattr(self.initial, field),
            )

    def test_12_runtime_snapshot(self):

        execution = (
            self.manager._create_queued_execution(
                self.request
            )
        )

        self.assertEqual(
            execution.runtime.spark_version,
            "3.5.0",
        )

        self.assertIsNone(
            execution.runtime.container_id
        )

        self.assertGreater(
            execution.runtime.timeout_seconds,
            0,
        )

    def test_13_artifact_id_mismatch(self):

        self.artifact.artifact_id = uuid4()

        with self.assertRaises(
            ExecutionSubmissionError
        ):

            self.manager._create_queued_execution(
                self.request
            )

        self.assert_available()

        self.repository.create_execution.assert_not_called()

    def test_14_artifact_version_mismatch(self):

        self.artifact.version += 1

        with self.assertRaises(
            ExecutionSubmissionError
        ):

            self.manager._create_queued_execution(
                self.request
            )

        self.assert_available()

    def test_15_artifact_lookup_failure(self):

        self.get_artifact.side_effect = (
            RuntimeError("Artifact unavailable.")
        )

        with self.assertRaises(RuntimeError):

            self.manager._create_queued_execution(
                self.request
            )

        self.assert_available()

    def test_16_input_inspection_failure(self):

        self.workspace_manager.inspect_input.side_effect = (
            RuntimeError("Input unavailable.")
        )

        with self.assertRaises(RuntimeError):

            self.manager._create_queued_execution(
                self.request
            )

        self.assert_available()

        self.repository.create_execution.assert_not_called()

    def test_17_metadata_creation_failure(self):

        self.repository.create_execution.side_effect = (
            RuntimeError("S3 unavailable.")
        )

        with self.assertRaises(RuntimeError):

            self.manager._create_queued_execution(
                self.request
            )

        self.assert_blocked()

    def test_18_reject_concurrent_submission(self):

        self.manager._create_queued_execution(
            self.request
        )

        with self.assertRaises(ExecutionBusyError):

            self.manager._create_queued_execution(
                self.request
            )

        self.repository.create_execution.assert_called_once()

    # ========================================================
    # R7.4 — Background scheduling
    # ========================================================

    def test_19_schedule_background_task(self):

        background_tasks = BackgroundTasks()

        execution = self.manager.submit_execution(
            self.request,
            background_tasks,
        )

        self.assertEqual(
            execution.status,
            ExecutionStatus.QUEUED,
        )

        self.assertEqual(
            len(background_tasks.tasks),
            1,
        )

        self.assertEqual(
            background_tasks.tasks[0].func,
            self.manager.run_execution,
        )

        self.assertEqual(
            background_tasks.tasks[0].args,
            (execution.execution_id,),
        )

        self.orchestrator.execute.assert_not_called()

    def test_20_scheduling_failure_blocks_runtime(self):

        background_tasks = Mock(
            spec=BackgroundTasks
        )

        background_tasks.add_task.side_effect = (
            RuntimeError("Scheduling failed.")
        )

        with self.assertRaises(RuntimeError):

            self.manager.submit_execution(
                self.request,
                background_tasks,
            )

        self.assert_blocked()

    def test_21_successful_background_execution(self):

        self.reserve()

        result = execution_in_status(
            ExecutionStatus.SUCCEEDED,
            initial=self.initial,
        )

        self.orchestrator.execute.return_value = result

        self.set_snapshot(result)

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_available()

    def test_22_safe_failed_execution(self):

        self.reserve()

        result = execution_in_status(
            ExecutionStatus.FAILED,
            initial=self.initial,
        )

        self.orchestrator.execute.return_value = result

        self.set_snapshot(result)

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_available()

    def test_23_cancelled_execution(self):

        self.reserve()

        result = execution_in_status(
            ExecutionStatus.CANCELLED,
            initial=self.initial,
            cancel_requested=True,
        )

        self.orchestrator.execute.return_value = result

        self.set_snapshot(result)

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_available()

    def test_24_unconfirmed_termination(self):

        self.reserve()

        running = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
        )

        result = execution_in_status(
            ExecutionStatus.FAILED,
            initial=running,
            failure_code="SPARK_TERMINATION_UNCONFIRMED",
        )

        self.orchestrator.execute.return_value = result

        self.set_snapshot(result)

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_blocked()

    def test_25_nonterminal_orchestrator_result(self):

        self.reserve()

        self.orchestrator.execute.return_value = (
            self.initial
        )

        self.set_snapshot(self.initial)

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_blocked()

    def test_26_unexpected_orchestrator_exception(self):

        self.reserve()

        self.orchestrator.execute.side_effect = (
            RuntimeError("Unexpected failure.")
        )

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_blocked()

    def test_27_final_metadata_read_failure(self):

        self.reserve()

        result = execution_in_status(
            ExecutionStatus.FAILED,
            initial=self.initial,
        )

        self.orchestrator.execute.return_value = result

        self.repository.get_execution.side_effect = (
            RuntimeError("S3 read failed.")
        )

        self.manager.run_execution(
            self.execution_id
        )

        self.assert_blocked()

    def test_28_wrong_background_execution_owner(self):

        with self.assertRaises(
            ExecutionManagerStateError
        ):

            self.manager.run_execution(
                self.execution_id
            )

        self.orchestrator.execute.assert_not_called()

    def test_29_get_execution(self):

        self.set_snapshot(self.initial)

        result = self.manager.get_execution(
            self.execution_id
        )

        self.assertEqual(result, self.initial)

    def test_30_list_executions(self):

        self.repository.list_executions.return_value = [
            self.initial
        ]

        result = self.manager.list_executions(
            status=ExecutionStatus.QUEUED
        )

        self.assertEqual(
            result,
            [self.initial],
        )

        self.repository.list_executions.assert_called_once_with(
            status=ExecutionStatus.QUEUED
        )

    def test_31_execute_actual_background_callback(self):

        background_tasks = BackgroundTasks()

        execution = self.manager.submit_execution(
            self.request,
            background_tasks,
        )

        result = execution_in_status(
            ExecutionStatus.SUCCEEDED,
            initial=execution,
        )

        self.orchestrator.execute.return_value = result

        self.set_snapshot(result)

        asyncio.run(
            background_tasks()
        )

        self.orchestrator.execute.assert_called_once_with(
            execution.execution_id
        )

        self.assert_available()

    # ========================================================
    # R7.5 — Cancellation
    # ========================================================

    def test_32_cancel_queued_execution(self):

        self.reserve()

        self.set_snapshot(self.initial)

        result = self.manager.cancel_execution(
            self.execution_id
        )

        self.assertTrue(result.cancel_requested)

        self.assertEqual(
            result.status,
            ExecutionStatus.QUEUED,
        )

        self.docker_runner.cancel.assert_not_called()

    def test_33_cancel_preparing_execution(self):

        self.reserve()

        execution = execution_in_status(
            ExecutionStatus.PREPARING,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        result = self.manager.cancel_execution(
            self.execution_id
        )

        self.assertTrue(result.cancel_requested)

        self.assertEqual(
            result.status,
            ExecutionStatus.PREPARING,
        )

        self.docker_runner.cancel.assert_not_called()

    def test_34_cancel_running_execution(self):

        self.reserve()

        execution = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        requested = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=execution,
            cancel_requested=True,
        )

        self.repository.get_execution.return_value = (
            requested
        )

        self.docker_runner.cancel.return_value = True

        result = self.manager.cancel_execution(
            self.execution_id
        )

        self.assertTrue(result.cancel_requested)

        self.docker_runner.cancel.assert_called_once_with(
            self.execution_id
        )

    def test_35_reject_persisting_cancellation(self):

        execution = execution_in_status(
            ExecutionStatus.PERSISTING,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        with self.assertRaises(
            ExecutionCancellationError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

        self.repository.update_execution.assert_not_called()

    def test_36_reject_succeeded_cancellation(self):

        execution = execution_in_status(
            ExecutionStatus.SUCCEEDED,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        with self.assertRaises(
            ExecutionCancellationError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

    def test_37_reject_failed_cancellation(self):

        execution = execution_in_status(
            ExecutionStatus.FAILED,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        with self.assertRaises(
            ExecutionCancellationError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

    def test_38_cancelled_is_idempotent(self):

        execution = execution_in_status(
            ExecutionStatus.CANCELLED,
            initial=self.initial,
            cancel_requested=True,
        )

        self.set_snapshot(execution)

        result = self.manager.cancel_execution(
            self.execution_id
        )

        self.assertEqual(result, execution)

        self.repository.update_execution.assert_not_called()

    def test_39_repeated_queued_cancellation(self):

        self.reserve()

        execution = execution_in_status(
            ExecutionStatus.QUEUED,
            initial=self.initial,
            cancel_requested=True,
        )

        self.set_snapshot(execution)

        result = self.manager.cancel_execution(
            self.execution_id
        )

        self.assertTrue(result.cancel_requested)

        self.repository.update_execution.assert_not_called()

    def test_40_repeated_running_cancellation(self):

        self.reserve()

        execution = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
            cancel_requested=True,
        )

        self.set_snapshot(execution)

        self.manager.cancel_execution(
            self.execution_id
        )

        self.docker_runner.cancel.assert_called_once_with(
            self.execution_id
        )

        self.repository.update_execution.assert_not_called()

    def test_41_cancellation_etag_retry(self):

        self.reserve()

        self.set_snapshot(self.initial)

        def update(execution, expected_etag):

            if self.repository.update_execution.call_count == 1:

                raise ExecutionConflictError(
                    "Simulated conflict."
                )

            return ExecutionSnapshot(
                execution=execution,
                etag='"updated"',
            )

        self.repository.update_execution.side_effect = (
            update
        )

        result = self.manager.cancel_execution(
            self.execution_id
        )

        self.assertTrue(result.cancel_requested)

        self.assertEqual(
            self.repository.update_execution.call_count,
            2,
        )

    def test_42_cancellation_retry_exhausted(self):

        self.reserve()

        self.set_snapshot(self.initial)

        self.repository.update_execution.side_effect = (
            ExecutionConflictError("Conflict.")
        )

        with self.assertRaises(
            ExecutionConflictError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

        self.assertEqual(
            self.repository.update_execution.call_count,
            3,
        )

    def test_43_cancellation_signal_failure(self):

        self.reserve()

        execution = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
            cancel_requested=True,
        )

        self.set_snapshot(execution)

        self.docker_runner.cancel.side_effect = (
            RuntimeError("Docker communication failed.")
        )

        with self.assertRaises(
            ExecutionCancellationSignalError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

        self.assertTrue(self.manager.is_busy)

    def test_44_cancel_execution_without_ownership(self):

        self.set_snapshot(self.initial)

        with self.assertRaises(
            ExecutionManagerStateError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

    def test_45_persisting_wins_cancellation_race(self):

        self.reserve()

        running = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
        )

        persisting = execution_in_status(
            ExecutionStatus.PERSISTING,
            initial=running,
        )

        self.repository.get_execution_snapshot.side_effect = [
            ExecutionSnapshot(
                execution=running,
                etag='"running"',
            ),
            ExecutionSnapshot(
                execution=persisting,
                etag='"persisting"',
            ),
        ]

        self.repository.update_execution.side_effect = (
            ExecutionConflictError("State advanced.")
        )

        with self.assertRaises(
            ExecutionCancellationError
        ):

            self.manager.cancel_execution(
                self.execution_id
            )

        self.docker_runner.cancel.assert_not_called()

    # ========================================================
    # R7.6 — Startup recovery
    # ========================================================

    def test_46_empty_startup_recovery(self):

        result = (
            self.manager.recover_interrupted_executions()
        )

        self.assertEqual(result, [])

        self.assert_available()

    def test_47_recover_queued_execution(self):

        self.set_snapshot(self.initial)

        self.repository.list_active_executions.return_value = [
            self.initial
        ]

        results = (
            self.manager.recover_interrupted_executions()
        )

        self.assertEqual(len(results), 1)

        self.assertEqual(
            results[0].status,
            ExecutionStatus.FAILED,
        )

        self.assertEqual(
            results[0].failure.code,
            "BACKEND_RESTARTED",
        )

        self.assert_available()

    def test_48_recover_preparing_execution(self):

        execution = execution_in_status(
            ExecutionStatus.PREPARING,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        result = (
            self.manager._mark_interrupted_execution_failed(
                self.execution_id
            )
        )

        self.assertEqual(
            result.status,
            ExecutionStatus.FAILED,
        )

        self.assertEqual(
            result.failure.stage,
            ExecutionStatus.PREPARING,
        )

    def test_49_recover_running_execution(self):

        execution = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        result = (
            self.manager._mark_interrupted_execution_failed(
                self.execution_id
            )
        )

        self.assertEqual(
            result.failure.code,
            "SPARK_TERMINATION_UNCONFIRMED",
        )

        self.assertEqual(
            result.runtime.container_id,
            CONTAINER_ID,
        )

    def test_50_recover_persisting_execution(self):

        execution = execution_in_status(
            ExecutionStatus.PERSISTING,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        result = (
            self.manager._mark_interrupted_execution_failed(
                self.execution_id
            )
        )

        self.assertEqual(
            result.failure.code,
            "BACKEND_RESTARTED",
        )

    def test_51_terminal_execution_not_modified(self):

        execution = execution_in_status(
            ExecutionStatus.FAILED,
            initial=self.initial,
        )

        self.set_snapshot(execution)

        result = (
            self.manager._mark_interrupted_execution_failed(
                self.execution_id
            )
        )

        self.assertEqual(result, execution)

        self.repository.update_execution.assert_not_called()

    def test_52_recovery_repository_failure(self):

        self.repository.list_active_executions.side_effect = (
            RuntimeError("S3 unavailable.")
        )

        self.manager.recover_interrupted_executions()

        self.assert_blocked()

    def test_53_recovery_conflict_retry(self):

        self.set_snapshot(self.initial)

        def update(execution, expected_etag):

            if self.repository.update_execution.call_count == 1:

                raise ExecutionConflictError(
                    "Simulated conflict."
                )

            return ExecutionSnapshot(
                execution=execution,
                etag='"updated"',
            )

        self.repository.update_execution.side_effect = (
            update
        )

        result = (
            self.manager._mark_interrupted_execution_failed(
                self.execution_id
            )
        )

        self.assertEqual(
            result.status,
            ExecutionStatus.FAILED,
        )

        self.assertEqual(
            self.repository.update_execution.call_count,
            2,
        )

    # ========================================================
    # Historical container safety
    # ========================================================

    def historical_failure(self):

        running = execution_in_status(
            ExecutionStatus.RUNNING,
            initial=self.initial,
        )

        return execution_in_status(
            ExecutionStatus.FAILED,
            initial=running,
            failure_code="SPARK_TERMINATION_UNCONFIRMED",
        )

    def test_54_historical_unsafe_container(self):

        self.repository.list_executions.return_value = [
            self.historical_failure()
        ]

        with patch.object(
            self.manager,
            "_is_previous_container_stopped",
            return_value=False,
        ):

            self.manager.recover_interrupted_executions()

        self.assert_blocked()

    def test_55_historical_safe_container(self):

        self.repository.list_executions.return_value = [
            self.historical_failure()
        ]

        with patch.object(
            self.manager,
            "_is_previous_container_stopped",
            return_value=True,
        ):

            self.manager.recover_interrupted_executions()

        self.assert_available()

    def test_56_container_inspection_cached(self):

        failure = self.historical_failure()

        self.repository.list_executions.return_value = [
            failure,
            failure,
        ]

        with patch.object(
            self.manager,
            "_is_previous_container_stopped",
            return_value=True,
        ) as inspect:

            self.manager.recover_interrupted_executions()

        inspect.assert_called_once_with(
            CONTAINER_ID
        )

    def test_57_removed_container_is_safe(self):

        with patch(
            f"{MODULE}.subprocess.run",
            return_value=SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="Error: No such container",
            ),
        ):

            result = (
                self.manager._is_previous_container_stopped(
                    CONTAINER_ID
                )
            )

        self.assertTrue(result)

    def test_58_running_container_is_unsafe(self):

        response = [{
            "Id": CONTAINER_ID,
            "State": {
                "Running": True,
                "Restarting": False,
                "Status": "running",
            },
        }]

        with patch(
            f"{MODULE}.subprocess.run",
            return_value=SimpleNamespace(
                returncode=0,
                stdout=json.dumps(response),
                stderr="",
            ),
        ):

            result = (
                self.manager._is_previous_container_stopped(
                    CONTAINER_ID
                )
            )

        self.assertFalse(result)

    def test_59_stopped_container_is_safe(self):

        response = [{
            "Id": CONTAINER_ID,
            "State": {
                "Running": False,
                "Restarting": False,
                "Status": "exited",
            },
        }]

        with patch(
            f"{MODULE}.subprocess.run",
            return_value=SimpleNamespace(
                returncode=0,
                stdout=json.dumps(response),
                stderr="",
            ),
        ):

            result = (
                self.manager._is_previous_container_stopped(
                    CONTAINER_ID
                )
            )

        self.assertTrue(result)

    def test_60_docker_unavailable_is_unsafe(self):

        with patch(
            f"{MODULE}.subprocess.run",
            side_effect=FileNotFoundError(
                "Docker unavailable."
            ),
        ):

            result = (
                self.manager._is_previous_container_stopped(
                    CONTAINER_ID
                )
            )

        self.assertFalse(result)

    def test_61_malformed_docker_response(self):

        with patch(
            f"{MODULE}.subprocess.run",
            return_value=SimpleNamespace(
                returncode=0,
                stdout="invalid json",
                stderr="",
            ),
        ):

            result = (
                self.manager._is_previous_container_stopped(
                    CONTAINER_ID
                )
            )

        self.assertFalse(result)

    # ========================================================
    # R7.7 — Application lifespan
    # ========================================================

    def test_62_application_lifespan(self):

        from app.main import app, lifespan

        manager = Mock(
            spec=ExecutionManager
        )

        manager.recover_interrupted_executions.return_value = []

        manager.is_blocked = False

        manager.get_active_execution_id.return_value = None

        async def check_lifespan():

            async with lifespan(app):

                self.assertIs(
                    app.state.execution_manager,
                    manager,
                )

                manager.recover_interrupted_executions.assert_called_once()

        with patch(
            "app.main.ExecutionManager",
            return_value=manager,
        ) as factory:

            asyncio.run(
                check_lifespan()
            )

        factory.assert_called_once()


if __name__ == "__main__":

    unittest.main(verbosity=2)