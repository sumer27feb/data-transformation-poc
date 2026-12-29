
from dataclasses import dataclass
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from app.core.config import S3_JOB_EXECUTION_PREFIX

from app.models.job_execution import (
    ExecutionStatus,
    JobExecution,
    is_terminal_status,
    is_valid_transition,
)

from app.services.s3_service import S3Service


# ============================================================
# Repository exceptions
# ============================================================

class ExecutionRepositoryError(Exception):
    pass


class ExecutionNotFoundError(ExecutionRepositoryError):
    pass


class ExecutionConflictError(ExecutionRepositoryError):
    pass


class ExecutionStorageError(ExecutionRepositoryError):
    pass


class ExecutionStateError(ExecutionRepositoryError):
    pass


# ============================================================
# Execution snapshot
# ============================================================

@dataclass(frozen=True)
class ExecutionSnapshot:
    execution: JobExecution
    etag: str


# ============================================================
# Execution repository
# ============================================================

class ExecutionRepository:

    def __init__(
        self,
        s3_service: S3Service | None = None,
    ):
        self.s3 = (
            s3_service
            if s3_service is not None
            else S3Service()
        )

        self.prefix = (
            S3_JOB_EXECUTION_PREFIX.rstrip("/") + "/"
        )

        if self.prefix == "/":
            raise ValueError(
                "Execution metadata prefix must not be empty."
            )

    # --------------------------------------------------------
    # Object key construction
    # --------------------------------------------------------

    def _normalize_execution_id(
        self,
        execution_id: UUID | str,
    ) -> UUID:

        if isinstance(execution_id, UUID):
            return execution_id

        return UUID(str(execution_id))

    def _metadata_key(
        self,
        execution_id: UUID | str,
    ) -> str:

        execution_id = self._normalize_execution_id(
            execution_id
        )

        return (
            f"{self.prefix}"
            f"{execution_id}/metadata.json"
        )

    # --------------------------------------------------------
    # AWS error translation
    # --------------------------------------------------------

    def _translate_client_error(
        self,
        exc: ClientError,
        *,
        execution_id: UUID,
        operation: str,
    ) -> ExecutionRepositoryError:

        error = exc.response.get("Error", {})

        code = str(error.get("Code", ""))

        http_status = exc.response.get(
            "ResponseMetadata", {}
        ).get("HTTPStatusCode")

        if (
            code in {"NoSuchKey", "NotFound", "404"}
            or http_status == 404
        ):
            return ExecutionNotFoundError(
                f"Execution {execution_id} was not found."
            )

        if (
            code in {
                "PreconditionFailed",
                "ConditionalRequestConflict",
                "412",
                "409",
            }
            or http_status in {409, 412}
        ):
            return ExecutionConflictError(
                f"Concurrent metadata conflict for execution "
                f"{execution_id} during {operation}."
            )

        return ExecutionStorageError(
            f"S3 operation {operation} failed for execution "
            f"{execution_id}. AWS error: {code or 'unknown'}."
        )

    # --------------------------------------------------------
    # Snapshot validation
    # --------------------------------------------------------

    def _validate_snapshot(
        self,
        execution: JobExecution,
    ) -> JobExecution:

        try:
            return JobExecution.model_validate(
                execution.model_dump(mode="python")
            )

        except ValidationError as exc:
            raise ExecutionStateError(
                "Invalid execution metadata snapshot."
            ) from exc

    # --------------------------------------------------------
    # Create initial execution
    # --------------------------------------------------------

    def create_execution(
        self,
        execution: JobExecution,
    ) -> ExecutionSnapshot:

        execution = self._validate_snapshot(execution)

        if execution.status != ExecutionStatus.QUEUED:
            raise ExecutionStateError(
                "New executions must start in QUEUED state."
            )

        if execution.cancel_requested:
            raise ExecutionStateError(
                "New executions cannot have cancellation "
                "already requested."
            )

        if execution.input.checksum is not None:
            raise ExecutionStateError(
                "New executions cannot have a staged "
                "input checksum."
            )

        if execution.runtime.container_id is not None:
            raise ExecutionStateError(
                "New executions cannot have a container ID."
            )

        if execution.log_file is not None:
            raise ExecutionStateError(
                "New executions cannot have a log file."
            )

        if execution.created_at != execution.updated_at:
            raise ExecutionStateError(
                "New executions must have identical "
                "created_at and updated_at timestamps."
            )

        key = self._metadata_key(
            execution.execution_id
        )

        try:
            etag = self.s3.create_json(
                key,
                execution.model_dump(mode="json"),
            )

        except ClientError as exc:
            raise self._translate_client_error(
                exc,
                execution_id=execution.execution_id,
                operation="create",
            ) from exc

        except BotoCoreError as exc:
            raise ExecutionStorageError(
                f"Unable to create execution "
                f"{execution.execution_id}."
            ) from exc

        return ExecutionSnapshot(
            execution=execution,
            etag=etag,
        )

    # --------------------------------------------------------
    # Retrieve execution snapshot
    # --------------------------------------------------------

    def get_execution_snapshot(
        self,
        execution_id: UUID | str,
    ) -> ExecutionSnapshot:

        execution_id = self._normalize_execution_id(
            execution_id
        )

        key = self._metadata_key(execution_id)

        try:
            data, etag = self.s3.read_json_with_etag(key)

        except ClientError as exc:
            raise self._translate_client_error(
                exc,
                execution_id=execution_id,
                operation="read",
            ) from exc

        except (BotoCoreError, ValueError) as exc:
            raise ExecutionStorageError(
                f"Unable to read execution {execution_id}."
            ) from exc

        try:
            execution = JobExecution.model_validate(data)

        except ValidationError as exc:
            raise ExecutionStorageError(
                f"Stored metadata for execution "
                f"{execution_id} is invalid."
            ) from exc

        if execution.execution_id != execution_id:
            raise ExecutionStorageError(
                "Stored execution identity does not match "
                "its S3 object key."
            )

        return ExecutionSnapshot(
            execution=execution,
            etag=etag,
        )

    def get_execution(
        self,
        execution_id: UUID | str,
    ) -> JobExecution:

        return self.get_execution_snapshot(
            execution_id
        ).execution

    # --------------------------------------------------------
    # Immutable provenance validation
    # --------------------------------------------------------

    def _validate_immutable_provenance(
        self,
        current: JobExecution,
        updated: JobExecution,
    ) -> None:

        immutable_fields = (
            "execution_id",
            "name",
            "description",
            "artifact",
            "artifact_checksum",
            "source",
            "target",
            "mapping",
            "created_at",
        )

        for field in immutable_fields:

            if (
                getattr(current, field)
                != getattr(updated, field)
            ):
                raise ExecutionStateError(
                    f"Execution field '{field}' is immutable."
                )

        # Input identity is immutable.
        # Only its content checksum may be populated later.

        current_input = current.input.model_dump(
            mode="python",
            exclude={"checksum"},
        )

        updated_input = updated.input.model_dump(
            mode="python",
            exclude={"checksum"},
        )

        if current_input != updated_input:
            raise ExecutionStateError(
                "Execution input provenance is immutable."
            )

        # Runtime configuration is immutable.
        # Container ID is populated after container creation.

        current_runtime = current.runtime.model_dump(
            mode="python",
            exclude={"container_id"},
        )

        updated_runtime = updated.runtime.model_dump(
            mode="python",
            exclude={"container_id"},
        )

        if current_runtime != updated_runtime:
            raise ExecutionStateError(
                "Execution runtime configuration is immutable."
            )

    # --------------------------------------------------------
    # Write-once field validation
    # --------------------------------------------------------

    def _validate_write_once_fields(
        self,
        current: JobExecution,
        updated: JobExecution,
    ) -> None:

        fields = (
            (
                "input.checksum",
                current.input.checksum,
                updated.input.checksum,
            ),
            (
                "runtime.container_id",
                current.runtime.container_id,
                updated.runtime.container_id,
            ),
            (
                "started_at",
                current.started_at,
                updated.started_at,
            ),
            (
                "summary",
                current.summary,
                updated.summary,
            ),
            (
                "log_file",
                current.log_file,
                updated.log_file,
            ),
        )

        for name, previous, proposed in fields:

            if previous is not None and previous != proposed:
                raise ExecutionStateError(
                    f"Execution field '{name}' cannot be "
                    "changed after being populated."
                )

    # --------------------------------------------------------
    # Lifecycle validation
    # --------------------------------------------------------

    def _validate_lifecycle_update(
        self,
        current: JobExecution,
        updated: JobExecution,
    ) -> None:

        if is_terminal_status(current.status):
            raise ExecutionStateError(
                f"Execution {current.execution_id} is terminal "
                f"({current.status.value}) and cannot be modified."
            )

        # Same-state updates are allowed for metadata enrichment
        # and cancellation requests.

        if current.status != updated.status:

            if not is_valid_transition(
                current.status,
                updated.status,
            ):
                raise ExecutionStateError(
                    f"Invalid execution transition: "
                    f"{current.status.value} -> "
                    f"{updated.status.value}."
                )

        if updated.updated_at <= current.updated_at:
            raise ExecutionStateError(
                "updated_at must advance on every "
                "metadata update."
            )

        if (
            current.started_at is None
            and updated.started_at is not None
        ):
            if (
                current.status != ExecutionStatus.QUEUED
                or updated.status != ExecutionStatus.PREPARING
            ):
                raise ExecutionStateError(
                    "started_at can only be populated when "
                    "transitioning from QUEUED to PREPARING."
                )

            if updated.started_at < current.updated_at:
                raise ExecutionStateError(
                    "started_at cannot precede the previous "
                    "metadata update."
                )

        if updated.finished_at is not None:
            if updated.finished_at < current.updated_at:
                raise ExecutionStateError(
                    "finished_at cannot precede the previous "
                    "metadata update."
                )

        if updated.failure is not None:

            if updated.failure.stage != current.status:
                raise ExecutionStateError(
                    "Failure stage must match the execution "
                    "state from which the failure occurred."
                )

            if (
                updated.failure.occurred_at
                < current.updated_at
            ):
                raise ExecutionStateError(
                    "Failure cannot precede the previous "
                    "metadata update."
                )

    # --------------------------------------------------------
    # Cancellation validation
    # --------------------------------------------------------

    def _validate_cancellation_update(
        self,
        current: JobExecution,
        updated: JobExecution,
    ) -> None:

        if (
            current.cancel_requested
            and not updated.cancel_requested
        ):
            raise ExecutionStateError(
                "A cancellation request cannot be withdrawn."
            )

        if (
            not current.cancel_requested
            and updated.cancel_requested
        ):
            if not current.is_cancellable:
                raise ExecutionStateError(
                    "Execution is no longer cancellable."
                )

            if current.status != updated.status:
                raise ExecutionStateError(
                    "Cancellation must be requested before "
                    "transitioning to CANCELLED."
                )

        if (
            updated.status == ExecutionStatus.CANCELLED
            and not current.cancel_requested
        ):
            raise ExecutionStateError(
                "Execution cannot be cancelled without "
                "a persisted cancellation request."
            )

        if current.cancel_requested:

            allowed_statuses = {
                current.status,
                ExecutionStatus.CANCELLED,
                ExecutionStatus.FAILED,
            }

            if updated.status not in allowed_statuses:
                raise ExecutionStateError(
                    "Execution cannot advance while "
                    "cancellation is pending."
                )

    # --------------------------------------------------------
    # Metadata enrichment validation
    # --------------------------------------------------------

    def _validate_metadata_enrichment(
        self,
        current: JobExecution,
        updated: JobExecution,
    ) -> None:

        if (
            current.input.checksum is None
            and updated.input.checksum is not None
        ):
            if current.status != ExecutionStatus.PREPARING:
                raise ExecutionStateError(
                    "Input checksum can only be populated "
                    "during PREPARING."
                )

        if (
            current.runtime.container_id is None
            and updated.runtime.container_id is not None
        ):
            if current.status not in {
                ExecutionStatus.PREPARING,
                ExecutionStatus.RUNNING,
            }:
                raise ExecutionStateError(
                    "Container ID can only be populated "
                    "during PREPARING or RUNNING."
                )

        if (
            current.summary is None
            and updated.summary is not None
        ):
            if updated.status not in {
                ExecutionStatus.PERSISTING,
                ExecutionStatus.SUCCEEDED,
                ExecutionStatus.FAILED,
            }:
                raise ExecutionStateError(
                    "Summary cannot be populated before "
                    "result processing."
                )

            if current.status not in {
                ExecutionStatus.RUNNING,
                ExecutionStatus.PERSISTING,
            }:
                raise ExecutionStateError(
                    "Summary requires an execution that "
                    "has reached the Spark runtime."
                )

        if (
            current.log_file is None
            and updated.log_file is not None
        ):
            if updated.status == ExecutionStatus.QUEUED:
                raise ExecutionStateError(
                    "Queued executions cannot publish logs."
                )

    # --------------------------------------------------------
    # Complete update validation
    # --------------------------------------------------------

    def _validate_update(
        self,
        current: JobExecution,
        updated: JobExecution,
    ) -> None:

        self._validate_immutable_provenance(
            current,
            updated,
        )

        self._validate_write_once_fields(
            current,
            updated,
        )

        self._validate_lifecycle_update(
            current,
            updated,
        )

        self._validate_cancellation_update(
            current,
            updated,
        )

        self._validate_metadata_enrichment(
            current,
            updated,
        )

    # --------------------------------------------------------
    # Conditional metadata update
    # --------------------------------------------------------

    def update_execution(
        self,
        execution: JobExecution,
        *,
        expected_etag: str,
    ) -> ExecutionSnapshot:

        execution = self._validate_snapshot(execution)

        current_snapshot = self.get_execution_snapshot(
            execution.execution_id
        )

        if current_snapshot.etag != expected_etag:
            raise ExecutionConflictError(
                f"Execution {execution.execution_id} "
                "has been modified since it was retrieved."
            )

        self._validate_update(
            current_snapshot.execution,
            execution,
        )

        key = self._metadata_key(
            execution.execution_id
        )

        try:
            new_etag = self.s3.update_json(
                key,
                execution.model_dump(mode="json"),
                expected_etag=expected_etag,
            )

        except ClientError as exc:
            raise self._translate_client_error(
                exc,
                execution_id=execution.execution_id,
                operation="update",
            ) from exc

        except BotoCoreError as exc:
            raise ExecutionStorageError(
                f"Unable to update execution "
                f"{execution.execution_id}."
            ) from exc

        return ExecutionSnapshot(
            execution=execution,
            etag=new_etag,
        )

    # --------------------------------------------------------
    # Execution discovery
    # --------------------------------------------------------

    def _discover_execution_ids(self) -> list[UUID]:

        try:
            keys = self.s3.list_object_keys(
                self.prefix
            )

        except (ClientError, BotoCoreError) as exc:
            raise ExecutionStorageError(
                "Unable to list execution metadata."
            ) from exc

        execution_ids = set()

        for key in keys:

            if not key.startswith(self.prefix):
                continue

            relative_key = key[len(self.prefix):]

            parts = relative_key.split("/")

            if len(parts) != 2:
                continue

            if parts[1] != "metadata.json":
                continue

            try:
                execution_id = UUID(parts[0])

            except ValueError:
                continue

            # Require canonical UUID folder names.

            if str(execution_id) != parts[0]:
                continue

            execution_ids.add(execution_id)

        return sorted(
            execution_ids,
            key=str,
        )

    # --------------------------------------------------------
    # Execution history
    # --------------------------------------------------------

    def list_executions(
        self,
        *,
        status: ExecutionStatus | None = None,
    ) -> list[JobExecution]:

        executions = []

        for execution_id in self._discover_execution_ids():

            execution = self.get_execution(execution_id)

            if (
                status is not None
                and execution.status != status
            ):
                continue

            executions.append(execution)

        executions.sort(
            key=lambda execution: (
                execution.created_at,
                str(execution.execution_id),
            ),
            reverse=True,
        )

        return executions

    # --------------------------------------------------------
    # Active execution discovery
    # --------------------------------------------------------

    def list_active_executions(
        self,
    ) -> list[JobExecution]:

        return [
            execution
            for execution in self.list_executions()
            if not execution.is_terminal
        ]
