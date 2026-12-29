from __future__ import annotations

import logging
import subprocess
import json

from datetime import datetime, timezone, timedelta
from threading import Lock
from uuid import UUID, uuid4

from fastapi import BackgroundTasks

from app.core.config import (
    SPARK_DOCKER_IMAGE,
    SPARK_CONTAINER_NAME,
    SPARK_MASTER,
    SPARK_DOCKER_CPUS,
    SPARK_DOCKER_MEMORY,
    SPARK_DRIVER_MEMORY,
    SPARK_EXECUTION_TIMEOUT_SECONDS,
)

from app.models.job_execution import (
    JobExecution,
    JobExecutionCreate,
    ExecutionRuntime,
    ExecutionStatus,
    ExecutionFailure,
)

from app.services.artifact_service import (
    get_artifact,
)

from app.services.execution_repository import (
    ExecutionRepository,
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


logger = logging.getLogger(__name__)


# ============================================================
# Exceptions
# ============================================================

class ExecutionManagerError(Exception):
    pass


class ExecutionBusyError(ExecutionManagerError):
    pass


class ExecutionRuntimeBlockedError(ExecutionManagerError):
    pass


class ExecutionManagerStateError(ExecutionManagerError):
    pass


class ExecutionSubmissionError(ExecutionManagerError):
    pass


class ExecutionCancellationError(ExecutionManagerError):
    pass


class ExecutionCancellationSignalError(
    ExecutionCancellationError
):
    pass


# ============================================================
# Execution Manager
# ============================================================

class ExecutionManager:

    def __init__(
        self,
        repository: ExecutionRepository | None = None,
        workspace_manager: WorkspaceManager | None = None,
        docker_runner: DockerRunner | None = None,
        orchestrator: ExecutionOrchestrator | None = None,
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

        self.orchestrator = (
            orchestrator
            if orchestrator is not None
            else ExecutionOrchestrator(
                repository=self.repository,
                workspace_manager=self.workspace_manager,
                docker_runner=self.docker_runner,
            )
        )

        self._lock = Lock()

        self._active_execution_id: UUID | None = None

        self._blocked_reason: str | None = None

    # ========================================================
    # Execution slot inspection
    # ========================================================

    def get_active_execution_id(self) -> UUID | None:

        with self._lock:
            return self._active_execution_id

    def get_blocked_reason(self) -> str | None:

        with self._lock:
            return self._blocked_reason

    @property
    def is_busy(self) -> bool:

        with self._lock:
            return self._active_execution_id is not None

    @property
    def is_blocked(self) -> bool:

        with self._lock:
            return self._blocked_reason is not None

    @property
    def is_available(self) -> bool:

        with self._lock:
            return (
                self._active_execution_id is None
                and self._blocked_reason is None
            )

    # ========================================================
    # Execution slot reservation
    # ========================================================

    def _reserve_execution_slot(
        self,
        execution_id: UUID,
    ) -> None:

        with self._lock:

            if self._blocked_reason is not None:
                raise ExecutionRuntimeBlockedError(
                    "Execution runtime is blocked: "
                    f"{self._blocked_reason}"
                )

            if self._active_execution_id is not None:
                raise ExecutionBusyError(
                    "Another execution already occupies "
                    "the execution slot: "
                    f"{self._active_execution_id}"
                )

            self._active_execution_id = execution_id

        logger.info(
            "Reserved execution slot for %s",
            execution_id,
        )

    # ========================================================
    # Execution slot ownership
    # ========================================================

    def _assert_execution_slot_owner(
        self,
        execution_id: UUID,
    ) -> None:

        with self._lock:

            if self._active_execution_id != execution_id:
                raise ExecutionManagerStateError(
                    f"Execution {execution_id} does not "
                    "own the execution slot. "
                    f"Current owner: "
                    f"{self._active_execution_id}"
                )

    # ========================================================
    # Execution slot release
    # ========================================================

    def _release_execution_slot(
        self,
        execution_id: UUID,
    ) -> None:

        with self._lock:

            if self._active_execution_id != execution_id:
                raise ExecutionManagerStateError(
                    "Cannot release execution slot for "
                    f"{execution_id}. "
                    f"Current owner: "
                    f"{self._active_execution_id}"
                )

            self._active_execution_id = None

        logger.info(
            "Released execution slot for %s",
            execution_id,
        )

    # ========================================================
    # Runtime safety
    # ========================================================

    def _block_runtime(
        self,
        reason: str,
    ) -> None:

        reason = reason.strip()

        if not reason:
            raise ValueError(
                "Runtime blocking reason must not be blank."
            )

        with self._lock:

            if self._blocked_reason is None:
                self._blocked_reason = reason

        logger.error(
            "Execution runtime blocked: %s",
            reason,
        )

    # ========================================================
    # Atomic unsafe execution release
    # ========================================================

    def _block_and_release_execution_slot(
        self,
        execution_id: UUID,
        reason: str,
    ) -> None:

        reason = reason.strip()

        if not reason:
            raise ValueError(
                "Runtime blocking reason must not be blank."
            )

        with self._lock:

            if self._active_execution_id != execution_id:
                raise ExecutionManagerStateError(
                    "Cannot block and release execution "
                    f"slot for {execution_id}. "
                    f"Current owner: "
                    f"{self._active_execution_id}"
                )

            if self._blocked_reason is None:
                self._blocked_reason = reason

            self._active_execution_id = None

        logger.error(
            "Released execution slot for %s "
            "and blocked runtime: %s",
            execution_id,
            reason,
        )

    # ========================================================
    # Runtime configuration snapshot
    # ========================================================

    def _build_runtime(
        self,
        spark_version: str,
    ) -> ExecutionRuntime:

        return ExecutionRuntime(
            docker_image=SPARK_DOCKER_IMAGE,
            spark_version=spark_version,
            spark_master=SPARK_MASTER,
            docker_cpus=SPARK_DOCKER_CPUS,
            docker_memory=SPARK_DOCKER_MEMORY,
            driver_memory=SPARK_DRIVER_MEMORY,
            timeout_seconds=SPARK_EXECUTION_TIMEOUT_SECONDS,
            container_name=SPARK_CONTAINER_NAME,
            container_id=None,
        )

    # ========================================================
    # Execution metadata construction
    # ========================================================

    def _build_execution(
        self,
        execution_id: UUID,
        request: JobExecutionCreate,
    ) -> JobExecution:

        self._assert_execution_slot_owner(
            execution_id
        )

        artifact = get_artifact(
            request.artifact.artifact_id,
            request.artifact.version,
        )

        if (
            artifact.artifact_id
            != request.artifact.artifact_id
        ):
            raise ExecutionSubmissionError(
                "Retrieved artifact ID does not match "
                "the requested artifact."
            )

        if (
            artifact.version
            != request.artifact.version
        ):
            raise ExecutionSubmissionError(
                "Retrieved artifact version does not match "
                "the requested artifact version."
            )

        execution_input = (
            self.workspace_manager.inspect_input(
                request.input_key
            )
        )

        runtime = self._build_runtime(
            artifact.spark_version
        )

        now = datetime.now(timezone.utc)

        return JobExecution(
            execution_id=execution_id,
            name=request.name,
            description=request.description,

            artifact=request.artifact,
            artifact_checksum=artifact.checksum,

            source=artifact.source,
            target=artifact.target,
            mapping=artifact.mapping,

            input=execution_input,
            runtime=runtime,

            status=ExecutionStatus.QUEUED,
            cancel_requested=False,

            summary=None,
            outputs=None,
            failure=None,
            log_file=None,

            created_at=now,
            updated_at=now,
            started_at=None,
            finished_at=None,
        )

    # ========================================================
    # Execution submission and persistence
    # ========================================================

    def _create_queued_execution(
        self,
        request: JobExecutionCreate,
    ) -> JobExecution:

        execution_id = uuid4()

        self._reserve_execution_slot(
            execution_id
        )

        # Build and validate metadata before attempting
        # any persistent state changes.

        try:

            execution = self._build_execution(
                execution_id,
                request,
            )

        except Exception:

            self._release_execution_slot(
                execution_id
            )

            logger.exception(
                "Execution submission validation failed "
                "for %s",
                execution_id,
            )

            raise

        # Persist the execution before scheduling it.
        # A failed persistence response may be ambiguous:
        # S3 could have committed the object before the
        # response was lost.

        try:

            snapshot = (
                self.repository.create_execution(
                    execution
                )
            )

        except Exception:

            self._block_and_release_execution_slot(
                execution_id,
                "Unable to confirm execution metadata "
                f"creation for {execution_id}. "
                "Execution state must be reconciled "
                "before accepting another submission.",
            )

            logger.exception(
                "Execution metadata creation failed "
                "for %s",
                execution_id,
            )

            raise

        persisted_execution = snapshot.execution

        if (
            persisted_execution.execution_id
            != execution_id
            or persisted_execution.status
            != ExecutionStatus.QUEUED
        ):

            self._block_and_release_execution_slot(
                execution_id,
                "Persisted execution metadata does not "
                "match the expected queued execution.",
            )

            raise ExecutionManagerStateError(
                "Unexpected execution metadata returned "
                "by the repository."
            )

        logger.info(
            "Created queued execution %s "
            "using artifact %s version %s",
            execution_id,
            persisted_execution.artifact.artifact_id,
            persisted_execution.artifact.version,
        )

        return persisted_execution

        # ========================================================
    # Public execution submission
    # ========================================================

    def submit_execution(
        self,
        request: JobExecutionCreate,
        background_tasks: BackgroundTasks,
    ) -> JobExecution:

        execution = self._create_queued_execution(
            request
        )

        execution_id = execution.execution_id

        try:

            background_tasks.add_task(
                self.run_execution,
                execution_id,
            )

        except Exception:

            self._block_and_release_execution_slot(
                execution_id,
                "Unable to schedule background execution "
                f"{execution_id}. "
                "Queued execution requires reconciliation.",
            )

            logger.exception(
                "Background scheduling failed for %s",
                execution_id,
            )

            raise

        logger.info(
            "Scheduled background execution %s",
            execution_id,
        )

        return execution

    # ========================================================
    # Terminal execution safety
    # ========================================================

    def _get_runtime_block_reason(
        self,
        execution: JobExecution,
    ) -> str | None:

        if not execution.is_terminal:

            return (
                f"Execution {execution.execution_id} "
                "returned without reaching a terminal state. "
                f"Current status: {execution.status.value}."
            )

        if (
            execution.status == ExecutionStatus.FAILED
            and execution.failure is not None
            and execution.failure.code
            == "SPARK_TERMINATION_UNCONFIRMED"
        ):

            return (
                "Spark process termination could not "
                "be confirmed for execution "
                f"{execution.execution_id}. "
                "Runtime safety must be established "
                "before another execution is accepted."
            )

        return None

    # ========================================================
    # Background execution
    # ========================================================

    def run_execution(
        self,
        execution_id: UUID,
    ) -> None:

        self._assert_execution_slot_owner(
            execution_id
        )

        logger.info(
            "Starting background execution %s",
            execution_id,
        )

        blocked_reason: str | None = None

        try:

            execution = self.orchestrator.execute(
                execution_id
            )

            if execution.execution_id != execution_id:

                raise ExecutionManagerStateError(
                    "Orchestrator returned an unexpected "
                    "execution ID."
                )

            # Confirm the final state from persistent
            # metadata rather than relying exclusively
            # on the orchestrator's return value.

            persisted_execution = (
                self.repository.get_execution(
                    execution_id
                )
            )

            blocked_reason = (
                self._get_runtime_block_reason(
                    persisted_execution
                )
            )

            logger.info(
                "Background execution %s finished "
                "with status %s",
                execution_id,
                persisted_execution.status.value,
            )

        except Exception as exc:

            logger.exception(
                "Background execution failed "
                "unexpectedly for %s",
                execution_id,
            )

            blocked_reason = (
                f"Background execution {execution_id} "
                "failed unexpectedly. "
                f"{type(exc).__name__}: {exc}. "
                "Execution and runtime state require "
                "reconciliation."
            )

        finally:

            if blocked_reason is not None:

                self._block_and_release_execution_slot(
                    execution_id,
                    blocked_reason,
                )

            else:

                self._release_execution_slot(
                    execution_id
                )

    # ========================================================
    # Execution metadata retrieval
    # ========================================================

    def get_execution(
        self,
        execution_id: UUID,
    ) -> JobExecution:

        return self.repository.get_execution(
            execution_id
        )

    def list_executions(
        self,
        *,
        status: ExecutionStatus | None = None,
    ) -> list[JobExecution]:

        return self.repository.list_executions(
            status=status
        )

        # ========================================================
    # Cancellation signal delivery
    # ========================================================

    def _signal_running_cancellation(
        self,
        execution: JobExecution,
    ) -> JobExecution:

        execution_id = execution.execution_id

        try:

            signal_created = self.docker_runner.cancel(
                execution_id
            )

            logger.info(
                "Cancellation signal processed for %s. "
                "New signal created: %s",
                execution_id,
                signal_created,
            )

        except Exception as exc:

            # The execution may have reached a terminal
            # state while the cancellation signal was
            # being delivered.

            latest = self.repository.get_execution(
                execution_id
            )

            if latest.is_terminal:
                return latest

            logger.exception(
                "Cancellation signal delivery failed "
                "for %s",
                execution_id,
            )

            raise ExecutionCancellationSignalError(
                "Cancellation request has been persisted, "
                "but Docker signal delivery could not "
                f"be confirmed for {execution_id}. "
                "Cancellation may be requested again."
            ) from exc

        return self.repository.get_execution(
            execution_id
        )

    # ========================================================
    # Public execution cancellation
    # ========================================================

    def cancel_execution(
        self,
        execution_id: UUID | str,
    ) -> JobExecution:

        execution_id = UUID(
            str(execution_id)
        )

        # Retry conditional metadata updates if the
        # orchestrator changes the execution concurrently.

        for attempt in range(3):

            snapshot = (
                self.repository.get_execution_snapshot(
                    execution_id
                )
            )

            execution = snapshot.execution

            # Repeated cancellation of an already
            # cancelled execution is idempotent.

            if (
                execution.status
                == ExecutionStatus.CANCELLED
            ):
                return execution

            if execution.is_terminal:

                raise ExecutionCancellationError(
                    f"Execution {execution_id} cannot "
                    "be cancelled because it is already "
                    f"{execution.status.value}."
                )

            if (
                execution.status
                == ExecutionStatus.PERSISTING
            ):

                raise ExecutionCancellationError(
                    f"Execution {execution_id} cannot "
                    "be cancelled during result "
                    "persistence."
                )

            # Only executions owned by this manager
            # may receive live cancellation requests.

            self._assert_execution_slot_owner(
                execution_id
            )

            # Cancellation may already have been
            # requested by an earlier API call.
            #
            # For RUNNING executions, retry signal
            # delivery if necessary.

            if execution.cancel_requested:

                if (
                    execution.status
                    == ExecutionStatus.RUNNING
                ):

                    return (
                        self._signal_running_cancellation(
                            execution
                        )
                    )

                return execution

            if not execution.is_cancellable:

                raise ExecutionCancellationError(
                    f"Execution {execution_id} is "
                    "not cancellable in status "
                    f"{execution.status.value}."
                )

            now = max(
                datetime.now(timezone.utc),
                execution.updated_at
                + timedelta(microseconds=1),
            )

            # Validate the complete updated model.
            # Do not change execution status here.

            data = execution.model_dump(
                mode="python"
            )

            data.update(
                cancel_requested=True,
                updated_at=now,
            )

            updated_execution = (
                JobExecution.model_validate(data)
            )

            try:

                updated_snapshot = (
                    self.repository.update_execution(
                        updated_execution,
                        expected_etag=snapshot.etag,
                    )
                )

            except ExecutionConflictError:

                logger.info(
                    "Cancellation metadata conflict "
                    "for %s. Attempt %s of 3.",
                    execution_id,
                    attempt + 1,
                )

                continue

            persisted_execution = (
                updated_snapshot.execution
            )

            logger.info(
                "Cancellation requested for %s "
                "during status %s",
                execution_id,
                persisted_execution.status.value,
            )

            if (
                persisted_execution.status
                == ExecutionStatus.RUNNING
            ):

                return self._signal_running_cancellation(
                    persisted_execution
                )

            return persisted_execution

        raise ExecutionConflictError(
            "Unable to persist cancellation request "
            f"for execution {execution_id} after "
            "three conditional update attempts."
        )

        # ========================================================
    # Interrupted execution reconciliation
    # ========================================================

    def _mark_interrupted_execution_failed(
        self,
        execution_id: UUID,
    ) -> JobExecution:

        for attempt in range(3):

            snapshot = (
                self.repository.get_execution_snapshot(
                    execution_id
                )
            )

            execution = snapshot.execution

            if execution.is_terminal:
                return execution

            now = max(
                datetime.now(timezone.utc),
                execution.updated_at
                + timedelta(microseconds=1),
            )

            if execution.status == ExecutionStatus.RUNNING:

                failure_code = (
                    "SPARK_TERMINATION_UNCONFIRMED"
                )

                failure_message = (
                    "Backend restarted during Spark "
                    "execution. Previous Spark process "
                    "termination could not be confirmed."
                )

            else:

                failure_code = "BACKEND_RESTARTED"

                failure_message = (
                    "Backend restarted while execution "
                    f"was in {execution.status.value} "
                    "status. Automatic execution "
                    "resumption is not supported."
                )

            failure = ExecutionFailure(
                stage=execution.status,
                code=failure_code,
                message=failure_message,
                exit_code=None,
                occurred_at=now,
            )

            data = execution.model_dump(
                mode="python"
            )

            data.update(
                status=ExecutionStatus.FAILED,
                failure=failure,
                updated_at=now,
                finished_at=now,
            )

            updated_execution = (
                JobExecution.model_validate(data)
            )

            try:

                updated_snapshot = (
                    self.repository.update_execution(
                        updated_execution,
                        expected_etag=snapshot.etag,
                    )
                )

            except ExecutionConflictError:

                logger.warning(
                    "Recovery metadata conflict for %s. "
                    "Attempt %s of 3.",
                    execution_id,
                    attempt + 1,
                )

                continue

            logger.warning(
                "Recovered interrupted execution %s "
                "from %s to FAILED.",
                execution_id,
                execution.status.value,
            )

            return updated_snapshot.execution

        raise ExecutionConflictError(
            "Unable to reconcile interrupted execution "
            f"{execution_id}."
        )

    # ========================================================
    # Previous container safety inspection
    # ========================================================

    def _is_previous_container_stopped(
        self,
        container_id: str,
    ) -> bool:

        if not container_id:
            return False

        try:

            result = subprocess.run(
                [
                    "docker",
                    "container",
                    "inspect",
                    container_id,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                shell=False,
                check=False,
            )

            if result.returncode != 0:

                error = result.stderr.lower()

                # Docker explicitly confirms that the
                # previous container no longer exists.

                if (
                    "no such container" in error
                    or "no such object" in error
                ):
                    return True

                logger.warning(
                    "Unable to inspect previous "
                    "container %s: %s",
                    container_id,
                    result.stderr.strip(),
                )

                return False

            containers = json.loads(
                result.stdout
            )

            if (
                not isinstance(containers, list)
                or len(containers) != 1
            ):
                return False

            container = containers[0]

            if container.get("Id") != container_id:
                return False

            state = container.get("State", {})

            return (
                state.get("Running") is False
                and state.get("Restarting") is False
                and state.get("Status") in {
                    "exited",
                    "dead",
                }
            )

        except (
            OSError,
            subprocess.TimeoutExpired,
            ValueError,
            TypeError,
            AttributeError,
        ):

            logger.exception(
                "Previous container safety inspection "
                "failed for %s.",
                container_id,
            )

            return False

    # ========================================================
    # Historical runtime safety verification
    # ========================================================

    def _verify_historical_runtime_safety(
        self,
    ) -> None:

        failed_executions = (
            self.repository.list_executions(
                status=ExecutionStatus.FAILED
            )
        )

        inspected_containers: dict[str, bool] = {}

        for execution in failed_executions:

            if execution.failure is None:
                continue

            if (
                execution.failure.code
                != "SPARK_TERMINATION_UNCONFIRMED"
            ):
                continue

            container_id = (
                execution.runtime.container_id
            )

            if container_id is None:

                self._block_runtime(
                    "Unable to identify the previous "
                    "Spark container for execution "
                    f"{execution.execution_id}."
                )

                continue

            if container_id not in inspected_containers:

                inspected_containers[container_id] = (
                    self._is_previous_container_stopped(
                        container_id
                    )
                )

            if not inspected_containers[container_id]:

                self._block_runtime(
                    "Previous Spark process termination "
                    "could not be confirmed for execution "
                    f"{execution.execution_id}. "
                    f"Previous container: {container_id}. "
                    "Remove or stop the previous container "
                    "and restart the backend."
                )

    # ========================================================
    # Application startup recovery
    # ========================================================

    def recover_interrupted_executions(
        self,
    ) -> list[JobExecution]:

        recovery_id = uuid4()

        # Prevent submissions while startup recovery
        # is in progress.

        self._reserve_execution_slot(
            recovery_id
        )

        recovered_executions: list[JobExecution] = []

        blocked_reason: str | None = None

        try:

            active_executions = (
                self.repository.list_active_executions()
            )

            logger.info(
                "Startup recovery discovered %s "
                "interrupted executions.",
                len(active_executions),
            )

            for execution in active_executions:

                recovered_execution = (
                    self._mark_interrupted_execution_failed(
                        execution.execution_id
                    )
                )

                recovered_executions.append(
                    recovered_execution
                )

            # Check both newly recovered executions
            # and historical uncertain terminations.

            self._verify_historical_runtime_safety()

            logger.info(
                "Startup recovery completed. "
                "Recovered executions: %s. "
                "Runtime blocked: %s.",
                len(recovered_executions),
                self.is_blocked,
            )

        except Exception as exc:

            logger.exception(
                "Execution startup recovery failed."
            )

            blocked_reason = (
                "Execution startup recovery failed. "
                f"{type(exc).__name__}: {exc}. "
                "Resolve the recovery error and "
                "restart the backend."
            )

        finally:

            if blocked_reason is not None:

                self._block_and_release_execution_slot(
                    recovery_id,
                    blocked_reason,
                )

            else:

                self._release_execution_slot(
                    recovery_id
                )

        return recovered_executions