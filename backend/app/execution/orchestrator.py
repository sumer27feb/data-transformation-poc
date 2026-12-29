
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.models.job_execution import (
    ExecutionStatus,
    JobExecution,
    ExecutionFailure,
    ExecutionOutputFile,
)

from app.services.execution_repository import (
    ExecutionRepository,
    ExecutionSnapshot,
    ExecutionConflictError,
)

from app.execution.workspace_manager import (
    WorkspaceManager,
    ExecutionWorkspace,
    WorkspaceError,
    WorkspaceNotFoundError,
)

from app.execution.docker_runner import (
    DockerRunner,
    DockerRuntimeInfo,
    DockerExecutionResult,
    DockerRunnerError,
    DockerCommunicationError,
)

from app.execution.result_persistence import (
    ResultPersistence,
    ResultPersistenceError,
)


logger = logging.getLogger(__name__)


# ============================================================
# Orchestrator exceptions
# ============================================================

class ExecutionOrchestratorError(Exception):
    pass


class OrchestratorStateError(ExecutionOrchestratorError):
    pass


class OrchestratorCancellationError(ExecutionOrchestratorError):
    pass


class OrchestratorIntegrityError(ExecutionOrchestratorError):
    pass


class OrchestratorSparkExecutionError(ExecutionOrchestratorError):

    def __init__(
        self,
        message: str,
        *,
        result: DockerExecutionResult,
    ):
        super().__init__(message)
        self.result = result


class OrchestratorTimeoutError(OrchestratorSparkExecutionError):
    pass


# ============================================================
# Internal execution context
# ============================================================

@dataclass(frozen=True)
class PreparedExecution:

    snapshot: ExecutionSnapshot
    workspace: ExecutionWorkspace
    runtime: DockerRuntimeInfo

    @property
    def execution(self) -> JobExecution:
        return self.snapshot.execution


@dataclass(frozen=True)
class CompletedSparkExecution:

    snapshot: ExecutionSnapshot
    workspace: ExecutionWorkspace
    result: DockerExecutionResult

    @property
    def execution(self) -> JobExecution:
        return self.snapshot.execution


# ============================================================
# Execution orchestrator
# ============================================================

class ExecutionOrchestrator:

    def __init__(
        self,
        repository: ExecutionRepository | None = None,
        workspace_manager: WorkspaceManager | None = None,
        docker_runner: DockerRunner | None = None,
        result_persistence: ResultPersistence | None = None,
    ):

        self.repository = (
            repository
            if repository is not None
            else ExecutionRepository()
        )

        self.workspace_manager = (
            workspace_manager
            if workspace_manager is not None
            else WorkspaceManager()
        )

        self.docker_runner = (
            docker_runner
            if docker_runner is not None
            else DockerRunner()
        )

        self.result_persistence = (
            result_persistence
            if result_persistence is not None
            else ResultPersistence()
        )

    # ========================================================
    # Metadata and lifecycle utilities
    # ========================================================

    @staticmethod
    def _next_timestamp(
        execution: JobExecution,
    ) -> datetime:

        now = datetime.now(timezone.utc)

        if now <= execution.updated_at:
            return (
                execution.updated_at
                + timedelta(microseconds=1)
            )

        return now

    def get_snapshot(
        self,
        execution_id: UUID | str,
    ) -> ExecutionSnapshot:

        return self.repository.get_execution_snapshot(
            execution_id
        )

    @staticmethod
    def _require_status(
        execution: JobExecution,
        expected_status: ExecutionStatus,
    ) -> None:

        if execution.status != expected_status:

            raise OrchestratorStateError(
                f"Execution {execution.execution_id} "
                f"must be in {expected_status.value} "
                f"state, but is currently in "
                f"{execution.status.value} state."
            )

    @staticmethod
    def _check_cancellation(
        execution: JobExecution,
    ) -> None:

        if execution.cancel_requested:

            raise OrchestratorCancellationError(
                f"Cancellation has been requested "
                f"for execution {execution.execution_id}."
            )

    def _update_execution(
        self,
        snapshot: ExecutionSnapshot,
        **changes,
    ) -> ExecutionSnapshot:

        current = snapshot.execution

        payload = current.model_dump(
            mode="python"
        )

        payload.update(changes)

        updated_at = self._next_timestamp(
            current
        )

        for field in (
            "started_at",
            "finished_at",
        ):

            timestamp = payload.get(field)

            if (
                timestamp is not None
                and timestamp > updated_at
            ):
                updated_at = timestamp

        payload["updated_at"] = updated_at

        # Reconstruct the complete model to ensure
        # all Pydantic validators are executed.

        updated = JobExecution.model_validate(
            payload
        )

        return self.repository.update_execution(
            updated,
            expected_etag=snapshot.etag,
        )

    # ========================================================
    # Phase 1: Execution preparation
    # ========================================================

    def begin_preparation(
        self,
        execution_id: UUID | str,
    ) -> ExecutionSnapshot:

        snapshot = self.get_snapshot(
            execution_id
        )

        execution = snapshot.execution

        self._require_status(
            execution,
            ExecutionStatus.QUEUED,
        )

        self._check_cancellation(
            execution
        )

        started_at = self._next_timestamp(
            execution
        )

        return self._update_execution(
            snapshot,
            status=ExecutionStatus.PREPARING,
            started_at=started_at,
        )

    def _refresh_preparation(
        self,
        execution_id: UUID | str,
    ) -> ExecutionSnapshot:

        snapshot = self.get_snapshot(
            execution_id
        )

        self._require_status(
            snapshot.execution,
            ExecutionStatus.PREPARING,
        )

        self._check_cancellation(
            snapshot.execution
        )

        return snapshot

    def prepare_runtime(
        self,
        execution: JobExecution,
    ) -> DockerRuntimeInfo:

        self._require_status(
            execution,
            ExecutionStatus.PREPARING,
        )

        self._check_cancellation(
            execution
        )

        runtime = self.docker_runner.inspect_runtime()

        if not runtime.running:

            raise OrchestratorIntegrityError(
                "The configured Spark container "
                "is not running."
            )

        if (
            runtime.container_name
            != execution.runtime.container_name
        ):

            raise OrchestratorIntegrityError(
                "Docker container name does not "
                "match execution metadata."
            )

        if (
            runtime.docker_image
            != execution.runtime.docker_image
        ):

            raise OrchestratorIntegrityError(
                "Docker image does not match "
                "execution metadata."
            )

        if (
            execution.runtime.container_id is not None
            and execution.runtime.container_id
            != runtime.container_id
        ):

            raise OrchestratorIntegrityError(
                "Docker container identity has changed."
            )

        self.docker_runner.verify_workspace_mount(
            runtime
        )

        return runtime

    def prepare_execution(
        self,
        execution_id: UUID | str,
    ) -> PreparedExecution:

        snapshot = self.begin_preparation(
            execution_id
        )

        return self.prepare_claimed_execution(
            snapshot
        )

    def prepare_claimed_execution(
        self,
        snapshot: ExecutionSnapshot,
    ) -> PreparedExecution:

        execution = snapshot.execution
        execution_id = execution.execution_id

        self._require_status(
            execution,
            ExecutionStatus.PREPARING,
        )

        self._check_cancellation(
            execution
        )

        # Step 1:
        # Verify the externally managed Docker runtime.

        runtime = self.prepare_runtime(
            execution
        )

        # Step 2:
        # Check cancellation before staging files.

        snapshot = self._refresh_preparation(
            execution_id
        )

        execution = snapshot.execution

        # Step 3:
        # Download artifact and source data from S3.

        staged = (
            self.workspace_manager.prepare_execution(
                execution
            )
        )

        workspace = staged.workspace

        # Step 4:
        # Verify staged workspace identity and integrity.

        if workspace.execution_id != execution_id:

            raise OrchestratorIntegrityError(
                "Prepared workspace identity "
                "does not match execution metadata."
            )

        if (
            staged.artifact_checksum
            != execution.artifact_checksum
        ):

            raise OrchestratorIntegrityError(
                "Staged artifact checksum "
                "does not match execution metadata."
            )

        if (
            staged.input_size_bytes
            != execution.input.size_bytes
        ):

            raise OrchestratorIntegrityError(
                "Staged input size does not "
                "match execution metadata."
            )

        # Step 5:
        # Refresh metadata after staging.

        snapshot = self._refresh_preparation(
            execution_id
        )

        execution = snapshot.execution

        # Step 6:
        # Verify the container was not replaced
        # while the files were being downloaded.

        current_runtime = (
            self.docker_runner.inspect_runtime()
        )

        if (
            current_runtime.container_id
            != runtime.container_id
        ):

            raise OrchestratorIntegrityError(
                "Spark container identity changed "
                "during execution preparation."
            )

        # Step 7:
        # Populate verified input checksum.

        input_payload = execution.input.model_dump(
            mode="python"
        )

        input_payload["checksum"] = (
            staged.input_checksum
        )

        # Step 8:
        # Bind execution to the verified container.

        runtime_payload = execution.runtime.model_dump(
            mode="python"
        )

        runtime_payload["container_id"] = (
            current_runtime.container_id
        )

        # Step 9:
        # Atomically transition PREPARING -> RUNNING.

        snapshot = self._update_execution(
            snapshot,
            status=ExecutionStatus.RUNNING,
            input=input_payload,
            runtime=runtime_payload,
        )

        return PreparedExecution(
            snapshot=snapshot,
            workspace=workspace,
            runtime=current_runtime,
        )

    # ========================================================
    # Phase 2: Spark execution
    # ========================================================

    def _refresh_running(
        self,
        execution_id: UUID | str,
    ) -> ExecutionSnapshot:

        snapshot = self.get_snapshot(
            execution_id
        )

        self._require_status(
            snapshot.execution,
            ExecutionStatus.RUNNING,
        )

        return snapshot

    @staticmethod
    def _validate_docker_result(
        prepared: PreparedExecution,
        result: DockerExecutionResult,
    ) -> None:

        execution = prepared.execution

        if result.execution_id != execution.execution_id:

            raise OrchestratorIntegrityError(
                "Docker execution result identity "
                "does not match execution metadata."
            )

        if (
            result.container_id
            != execution.runtime.container_id
        ):

            raise OrchestratorIntegrityError(
                "Docker execution result container ID "
                "does not match execution metadata."
            )

        if (
            result.container_name
            != execution.runtime.container_name
        ):

            raise OrchestratorIntegrityError(
                "Docker execution result container name "
                "does not match execution metadata."
            )

        if result.log_path != prepared.workspace.log_path:

            raise OrchestratorIntegrityError(
                "Docker execution result log path "
                "does not match the execution workspace."
            )

        if result.duration_seconds < 0:

            raise OrchestratorIntegrityError(
                "Docker execution returned "
                "an invalid execution duration."
            )

        if result.finished_at < result.started_at:

            raise OrchestratorIntegrityError(
                "Docker execution returned "
                "invalid execution timestamps."
            )

    def _validate_spark_outcome(
        self,
        snapshot: ExecutionSnapshot,
        result: DockerExecutionResult,
    ) -> None:

        execution = snapshot.execution

        # A timeout is a failure, not a cancellation.

        if result.timed_out:

            raise OrchestratorTimeoutError(
                f"Spark execution exceeded the "
                f"configured timeout of "
                f"{execution.runtime.timeout_seconds} "
                "seconds.",
                result=result,
            )

        # Cancellation must correspond to an
        # accepted, persisted cancellation request.

        if result.cancelled:

            if not execution.cancel_requested:

                raise OrchestratorIntegrityError(
                    "Docker execution was cancelled "
                    "without a persisted cancellation "
                    "request."
                )

            raise OrchestratorCancellationError(
                f"Spark execution "
                f"{execution.execution_id} "
                "was cancelled."
            )

        if not result.succeeded:

            raise OrchestratorSparkExecutionError(
                f"Spark execution failed. "
                f"Spark exit code: {result.exit_code}. "
                f"Docker exit code: "
                f"{result.docker_exit_code}.",
                result=result,
            )

        # Cancellation may have been requested
        # immediately before Spark completed.

        self._check_cancellation(
            execution
        )

    def execute_spark(
        self,
        prepared: PreparedExecution,
    ) -> CompletedSparkExecution:

        execution_id = (
            prepared.execution.execution_id
        )

        # Step 1:
        # Refresh metadata before invoking Docker.

        snapshot = self._refresh_running(
            execution_id
        )

        execution = snapshot.execution

        self._check_cancellation(
            execution
        )

        # Step 2:
        # Verify workspace identity.

        if prepared.workspace.execution_id != execution_id:

            raise OrchestratorIntegrityError(
                "Prepared workspace identity "
                "does not match the execution."
            )

        # Step 3:
        # Verify container identity.

        if (
            execution.runtime.container_id
            != prepared.runtime.container_id
        ):

            raise OrchestratorIntegrityError(
                "Prepared Docker runtime identity "
                "does not match execution metadata."
            )

        # Step 4:
        # Execute the generated PySpark artifact.
        #
        # DockerRunner owns process execution,
        # timeout handling and logging.

        result = self.docker_runner.execute(
            execution,
            prepared.workspace,
        )

        # Step 5:
        # Validate returned execution result.

        self._validate_docker_result(
            prepared,
            result,
        )

        # Step 6:
        # Refresh metadata after Spark completion.

        snapshot = self._refresh_running(
            execution_id
        )

        # Step 7:
        # Interpret the execution outcome.

        self._validate_spark_outcome(
            snapshot,
            result,
        )

        # Step 8:
        # Transition RUNNING -> PERSISTING.

        try:

            snapshot = self._update_execution(
                snapshot,
                status=ExecutionStatus.PERSISTING,
            )

        except ExecutionConflictError:

            latest = self.get_snapshot(
                execution_id
            )

            self._check_cancellation(
                latest.execution
            )

            raise

        return CompletedSparkExecution(
            snapshot=snapshot,
            workspace=prepared.workspace,
            result=result,
        )

    # ========================================================
    # Phase 3: Result persistence
    # ========================================================

    def persist_results(
        self,
        completed: CompletedSparkExecution,
    ) -> JobExecution:

        execution_id = (
            completed.execution.execution_id
        )

        snapshot = self.get_snapshot(
            execution_id
        )

        execution = snapshot.execution

        self._require_status(
            execution,
            ExecutionStatus.PERSISTING,
        )

        self._check_cancellation(
            execution
        )

        # Step 1:
        # Verify execution, workspace and runtime identity.

        if completed.workspace.execution_id != execution_id:

            raise OrchestratorIntegrityError(
                "Completed Spark workspace identity "
                "does not match execution metadata."
            )

        if completed.result.execution_id != execution_id:

            raise OrchestratorIntegrityError(
                "Spark result identity does not "
                "match execution metadata."
            )

        if (
            completed.result.container_id
            != execution.runtime.container_id
        ):

            raise OrchestratorIntegrityError(
                "Spark result container identity "
                "does not match execution metadata."
            )

        if not completed.result.succeeded:

            raise OrchestratorStateError(
                "Results cannot be persisted "
                "for an unsuccessful Spark execution."
            )

        # Step 2:
        # Consolidate Spark partitions and reconcile counts.

        consolidated = (
            self.result_persistence.consolidate_results(
                execution,
                completed.workspace,
            )
        )

        # Step 3:
        # Persist verified summary before uploading files.

        snapshot = self._update_execution(
            snapshot,
            summary=consolidated.summary,
        )

        execution = snapshot.execution

        # Step 4:
        # Upload and verify all result files and logs.

        persisted = (
            self.result_persistence
            .persist_consolidated_results(
                execution,
                completed.workspace,
                consolidated,
            )
        )

        # Step 5:
        # Verify persisted summary consistency.

        if persisted.summary != execution.summary:

            raise OrchestratorIntegrityError(
                "Persisted result summary does not "
                "match the verified execution summary."
            )

        # Step 6:
        # Generate terminal timestamp.

        finished_at = self._next_timestamp(
            execution
        )

        # Step 7:
        # Commit PERSISTING -> SUCCEEDED.
        #
        # This metadata update is the authoritative
        # completion marker for the execution.

        snapshot = self._update_execution(
            snapshot,
            status=ExecutionStatus.SUCCEEDED,
            summary=persisted.summary,
            outputs=persisted.outputs,
            log_file=persisted.log_file,
            finished_at=finished_at,
        )

        return snapshot.execution

    # ========================================================
    # Failure classification
    # ========================================================

    @staticmethod
    def _classify_failure(
        exception: Exception,
        stage: ExecutionStatus,
    ) -> tuple[str, int | None]:

        if isinstance(
            exception,
            OrchestratorTimeoutError,
        ):

            return (
                "SPARK_TIMEOUT",
                exception.result.exit_code,
            )

        if isinstance(
            exception,
            OrchestratorSparkExecutionError,
        ):

            return (
                "SPARK_EXECUTION_FAILED",
                exception.result.exit_code,
            )

        if isinstance(
            exception,
            OrchestratorIntegrityError,
        ):

            return (
                "EXECUTION_INTEGRITY_FAILED",
                None,
            )

        if isinstance(
            exception,
            DockerCommunicationError,
        ):

            return (
                "DOCKER_COMMUNICATION_FAILED",
                None,
            )

        if isinstance(
            exception,
            DockerRunnerError,
        ):

            return (
                "DOCKER_RUNTIME_FAILED",
                None,
            )

        if isinstance(
            exception,
            WorkspaceError,
        ):

            return (
                "PREPARATION_FAILED",
                None,
            )

        if isinstance(
            exception,
            ResultPersistenceError,
        ):

            return (
                "RESULT_PERSISTENCE_FAILED",
                None,
            )

        if isinstance(
            exception,
            ExecutionConflictError,
        ):

            return (
                "EXECUTION_METADATA_CONFLICT",
                None,
            )

        if isinstance(
            exception,
            OrchestratorStateError,
        ):

            return (
                "EXECUTION_STATE_INVALID",
                None,
            )

        if isinstance(
            exception,
            OrchestratorCancellationError,
        ):

            return (
                "CANCELLATION_NOT_CONFIRMED",
                None,
            )

        if stage == ExecutionStatus.PREPARING:

            return (
                "PREPARATION_FAILED",
                None,
            )

        if stage == ExecutionStatus.PERSISTING:

            return (
                "RESULT_PERSISTENCE_FAILED",
                None,
            )

        return (
            "INTERNAL_EXECUTION_ERROR",
            None,
        )

    # ========================================================
    # Diagnostic log persistence
    # ========================================================

    def _persist_available_log(
        self,
        execution: JobExecution,
        *,
        termination_confirmed: bool,
    ) -> ExecutionOutputFile | None:

        if execution.log_file is not None:
            return execution.log_file

        if execution.status == ExecutionStatus.QUEUED:
            return None

        # Do not upload logs while Spark may
        # still be writing to the workspace.

        if not termination_confirmed:
            return None

        try:

            workspace = (
                self.workspace_manager.get_workspace(
                    execution.execution_id
                )
            )

            if not workspace.log_path.is_file():
                return None

            return (
                self.result_persistence
                .persist_execution_log(
                    execution,
                    workspace,
                )
            )

        except WorkspaceNotFoundError:

            # Preparation may have failed before
            # the workspace was created.

            return None

        except Exception:

            # Diagnostic persistence is best effort.
            # Preserve the original execution failure.

            logger.exception(
                "Unable to persist diagnostic log "
                "for execution %s.",
                execution.execution_id,
            )

            return None

    # ========================================================
    # Failure and cancellation finalization
    # ========================================================

    def _finalize_unsuccessful_execution(
        self,
        execution_id: UUID | str,
        exception: Exception,
        *,
        termination_confirmed: bool,
    ) -> JobExecution:

        snapshot = self.get_snapshot(
            execution_id
        )

        execution = snapshot.execution

        # A terminal metadata update may have
        # succeeded despite a lost response.

        if execution.is_terminal:
            return execution

        # Persist available diagnostics before
        # committing a terminal state.

        log_file = self._persist_available_log(
            execution,
            termination_confirmed=termination_confirmed,
        )

        # Refresh metadata after diagnostic persistence.

        snapshot = self.get_snapshot(
            execution_id
        )

        # Retry conditional metadata conflicts only.
        # Never repeat Spark execution or output uploads.

        for attempt in range(3):

            execution = snapshot.execution

            if execution.is_terminal:
                return execution

            finished_at = self._next_timestamp(
                execution
            )

            changes = {
                "finished_at": finished_at,
            }

            if (
                execution.log_file is None
                and log_file is not None
            ):

                changes["log_file"] = log_file

            # Cancellation requires a persisted request
            # and confirmed process termination.

            cancelled = (
                isinstance(
                    exception,
                    OrchestratorCancellationError,
                )
                and execution.cancel_requested
                and termination_confirmed
                and execution.status in {
                    ExecutionStatus.QUEUED,
                    ExecutionStatus.PREPARING,
                    ExecutionStatus.RUNNING,
                }
            )

            if cancelled:

                changes["status"] = (
                    ExecutionStatus.CANCELLED
                )

            else:

                code, exit_code = self._classify_failure(
                    exception,
                    execution.status,
                )

                message = (
                    str(exception).strip()
                    or type(exception).__name__
                )

                if not termination_confirmed:

                    code = (
                        "SPARK_TERMINATION_UNCONFIRMED"
                    )

                    message += (
                        " Spark process termination "
                        "could not be confirmed. "
                        "The execution workspace "
                        "has been retained."
                    )

                failure = ExecutionFailure(
                    stage=execution.status,
                    code=code,
                    message=message,
                    exit_code=exit_code,
                    occurred_at=finished_at,
                )

                changes["status"] = (
                    ExecutionStatus.FAILED
                )

                changes["failure"] = failure

            try:

                updated = self._update_execution(
                    snapshot,
                    **changes,
                )

                return updated.execution

            except ExecutionConflictError:

                snapshot = self.get_snapshot(
                    execution_id
                )

                if snapshot.execution.is_terminal:
                    return snapshot.execution

                if attempt == 2:
                    raise

            except Exception:

                # Reconcile an ambiguous terminal
                # metadata update before propagating.

                latest = self.get_snapshot(
                    execution_id
                )

                if latest.execution.is_terminal:
                    return latest.execution

                raise

        raise ExecutionOrchestratorError(
            "Unable to finalize execution."
        )

    
    # ========================================================
    # Successful execution workspace cleanup
    # ========================================================

    def _cleanup_successful_execution(
        self,
        execution: JobExecution,
    ) -> JobExecution:

        # Cleanup is permitted only after
        # successful execution metadata is committed.

        if execution.status != ExecutionStatus.SUCCEEDED:
            return execution

        try:

            removed = (
                self.workspace_manager.cleanup_workspace(
                    execution.execution_id
                )
            )

            if removed:

                logger.info(
                    "Workspace successfully removed "
                    "for execution %s.",
                    execution.execution_id,
                )

            else:

                logger.info(
                    "Workspace already absent "
                    "for execution %s.",
                    execution.execution_id,
                )

        except Exception:

            # Execution results have already been
            # persisted and committed successfully.
            #
            # A local cleanup failure must not
            # invalidate the completed execution.

            logger.exception(
                "Execution %s succeeded, but local "
                "workspace cleanup failed.",
                execution.execution_id,
            )

        return execution


    
    # ========================================================
    # Public execution lifecycle
    # ========================================================

    def execute(
        self,
        execution_id: UUID | str,
    ) -> JobExecution:

        execution_id = UUID(
            str(execution_id)
        )

        snapshot = self.get_snapshot(
            execution_id
        )

        # Never rerun an already terminal execution.
        #
        # For successful executions, cleanup can
        # safely be attempted again.

        if snapshot.execution.is_terminal:

            return self._cleanup_successful_execution(
                snapshot.execution
            )

        # Do not take over an execution already
        # claimed by another invocation.

        self._require_status(
            snapshot.execution,
            ExecutionStatus.QUEUED,
        )

        # Handle cancellation accepted before
        # background execution started.

        if snapshot.execution.cancel_requested:

            return self._finalize_unsuccessful_execution(
                execution_id,
                OrchestratorCancellationError(
                    "Execution was cancelled "
                    "before preparation began."
                ),
                termination_confirmed=True,
            )

        # Claim execution separately from preparation.
        #
        # A failed claim must never finalize an
        # execution owned by another invocation.

        try:

            claimed = self.begin_preparation(
                execution_id
            )

        except (
            ExecutionConflictError,
            OrchestratorCancellationError,
        ):

            latest = self.get_snapshot(
                execution_id
            )

            if latest.execution.is_terminal:

                return self._cleanup_successful_execution(
                    latest.execution
                )

            if (
                latest.execution.status
                == ExecutionStatus.QUEUED
                and latest.execution.cancel_requested
            ):

                return (
                    self._finalize_unsuccessful_execution(
                        execution_id,
                        OrchestratorCancellationError(
                            "Execution was cancelled "
                            "before preparation began."
                        ),
                        termination_confirmed=True,
                    )
                )

            raise

        # No Spark process exists before invocation.

        termination_confirmed = True

        try:

            # ------------------------------------------------
            # Phase 1:
            # PREPARING -> RUNNING
            # ------------------------------------------------

            prepared = self.prepare_claimed_execution(
                claimed
            )

            # ------------------------------------------------
            # Phase 2:
            # RUNNING -> PERSISTING
            # ------------------------------------------------

            termination_confirmed = False

            try:

                completed = self.execute_spark(
                    prepared
                )

                termination_confirmed = True

            except (
                OrchestratorSparkExecutionError,
                OrchestratorCancellationError,
            ):

                # These exceptions represent either
                # pre-launch cancellation checkpoints
                # or confirmed runner outcomes.

                termination_confirmed = True

                raise

            # ------------------------------------------------
            # Phase 3:
            # PERSISTING -> SUCCEEDED
            # ------------------------------------------------

            final_execution = self.persist_results(
                completed
            )

        except Exception as exc:

            logger.exception(
                "Execution %s did not complete "
                "successfully.",
                execution_id,
            )

            # A cancellation request may have won
            # a conditional metadata update race.

            if isinstance(
                exc,
                ExecutionConflictError,
            ):

                latest = self.get_snapshot(
                    execution_id
                )

                if latest.execution.is_terminal:

                    return (
                        self._cleanup_successful_execution(
                            latest.execution
                        )
                    )

                if (
                    latest.execution.cancel_requested
                    and termination_confirmed
                ):

                    exc = OrchestratorCancellationError(
                        "Execution cancellation "
                        "was requested."
                    )

            final_execution = (
                self._finalize_unsuccessful_execution(
                    execution_id,
                    exc,
                    termination_confirmed=(
                        termination_confirmed
                    ),
                )
            )

        # ----------------------------------------------------
        # Phase 4:
        # Post-commit workspace cleanup
        # ----------------------------------------------------

        return self._cleanup_successful_execution(
            final_execution
        )
