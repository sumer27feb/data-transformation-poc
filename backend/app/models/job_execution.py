
from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    AwareDatetime,
    model_validator,
)

from app.models.mapping_config import (
    SourceConfigReference,
    TargetConfigReference,
)

from app.models.transformation_artifact import (
    MappingConfigReference,
)


# ============================================================
# Base model
# ============================================================

class ExecutionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ============================================================
# Execution lifecycle
# ============================================================

class ExecutionStatus(str, Enum):
    QUEUED = "QUEUED"
    PREPARING = "PREPARING"
    RUNNING = "RUNNING"
    PERSISTING = "PERSISTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_EXECUTION_STATUSES = frozenset({
    ExecutionStatus.SUCCEEDED,
    ExecutionStatus.FAILED,
    ExecutionStatus.CANCELLED,
})


ALLOWED_EXECUTION_TRANSITIONS = {
    ExecutionStatus.QUEUED: frozenset({
        ExecutionStatus.PREPARING,
        ExecutionStatus.FAILED,
        ExecutionStatus.CANCELLED,
    }),
    ExecutionStatus.PREPARING: frozenset({
        ExecutionStatus.RUNNING,
        ExecutionStatus.FAILED,
        ExecutionStatus.CANCELLED,
    }),
    ExecutionStatus.RUNNING: frozenset({
        ExecutionStatus.PERSISTING,
        ExecutionStatus.FAILED,
        ExecutionStatus.CANCELLED,
    }),
    ExecutionStatus.PERSISTING: frozenset({
        ExecutionStatus.SUCCEEDED,
        ExecutionStatus.FAILED,
    }),
    ExecutionStatus.SUCCEEDED: frozenset(),
    ExecutionStatus.FAILED: frozenset(),
    ExecutionStatus.CANCELLED: frozenset(),
}


def is_terminal_status(status: ExecutionStatus) -> bool:
    return status in TERMINAL_EXECUTION_STATUSES


def is_valid_transition(
    current_status: ExecutionStatus,
    next_status: ExecutionStatus,
) -> bool:
    return next_status in ALLOWED_EXECUTION_TRANSITIONS[
        current_status
    ]


# ============================================================
# Artifact reference
# ============================================================

class TransformationArtifactReference(ExecutionModel):
    artifact_id: UUID
    version: int = Field(ge=1)


# ============================================================
# Execution submission request
# ============================================================

class JobExecutionCreate(ExecutionModel):
    name: str = Field(
        min_length=1,
        max_length=200,
    )

    description: str = Field(
        default="",
        max_length=2000,
    )

    artifact: TransformationArtifactReference

    input_key: str = Field(
        min_length=1,
        max_length=1024,
    )

    @model_validator(mode="after")
    def validate_request(self):
        if not self.name.strip():
            raise ValueError(
                "Execution name must not be blank."
            )

        if not self.input_key.strip():
            raise ValueError(
                "Input key must not be blank."
            )

        return self


# ============================================================
# Input provenance
# ============================================================

class ExecutionInput(ExecutionModel):
    bucket: str = Field(min_length=1)

    key: str = Field(min_length=1)

    size_bytes: int = Field(ge=0)

    etag: str = Field(min_length=1)

    version_id: str | None = None

    last_modified: AwareDatetime

    checksum: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{64}$",
    )


# ============================================================
# Runtime configuration snapshot
# ============================================================

class ExecutionRuntime(ExecutionModel):
    docker_image: str = Field(min_length=1)

    spark_version: str = Field(min_length=1)

    spark_master: str = Field(min_length=1)

    docker_cpus: int = Field(ge=1)

    docker_memory: str = Field(min_length=1)

    driver_memory: str = Field(min_length=1)

    timeout_seconds: int = Field(ge=1)

    container_name: str = Field(min_length=1)

    container_id: str | None = Field(
        default=None,
        min_length=1,
    )


# ============================================================
# Execution result summary
# ============================================================

class ExecutionSummary(ExecutionModel):
    input_count: int = Field(ge=0, strict=True)

    accepted_count: int = Field(ge=0, strict=True)

    rejected_count: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def validate_record_reconciliation(self):
        classified_count = (
            self.accepted_count
            + self.rejected_count
        )

        if self.input_count != classified_count:
            raise ValueError(
                "Record reconciliation failed: "
                f"input_count={self.input_count}, "
                f"accepted_count={self.accepted_count}, "
                f"rejected_count={self.rejected_count}."
            )

        return self


# ============================================================
# Persisted output file
# ============================================================

class ExecutionOutputFile(ExecutionModel):
    key: str = Field(min_length=1)

    size_bytes: int = Field(ge=0)

    checksum: str = Field(
        pattern=r"^[a-f0-9]{64}$",
    )

    content_type: str = Field(min_length=1)


# ============================================================
# Consolidated execution outputs
# ============================================================

class ExecutionOutputs(ExecutionModel):
    accepted: ExecutionOutputFile

    rejected: ExecutionOutputFile

    summary: ExecutionOutputFile

    @model_validator(mode="after")
    def validate_unique_output_keys(self):
        keys = {
            self.accepted.key,
            self.rejected.key,
            self.summary.key,
        }

        if len(keys) != 3:
            raise ValueError(
                "Execution output files must have "
                "distinct S3 object keys."
            )

        return self


# ============================================================
# Execution-level failure diagnostics
# ============================================================

class ExecutionFailure(ExecutionModel):
    stage: ExecutionStatus

    code: str = Field(min_length=1)

    message: str = Field(min_length=1)

    exit_code: int | None = None

    occurred_at: AwareDatetime

    @model_validator(mode="after")
    def validate_failure_stage(self):
        if is_terminal_status(self.stage):
            raise ValueError(
                "Failure stage must identify a "
                "nonterminal execution state."
            )

        return self


# ============================================================
# Persisted JobExecution entity
# ============================================================

class JobExecution(ExecutionModel):
    execution_id: UUID

    name: str = Field(
        min_length=1,
        max_length=200,
    )

    description: str = Field(
        default="",
        max_length=2000,
    )

    # Artifact and configuration provenance

    artifact: TransformationArtifactReference

    artifact_checksum: str = Field(
        pattern=r"^[a-f0-9]{64}$",
    )

    source: SourceConfigReference

    target: TargetConfigReference

    mapping: MappingConfigReference

    # Input and runtime

    input: ExecutionInput

    runtime: ExecutionRuntime

    # Lifecycle

    status: ExecutionStatus = ExecutionStatus.QUEUED

    cancel_requested: bool = False

    # Results and diagnostics

    summary: ExecutionSummary | None = None

    outputs: ExecutionOutputs | None = None

    failure: ExecutionFailure | None = None

    log_file: ExecutionOutputFile | None = None

    # Lifecycle timestamps

    created_at: AwareDatetime

    updated_at: AwareDatetime

    started_at: AwareDatetime | None = None

    finished_at: AwareDatetime | None = None

    # --------------------------------------------------------
    # Model invariants
    # --------------------------------------------------------

    @model_validator(mode="after")
    def validate_execution(self):
        self._validate_name()
        self._validate_timestamps()
        self._validate_lifecycle()
        self._validate_results()
        self._validate_failure()
        self._validate_cancellation()

        return self

    def _validate_name(self):
        if not self.name.strip():
            raise ValueError(
                "Execution name must not be blank."
            )

    def _validate_timestamps(self):
        if self.updated_at < self.created_at:
            raise ValueError(
                "updated_at cannot precede created_at."
            )

        if self.started_at is not None:
            if self.started_at < self.created_at:
                raise ValueError(
                    "started_at cannot precede created_at."
                )

            if self.started_at > self.updated_at:
                raise ValueError(
                    "started_at cannot follow updated_at."
                )

        if self.finished_at is not None:
            if self.finished_at < self.created_at:
                raise ValueError(
                    "finished_at cannot precede created_at."
                )

            if self.finished_at > self.updated_at:
                raise ValueError(
                    "finished_at cannot follow updated_at."
                )

            if (
                self.started_at is not None
                and self.finished_at < self.started_at
            ):
                raise ValueError(
                    "finished_at cannot precede started_at."
                )

        if self.failure is not None:
            if self.failure.occurred_at < self.created_at:
                raise ValueError(
                    "Failure cannot precede execution creation."
                )

            if self.failure.occurred_at > self.updated_at:
                raise ValueError(
                    "Failure cannot follow updated_at."
                )

            if (
                self.finished_at is not None
                and self.failure.occurred_at > self.finished_at
            ):
                raise ValueError(
                    "Failure cannot follow finished_at."
                )

    def _validate_lifecycle(self):
        terminal = is_terminal_status(self.status)

        if terminal and self.finished_at is None:
            raise ValueError(
                "Terminal executions require finished_at."
            )

        if not terminal and self.finished_at is not None:
            raise ValueError(
                "Nonterminal executions cannot have finished_at."
            )

        if self.status == ExecutionStatus.QUEUED:
            if self.started_at is not None:
                raise ValueError(
                    "Queued executions cannot have started_at."
                )

        if self.status in {
            ExecutionStatus.PREPARING,
            ExecutionStatus.RUNNING,
            ExecutionStatus.PERSISTING,
            ExecutionStatus.SUCCEEDED,
        }:
            if self.started_at is None:
                raise ValueError(
                    f"{self.status.value} executions "
                    "require started_at."
                )

        if self.status in {
            ExecutionStatus.RUNNING,
            ExecutionStatus.PERSISTING,
            ExecutionStatus.SUCCEEDED,
        }:
            if self.input.checksum is None:
                raise ValueError(
                    f"{self.status.value} executions "
                    "require a verified input checksum."
                )

        if self.status in {
            ExecutionStatus.PERSISTING,
            ExecutionStatus.SUCCEEDED,
        }:
            if self.runtime.container_id is None:
                raise ValueError(
                    f"{self.status.value} executions "
                    "require a container ID."
                )

    def _validate_results(self):
        if self.status == ExecutionStatus.SUCCEEDED:
            if self.summary is None:
                raise ValueError(
                    "Successful executions require a summary."
                )

            if self.outputs is None:
                raise ValueError(
                    "Successful executions require outputs."
                )

            if self.log_file is None:
                raise ValueError(
                    "Successful executions require a log file."
                )

        else:
            if self.outputs is not None:
                raise ValueError(
                    "Output references can only be published "
                    "for successful executions."
                )

        if self.summary is not None:
            if self.status not in {
                ExecutionStatus.PERSISTING,
                ExecutionStatus.SUCCEEDED,
                ExecutionStatus.FAILED,
            }:
                raise ValueError(
                    "Execution summary is not available "
                    f"during {self.status.value}."
                )

    def _validate_failure(self):
        if self.status == ExecutionStatus.FAILED:
            if self.failure is None:
                raise ValueError(
                    "Failed executions require failure diagnostics."
                )

        elif self.failure is not None:
            raise ValueError(
                "Failure diagnostics are only valid "
                "for failed executions."
            )

    def _validate_cancellation(self):
        if self.status == ExecutionStatus.CANCELLED:
            if not self.cancel_requested:
                raise ValueError(
                    "Cancelled executions require "
                    "a cancellation request."
                )

        if self.status in {
            ExecutionStatus.PERSISTING,
            ExecutionStatus.SUCCEEDED,
        }:
            if self.cancel_requested:
                raise ValueError(
                    "Cancellation is not permitted "
                    f"during {self.status.value}."
                )

    # --------------------------------------------------------
    # Derived properties
    # --------------------------------------------------------

    @property
    def is_terminal(self) -> bool:
        return is_terminal_status(self.status)

    @property
    def is_cancellable(self) -> bool:
        return (
            not self.cancel_requested
            and self.status in {
                ExecutionStatus.QUEUED,
                ExecutionStatus.PREPARING,
                ExecutionStatus.RUNNING,
            }
        )

    @property
    def duration_seconds(self) -> float | None:
        if (
            self.started_at is None
            or self.finished_at is None
        ):
            return None

        return (
            self.finished_at - self.started_at
        ).total_seconds()
