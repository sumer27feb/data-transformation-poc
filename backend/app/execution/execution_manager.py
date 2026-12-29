from __future__ import annotations

import logging

from threading import Lock
from uuid import UUID

from app.services.execution_repository import (
    ExecutionRepository,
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