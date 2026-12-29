
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from app.models.job_execution import (
    JobExecution,
    ExecutionStatus,
    ExecutionSummary,
    ExecutionOutputs,
    ExecutionOutputFile,
    is_valid_transition,
)

from app.services.execution_repository import (
    ExecutionSnapshot,
    ExecutionConflictError,
)

from app.execution.workspace_manager import (
    WorkspaceManager,
    WorkspaceError,
    WorkspaceNotFoundError,
    ExecutionWorkspace,
)

from app.execution.docker_runner import (
    DockerRunner,
    DockerExecutionResult,
    DockerCommunicationError,
)

from app.execution.result_persistence import (
    ResultPersistence,
    ResultPersistenceError,
)

from app.execution.orchestrator import (
    ExecutionOrchestrator,
    OrchestratorStateError,
)


CHECKSUM = "a" * 64
INPUT_CHECKSUM = "b" * 64
CONTAINER_ID = "c" * 64


# ============================================================
# Test fixtures
# ============================================================

def make_execution():

    now = datetime.now(timezone.utc)

    return JobExecution.model_validate({
        "execution_id": uuid4(),
        "name": "Orchestrator test",
        "description": "R6 lifecycle test",
        "artifact": {
            "artifact_id": uuid4(),
            "version": 1,
        },
        "artifact_checksum": CHECKSUM,
        "source": {
            "source_id": uuid4(),
            "version": 1,
        },
        "target": {
            "target_id": uuid4(),
            "version": 1,
        },
        "mapping": {
            "mapping_id": uuid4(),
            "version": 1,
        },
        "input": {
            "bucket": "test-bucket",
            "key": "raw/test.ndjson",
            "size_bytes": 5014,
            "etag": '"test-etag"',
            "last_modified": now,
        },
        "runtime": {
            "docker_image": "apache/spark:3.5.0-python3",
            "spark_version": "3.5.0",
            "spark_master": "local[2]",
            "docker_cpus": 2,
            "docker_memory": "3g",
            "driver_memory": "1g",
            "timeout_seconds": 600,
            "container_name": "spark-runtime",
        },
        "status": "QUEUED",
        "created_at": now,
        "updated_at": now,
    })


def make_output_file(key, content_type):

    return ExecutionOutputFile(
        key=key,
        size_bytes=100,
        checksum=CHECKSUM,
        content_type=content_type,
    )


# ============================================================
# In-memory repository
# ============================================================

class FakeExecutionRepository:

    def __init__(self, execution):

        self.execution = execution
        self.revision = 1
        self.history = [execution]
        self.fail_next_update = False

    @property
    def etag(self):

        return f'"revision-{self.revision}"'

    def get_execution_snapshot(self, execution_id):

        if str(execution_id) != str(
            self.execution.execution_id
        ):
            raise AssertionError("Unexpected execution ID.")

        return ExecutionSnapshot(
            execution=self.execution,
            etag=self.etag,
        )

    def update_execution(
        self,
        execution,
        *,
        expected_etag,
    ):

        if self.fail_next_update:

            self.fail_next_update = False

            raise ExecutionConflictError(
                "Simulated conditional update conflict."
            )

        if expected_etag != self.etag:

            raise ExecutionConflictError(
                "Stale ETag."
            )

        if self.execution.is_terminal:

            raise AssertionError(
                "Terminal metadata cannot be modified."
            )

        if execution.status != self.execution.status:

            if not is_valid_transition(
                self.execution.status,
                execution.status,
            ):

                raise AssertionError(
                    "Invalid execution transition."
                )

        if execution.updated_at <= self.execution.updated_at:

            raise AssertionError(
                "Non-increasing update timestamp."
            )

        self.execution = execution
        self.revision += 1
        self.history.append(execution)

        return self.get_execution_snapshot(
            execution.execution_id
        )

    def request_cancellation(self):

        payload = self.execution.model_dump(
            mode="python"
        )

        payload["cancel_requested"] = True

        payload["updated_at"] = max(
            datetime.now(timezone.utc),
            self.execution.updated_at
            + timedelta(microseconds=1),
        )

        execution = JobExecution.model_validate(
            payload
        )

        return self.update_execution(
            execution,
            expected_etag=self.etag,
        )


# ============================================================
# Orchestrator tests
# ============================================================

class TestExecutionOrchestrator(unittest.TestCase):

    def setUp(self):

        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.initial = make_execution()

        self.execution_id = (
            self.initial.execution_id
        )

        self.repository = FakeExecutionRepository(
            self.initial
        )

        self.workspace_manager = Mock(
            spec=WorkspaceManager
        )

        self.docker_runner = Mock(
            spec=DockerRunner
        )

        self.result_persistence = Mock(
            spec=ResultPersistence
        )

        self.workspace = ExecutionWorkspace(
            execution_id=self.execution_id,
            root=Path(self.temp.name)
            / str(self.execution_id),
        )

        self.workspace.logs_dir.mkdir(
            parents=True
        )

        self.workspace.log_path.write_text(
            "Test Spark execution log.",
            encoding="utf-8",
        )

        self.runtime = SimpleNamespace(
            running=True,
            container_id=CONTAINER_ID,
            container_name="spark-runtime",
            docker_image=(
                "apache/spark:3.5.0-python3"
            ),
        )

        self.staged = SimpleNamespace(
            workspace=self.workspace,
            artifact_checksum=CHECKSUM,
            artifact_size_bytes=40433,
            input_checksum=INPUT_CHECKSUM,
            input_size_bytes=5014,
        )

        self.summary = ExecutionSummary(
            input_count=10,
            accepted_count=6,
            rejected_count=4,
        )

        prefix = f"processed/{self.execution_id}"

        self.outputs = ExecutionOutputs(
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

        self.log_file = make_output_file(
            f"metadata/job_executions/"
            f"{self.execution_id}/execution.log",
            "text/plain; charset=utf-8",
        )

        self.consolidated = SimpleNamespace(
            summary=self.summary,
        )

        self.persisted = SimpleNamespace(
            summary=self.summary,
            outputs=self.outputs,
            log_file=self.log_file,
        )

        self.workspace_manager.prepare_execution.return_value = (
            self.staged
        )

        self.workspace_manager.get_workspace.return_value = (
            self.workspace
        )

        self.workspace_manager.cleanup_workspace.return_value = (
            True
        )

        self.docker_runner.inspect_runtime.return_value = (
            self.runtime
        )

        self.docker_runner.execute.return_value = (
            self.make_docker_result()
        )

        self.result_persistence.consolidate_results.return_value = (
            self.consolidated
        )

        self.result_persistence.persist_consolidated_results.return_value = (
            self.persisted
        )

        self.result_persistence.persist_execution_log.return_value = (
            self.log_file
        )

        self.orchestrator = ExecutionOrchestrator(
            repository=self.repository,
            workspace_manager=self.workspace_manager,
            docker_runner=self.docker_runner,
            result_persistence=self.result_persistence,
        )

    def make_docker_result(
        self,
        *,
        exit_code=0,
        docker_exit_code=0,
        timed_out=False,
        cancelled=False,
        execution_id=None,
        container_id=CONTAINER_ID,
    ):

        now = datetime.now(timezone.utc)

        return DockerExecutionResult(
            execution_id=(
                execution_id
                if execution_id is not None
                else self.execution_id
            ),
            container_id=container_id,
            container_name="spark-runtime",
            exit_code=exit_code,
            docker_exit_code=docker_exit_code,
            started_at=now,
            finished_at=now + timedelta(seconds=1),
            duration_seconds=1.0,
            log_path=self.workspace.log_path,
            timed_out=timed_out,
            cancelled=cancelled,
        )

    def execute(self):

        return self.orchestrator.execute(
            self.execution_id
        )

    def assert_failed(self, result, code=None):

        self.assertEqual(
            result.status,
            ExecutionStatus.FAILED,
        )

        self.assertIsNotNone(result.failure)
        self.assertIsNotNone(result.finished_at)
        self.assertIsNone(result.outputs)

        if code is not None:

            self.assertEqual(
                result.failure.code,
                code,
            )

        self.workspace_manager.cleanup_workspace.assert_not_called()

    # ========================================================
    # Successful execution
    # ========================================================

    def test_01_successful_execution(self):

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.SUCCEEDED,
        )

        self.assertEqual(
            result.summary,
            self.summary,
        )

        self.assertEqual(
            result.outputs,
            self.outputs,
        )

        self.assertEqual(
            result.log_file,
            self.log_file,
        )

        self.assertIsNone(result.failure)

    def test_02_complete_state_sequence(self):

        self.execute()

        statuses = [
            execution.status
            for execution in self.repository.history
        ]

        self.assertEqual(
            statuses,
            [
                ExecutionStatus.QUEUED,
                ExecutionStatus.PREPARING,
                ExecutionStatus.RUNNING,
                ExecutionStatus.PERSISTING,
                ExecutionStatus.PERSISTING,
                ExecutionStatus.SUCCEEDED,
            ],
        )

    def test_03_input_checksum_persisted(self):

        result = self.execute()

        self.assertEqual(
            result.input.checksum,
            INPUT_CHECKSUM,
        )

    def test_04_container_identity_persisted(self):

        result = self.execute()

        self.assertEqual(
            result.runtime.container_id,
            CONTAINER_ID,
        )

    def test_05_provenance_preserved(self):

        result = self.execute()

        for field in (
            "artifact",
            "artifact_checksum",
            "source",
            "target",
            "mapping",
            "created_at",
            "execution_id",
        ):

            self.assertEqual(
                getattr(result, field),
                getattr(self.initial, field),
            )

    def test_06_timestamps_monotonic(self):

        result = self.execute()

        history = self.repository.history

        for previous, current in zip(
            history,
            history[1:],
        ):

            self.assertGreater(
                current.updated_at,
                previous.updated_at,
            )

        self.assertLessEqual(
            result.created_at,
            result.started_at,
        )

        self.assertLessEqual(
            result.started_at,
            result.finished_at,
        )

        self.assertLessEqual(
            result.finished_at,
            result.updated_at,
        )

    def test_07_summary_committed_before_upload(self):

        def persist(execution, workspace, consolidated):

            self.assertEqual(
                self.repository.execution.status,
                ExecutionStatus.PERSISTING,
            )

            self.assertEqual(
                self.repository.execution.summary,
                self.summary,
            )

            self.assertIsNone(
                self.repository.execution.outputs
            )

            return self.persisted

        self.result_persistence.persist_consolidated_results.side_effect = (
            persist
        )

        self.execute()

    def test_08_cleanup_after_success_commit(self):

        def cleanup(execution_id):

            self.assertEqual(
                self.repository.execution.status,
                ExecutionStatus.SUCCEEDED,
            )

            self.assertIsNotNone(
                self.repository.execution.outputs
            )

            return True

        self.workspace_manager.cleanup_workspace.side_effect = (
            cleanup
        )

        self.execute()

        self.workspace_manager.cleanup_workspace.assert_called_once_with(
            self.execution_id
        )

    def test_09_rejected_records_do_not_fail_job(self):

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.SUCCEEDED,
        )

        self.assertEqual(
            result.summary.rejected_count,
            4,
        )

    # ========================================================
    # Preparation failures
    # ========================================================

    def test_10_workspace_preparation_failure(self):

        self.workspace_manager.prepare_execution.side_effect = (
            WorkspaceError("Download failed.")
        )

        result = self.execute()

        self.assert_failed(
            result,
            "PREPARATION_FAILED",
        )

        self.assertEqual(
            result.failure.stage,
            ExecutionStatus.PREPARING,
        )

        self.docker_runner.execute.assert_not_called()

    def test_11_container_not_running(self):

        self.runtime.running = False

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

        self.docker_runner.execute.assert_not_called()

    def test_12_wrong_docker_image(self):

        self.runtime.docker_image = "wrong-image"

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

    def test_13_wrong_container_name(self):

        self.runtime.container_name = "wrong-container"

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

    def test_14_artifact_checksum_mismatch(self):

        self.staged.artifact_checksum = "d" * 64

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

        self.docker_runner.execute.assert_not_called()

    def test_15_input_size_mismatch(self):

        self.staged.input_size_bytes = 999

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

    def test_16_container_replaced_during_staging(self):

        replacement = SimpleNamespace(
            running=True,
            container_id="d" * 64,
            container_name="spark-runtime",
            docker_image=self.runtime.docker_image,
        )

        self.docker_runner.inspect_runtime.side_effect = [
            self.runtime,
            replacement,
        ]

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

        self.docker_runner.execute.assert_not_called()

    # ========================================================
    # Spark failures
    # ========================================================

    def test_17_spark_nonzero_exit(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                exit_code=1,
                docker_exit_code=1,
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "SPARK_EXECUTION_FAILED",
        )

        self.assertEqual(
            result.failure.exit_code,
            1,
        )

        self.assertEqual(
            result.failure.stage,
            ExecutionStatus.RUNNING,
        )

        self.result_persistence.consolidate_results.assert_not_called()

    def test_18_spark_timeout(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                exit_code=-15,
                docker_exit_code=143,
                timed_out=True,
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "SPARK_TIMEOUT",
        )

    def test_19_unconfirmed_termination(self):

        self.docker_runner.execute.side_effect = (
            DockerCommunicationError(
                "Container termination unconfirmed."
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "SPARK_TERMINATION_UNCONFIRMED",
        )

        self.result_persistence.persist_execution_log.assert_not_called()

    def test_20_wrong_docker_result_identity(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                execution_id=uuid4(),
            )
        )

        result = self.execute()

        self.assert_failed(result)

        self.result_persistence.consolidate_results.assert_not_called()

    def test_21_wrong_docker_result_container(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                container_id="d" * 64,
            )
        )

        result = self.execute()

        self.assert_failed(result)

    # ========================================================
    # Cancellation
    # ========================================================

    def test_22_cancel_before_preparation(self):

        self.repository.request_cancellation()

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.CANCELLED,
        )

        self.assertTrue(
            result.cancel_requested
        )

        self.assertIsNone(result.started_at)
        self.assertIsNone(result.failure)

        self.workspace_manager.prepare_execution.assert_not_called()
        self.docker_runner.execute.assert_not_called()

    def test_23_cancel_during_preparation(self):

        def prepare(execution):

            self.repository.request_cancellation()

            return self.staged

        self.workspace_manager.prepare_execution.side_effect = (
            prepare
        )

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.CANCELLED,
        )

        self.docker_runner.execute.assert_not_called()

        self.workspace_manager.cleanup_workspace.assert_not_called()

    def test_24_cancel_during_spark(self):

        def run(execution, workspace):

            self.repository.request_cancellation()

            return self.make_docker_result(
                exit_code=-15,
                docker_exit_code=143,
                cancelled=True,
            )

        self.docker_runner.execute.side_effect = run

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.CANCELLED,
        )

        self.assertIsNone(result.failure)

        self.result_persistence.consolidate_results.assert_not_called()

    def test_25_cancel_after_spark_success(self):

        def run(execution, workspace):

            self.repository.request_cancellation()

            return self.make_docker_result()

        self.docker_runner.execute.side_effect = run

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.CANCELLED,
        )

        self.result_persistence.consolidate_results.assert_not_called()

    def test_26_unrequested_docker_cancellation(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                exit_code=-15,
                docker_exit_code=143,
                cancelled=True,
            )
        )

        result = self.execute()

        self.assert_failed(result)

        self.assertFalse(
            result.cancel_requested
        )

    def test_27_cancel_with_unconfirmed_termination(self):

        def run(execution, workspace):

            self.repository.request_cancellation()

            raise DockerCommunicationError(
                "Unable to confirm termination."
            )

        self.docker_runner.execute.side_effect = run

        result = self.execute()

        self.assert_failed(
            result,
            "SPARK_TERMINATION_UNCONFIRMED",
        )

        self.assertTrue(
            result.cancel_requested
        )

    # ========================================================
    # Persistence failures
    # ========================================================

    def test_28_consolidation_failure(self):

        self.result_persistence.consolidate_results.side_effect = (
            ResultPersistenceError(
                "Record count mismatch."
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "RESULT_PERSISTENCE_FAILED",
        )

        self.assertIsNone(result.summary)

        self.assertEqual(
            result.failure.stage,
            ExecutionStatus.PERSISTING,
        )

    def test_29_upload_failure_retains_summary(self):

        self.result_persistence.persist_consolidated_results.side_effect = (
            ResultPersistenceError(
                "S3 upload failed."
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "RESULT_PERSISTENCE_FAILED",
        )

        self.assertEqual(
            result.summary,
            self.summary,
        )

    def test_30_persisted_summary_mismatch(self):

        self.persisted.summary = ExecutionSummary(
            input_count=10,
            accepted_count=7,
            rejected_count=3,
        )

        result = self.execute()

        self.assert_failed(
            result,
            "EXECUTION_INTEGRITY_FAILED",
        )

        self.assertEqual(
            result.summary,
            self.summary,
        )

    # ========================================================
    # Diagnostic logs
    # ========================================================

    def test_31_failure_log_persisted(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                exit_code=1,
                docker_exit_code=1,
            )
        )

        result = self.execute()

        self.assert_failed(result)

        self.assertEqual(
            result.log_file,
            self.log_file,
        )

        self.result_persistence.persist_execution_log.assert_called_once()

    def test_32_log_failure_preserves_original_error(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                exit_code=1,
                docker_exit_code=1,
            )
        )

        self.result_persistence.persist_execution_log.side_effect = (
            ResultPersistenceError(
                "Diagnostic upload failed."
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "SPARK_EXECUTION_FAILED",
        )

        self.assertIsNone(result.log_file)

    def test_33_missing_workspace_during_failure(self):

        self.workspace_manager.prepare_execution.side_effect = (
            WorkspaceError(
                "Workspace creation failed."
            )
        )

        self.workspace_manager.get_workspace.side_effect = (
            WorkspaceNotFoundError(
                "Workspace does not exist."
            )
        )

        result = self.execute()

        self.assert_failed(
            result,
            "PREPARATION_FAILED",
        )

        self.assertIsNone(result.log_file)

    # ========================================================
    # Duplicate execution and metadata conflicts
    # ========================================================

    def test_34_terminal_execution_not_rerun(self):

        first = self.execute()
        second = self.execute()

        self.assertEqual(first, second)

        self.docker_runner.execute.assert_called_once()

        self.workspace_manager.prepare_execution.assert_called_once()

    def test_35_already_claimed_execution_not_taken_over(self):

        self.orchestrator.begin_preparation(
            self.execution_id
        )

        with self.assertRaises(
            OrchestratorStateError
        ):

            self.execute()

        self.assertEqual(
            self.repository.execution.status,
            ExecutionStatus.PREPARING,
        )

        self.docker_runner.execute.assert_not_called()

    def test_36_failed_claim_does_not_finalize(self):

        self.repository.fail_next_update = True

        with self.assertRaises(
            ExecutionConflictError
        ):

            self.execute()

        self.assertEqual(
            self.repository.execution.status,
            ExecutionStatus.QUEUED,
        )

        self.workspace_manager.prepare_execution.assert_not_called()

    def test_37_failure_commit_conflict_retried(self):

        def run(execution, workspace):

            self.repository.fail_next_update = True

            return self.make_docker_result(
                exit_code=1,
                docker_exit_code=1,
            )

        self.docker_runner.execute.side_effect = run

        result = self.execute()

        self.assert_failed(
            result,
            "SPARK_EXECUTION_FAILED",
        )

        self.docker_runner.execute.assert_called_once()

    def test_38_lost_success_commit_response(self):

        original_update = (
            self.repository.update_execution
        )

        def update(execution, *, expected_etag):

            snapshot = original_update(
                execution,
                expected_etag=expected_etag,
            )

            if execution.status == ExecutionStatus.SUCCEEDED:

                raise RuntimeError(
                    "Response lost after successful commit."
                )

            return snapshot

        self.repository.update_execution = update

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.SUCCEEDED,
        )

        self.workspace_manager.cleanup_workspace.assert_called_once()

    # ========================================================
    # Workspace cleanup
    # ========================================================

    def test_39_cleanup_failure_does_not_invalidate_success(self):

        self.workspace_manager.cleanup_workspace.side_effect = (
            WorkspaceError(
                "Unable to delete workspace."
            )
        )

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.SUCCEEDED,
        )

        self.assertIsNone(result.failure)

    def test_40_workspace_already_absent(self):

        self.workspace_manager.cleanup_workspace.return_value = (
            False
        )

        result = self.execute()

        self.assertEqual(
            result.status,
            ExecutionStatus.SUCCEEDED,
        )

    def test_41_cleanup_retried_for_terminal_success(self):

        self.workspace_manager.cleanup_workspace.side_effect = [
            WorkspaceError(
                "Temporary filesystem error."
            ),
            True,
        ]

        first = self.execute()
        second = self.execute()

        self.assertEqual(first, second)

        self.assertEqual(
            self.workspace_manager.cleanup_workspace.call_count,
            2,
        )

        self.docker_runner.execute.assert_called_once()

    def test_42_failed_execution_workspace_retained(self):

        self.docker_runner.execute.return_value = (
            self.make_docker_result(
                exit_code=1,
                docker_exit_code=1,
            )
        )

        first = self.execute()
        second = self.execute()

        self.assertEqual(first, second)

        self.assert_failed(second)

        self.docker_runner.execute.assert_called_once()


if __name__ == "__main__":

    unittest.main(verbosity=2)
