
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import shutil

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)

from app.core.config import (
    EXECUTION_WORKSPACE_DIR,
    S3_RAW_PREFIX,
    S3_PYSPARK_ARTIFACT_PREFIX,
)

from app.models.job_execution import (
    ExecutionInput,
    ExecutionStatus,
    JobExecution,
)

from app.services.artifact_service import (
    get_artifact,
    ArtifactNotFound,
    ArtifactStorageError,
)

from app.services.s3_service import S3Service


# ============================================================
# Workspace exceptions
# ============================================================

class WorkspaceError(Exception):
    pass


class WorkspaceConflictError(WorkspaceError):
    pass


class WorkspaceNotFoundError(WorkspaceError):
    pass


class WorkspaceIntegrityError(WorkspaceError):
    pass


class WorkspaceStorageError(WorkspaceError):
    pass


class WorkspaceCleanupError(WorkspaceError):
    pass


# ============================================================
# Workspace layout
# ============================================================

@dataclass(frozen=True)
class ExecutionWorkspace:

    execution_id: UUID

    root: Path

    @property
    def artifact_dir(self) -> Path:
        return self.root / "artifact"

    @property
    def artifact_path(self) -> Path:
        return self.artifact_dir / "transformation.py"

    @property
    def input_dir(self) -> Path:
        return self.root / "input"

    @property
    def input_path(self) -> Path:
        return self.input_dir / "source.ndjson"

    @property
    def results_dir(self) -> Path:
        return self.root / "results"

    @property
    def output_root(self) -> Path:
        return self.results_dir / "output"

    @property
    def accepted_dir(self) -> Path:
        return self.output_root / "accepted"

    @property
    def rejected_dir(self) -> Path:
        return self.output_root / "rejected"

    @property
    def summary_dir(self) -> Path:
        return self.output_root / "summary"

    @property
    def consolidated_dir(self) -> Path:
        return self.root / "consolidated"

    @property
    def accepted_path(self) -> Path:
        return self.consolidated_dir / "accepted.ndjson"

    @property
    def rejected_path(self) -> Path:
        return self.consolidated_dir / "rejected.ndjson"

    @property
    def summary_path(self) -> Path:
        return self.consolidated_dir / "summary.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def log_path(self) -> Path:
        return self.logs_dir / "execution.log"


# ============================================================
# Staged execution result
# ============================================================

@dataclass(frozen=True)
class StagedExecution:

    workspace: ExecutionWorkspace

    artifact_checksum: str

    artifact_size_bytes: int

    input_checksum: str

    input_size_bytes: int


# ============================================================
# Workspace manager
# ============================================================

class WorkspaceManager:

    def __init__(
        self,
        s3_service: S3Service | None = None,
        workspace_root: Path | str | None = None,
    ):

        self.s3 = (
            s3_service
            if s3_service is not None
            else S3Service()
        )

        self.root = Path(
            workspace_root
            if workspace_root is not None
            else EXECUTION_WORKSPACE_DIR
        ).expanduser().resolve()

        self.raw_prefix = (
            S3_RAW_PREFIX.rstrip("/") + "/"
        )

        self.artifact_prefix = (
            S3_PYSPARK_ARTIFACT_PREFIX.rstrip("/")
            + "/"
        )

        if self.raw_prefix == "/":
            raise ValueError(
                "Raw source prefix must not be empty."
            )

        if self.artifact_prefix == "/":
            raise ValueError(
                "Artifact prefix must not be empty."
            )

    # --------------------------------------------------------
    # Normalize execution identity
    # --------------------------------------------------------

    def _normalize_execution_id(
        self,
        execution_id: UUID | str,
    ) -> UUID:

        if isinstance(execution_id, UUID):
            return execution_id

        return UUID(str(execution_id))

    # --------------------------------------------------------
    # Construct workspace paths
    # --------------------------------------------------------

    def _build_workspace(
        self,
        execution_id: UUID | str,
    ) -> ExecutionWorkspace:

        execution_id = self._normalize_execution_id(
            execution_id
        )

        workspace_path = (
            self.root / str(execution_id)
        )

        return ExecutionWorkspace(
            execution_id=execution_id,
            root=workspace_path,
        )

    # --------------------------------------------------------
    # Filesystem safety
    # --------------------------------------------------------

    @staticmethod
    def _is_link(path: Path) -> bool:

        if path.is_symlink():
            return True

        # Windows junction support on Python versions
        # that expose Path.is_junction().

        is_junction = getattr(
            path,
            "is_junction",
            None,
        )

        if is_junction is not None:
            return is_junction()

        # Fallback for older Python versions on Windows.

        try:
            stat_result = path.lstat()

        except FileNotFoundError:
            return False

        attributes = getattr(
            stat_result,
            "st_file_attributes",
            0,
        )

        # FILE_ATTRIBUTE_REPARSE_POINT

        return bool(attributes & 0x400)

    def _validate_workspace_path(
        self,
        workspace: ExecutionWorkspace,
    ) -> None:

        expected_path = (
            self.root / str(workspace.execution_id)
        )

        if workspace.root != expected_path:
            raise WorkspaceIntegrityError(
                "Workspace path does not match "
                "its execution identity."
            )

        if self._is_link(self.root):
            raise WorkspaceIntegrityError(
                "Workspace root cannot be a filesystem link."
            )

        if self._is_link(workspace.root):
            raise WorkspaceIntegrityError(
                "Execution workspace cannot be "
                "a filesystem link."
            )

        if workspace.root.resolve() != expected_path:
            raise WorkspaceIntegrityError(
                "Workspace path resolves outside "
                "its expected location."
            )

    def _validate_workspace_directory(
        self,
        workspace: ExecutionWorkspace,
        directory: Path,
    ) -> None:

        self._validate_workspace_path(workspace)

        if directory.parent != workspace.root:
            raise WorkspaceIntegrityError(
                "Invalid execution subdirectory."
            )

        if self._is_link(directory):
            raise WorkspaceIntegrityError(
                f"Workspace subdirectory cannot be "
                f"a filesystem link: {directory.name}"
            )

        if not directory.is_dir():
            raise WorkspaceNotFoundError(
                f"Workspace subdirectory does not exist: "
                f"{directory.name}"
            )

        if directory.resolve() != directory:
            raise WorkspaceIntegrityError(
                "Workspace subdirectory resolves "
                "outside its expected location."
            )

    # --------------------------------------------------------
    # Create execution workspace
    # --------------------------------------------------------

    def create_workspace(
        self,
        execution_id: UUID | str,
    ) -> ExecutionWorkspace:

        workspace = self._build_workspace(
            execution_id
        )

        self._validate_workspace_path(workspace)

        try:

            self.root.mkdir(
                parents=True,
                exist_ok=True,
            )

            workspace.root.mkdir(
                exist_ok=False,
            )

        except FileExistsError as exc:

            raise WorkspaceConflictError(
                f"Workspace already exists for execution "
                f"{workspace.execution_id}."
            ) from exc

        except OSError as exc:

            raise WorkspaceStorageError(
                f"Unable to create execution workspace "
                f"{workspace.execution_id}."
            ) from exc

        try:

            for directory in (
                workspace.artifact_dir,
                workspace.input_dir,
                workspace.results_dir,
                workspace.consolidated_dir,
                workspace.logs_dir,
            ):

                directory.mkdir(
                    exist_ok=False,
                )

        except OSError as exc:

            # Preserve the partially created workspace
            # for diagnostics and recovery.

            raise WorkspaceStorageError(
                f"Unable to initialize workspace directories "
                f"for execution {workspace.execution_id}."
            ) from exc

        return workspace

    # --------------------------------------------------------
    # Retrieve existing workspace
    # --------------------------------------------------------

    def get_workspace(
        self,
        execution_id: UUID | str,
    ) -> ExecutionWorkspace:

        workspace = self._build_workspace(
            execution_id
        )

        self._validate_workspace_path(workspace)

        if not workspace.root.is_dir():
            raise WorkspaceNotFoundError(
                f"Workspace does not exist for execution "
                f"{workspace.execution_id}."
            )

        for directory in (
            workspace.artifact_dir,
            workspace.input_dir,
            workspace.results_dir,
            workspace.consolidated_dir,
            workspace.logs_dir,
        ):

            self._validate_workspace_directory(
                workspace,
                directory,
            )

        return workspace

    # --------------------------------------------------------
    # Validate raw input key
    # --------------------------------------------------------

    def _validate_input_key(
        self,
        key: str,
    ) -> None:

        if not isinstance(key, str):
            raise WorkspaceIntegrityError(
                "Input key must be a string."
            )

        if not key.startswith(self.raw_prefix):
            raise WorkspaceIntegrityError(
                "Input must belong to the configured "
                "raw source prefix."
            )

        relative_key = key[len(self.raw_prefix):]

        if not relative_key or key.endswith("/"):
            raise WorkspaceIntegrityError(
                "Input key must identify a source file."
            )

        if "\\" in relative_key:
            raise WorkspaceIntegrityError(
                "Input key cannot contain backslashes."
            )

        if any(
            part in {"", ".", ".."}
            for part in relative_key.split("/")
        ):
            raise WorkspaceIntegrityError(
                "Input key contains invalid path segments."
            )

        if not relative_key.lower().endswith(
            ".ndjson"
        ):
            raise WorkspaceIntegrityError(
                "Only NDJSON source files are "
                "supported by this execution runtime."
            )

    # --------------------------------------------------------
    # Inspect input before execution submission
    # --------------------------------------------------------

    def inspect_input(
        self,
        input_key: str,
    ) -> ExecutionInput:

        self._validate_input_key(input_key)

        try:

            metadata = self.s3.head_object(
                input_key
            )

        except ClientError as exc:

            self._raise_s3_error(
                exc,
                operation="inspect input",
            )

        except BotoCoreError as exc:

            raise WorkspaceStorageError(
                "Unable to inspect source input."
            ) from exc

        return ExecutionInput(
            bucket=metadata["bucket"],
            key=metadata["key"],
            size_bytes=metadata["size_bytes"],
            etag=metadata["etag"],
            version_id=metadata["version_id"],
            last_modified=metadata["last_modified"],
            checksum=None,
        )

    # --------------------------------------------------------
    # S3 error translation
    # --------------------------------------------------------

    @staticmethod
    def _raise_s3_error(
        exc: ClientError,
        *,
        operation: str,
    ) -> None:

        code = str(
            exc.response.get(
                "Error", {}
            ).get("Code", "")
        )

        status = exc.response.get(
            "ResponseMetadata", {}
        ).get("HTTPStatusCode")

        if (
            code in {
                "NoSuchKey",
                "NoSuchVersion",
                "NotFound",
                "404",
            }
            or status == 404
        ):

            raise WorkspaceNotFoundError(
                f"S3 object not found during {operation}."
            ) from exc

        if (
            code in {
                "PreconditionFailed",
                "412",
            }
            or status == 412
        ):

            raise WorkspaceIntegrityError(
                f"S3 object identity changed during "
                f"{operation}."
            ) from exc

        raise WorkspaceStorageError(
            f"S3 operation failed during {operation}. "
            f"AWS error: {code or 'unknown'}."
        ) from exc

    # --------------------------------------------------------
    # Validate staging request
    # --------------------------------------------------------

    def _validate_staging_request(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> None:

        if execution.status != ExecutionStatus.PREPARING:
            raise WorkspaceIntegrityError(
                "Execution must be in PREPARING "
                "state before staging."
            )

        if execution.cancel_requested:
            raise WorkspaceConflictError(
                "Cannot stage an execution with "
                "a pending cancellation request."
            )

        if (
            workspace.execution_id
            != execution.execution_id
        ):
            raise WorkspaceIntegrityError(
                "Workspace identity does not match "
                "the execution."
            )

        self._validate_workspace_path(workspace)

    # --------------------------------------------------------
    # Stage exact artifact revision
    # --------------------------------------------------------

    def stage_artifact(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> dict:

        self._validate_staging_request(
            execution,
            workspace,
        )

        self._validate_workspace_directory(
            workspace,
            workspace.artifact_dir,
        )

        try:

            artifact = get_artifact(
                artifact_id=execution.artifact.artifact_id,
                version=execution.artifact.version,
            )

        except ArtifactNotFound as exc:

            raise WorkspaceNotFoundError(
                "Requested transformation artifact "
                "revision does not exist."
            ) from exc

        except ArtifactStorageError as exc:

            raise WorkspaceIntegrityError(
                "Stored artifact metadata is invalid."
            ) from exc

        except ClientError as exc:

            self._raise_s3_error(
                exc,
                operation="read artifact metadata",
            )

        except BotoCoreError as exc:

            raise WorkspaceStorageError(
                "Unable to retrieve artifact metadata."
            ) from exc

        # Verify execution provenance against
        # the persisted artifact metadata.

        if (
            artifact.artifact_id
            != execution.artifact.artifact_id

            or artifact.version
            != execution.artifact.version

            or artifact.checksum
            != execution.artifact_checksum

            or artifact.source
            != execution.source

            or artifact.target
            != execution.target

            or artifact.mapping
            != execution.mapping

            or artifact.spark_version
            != execution.runtime.spark_version
        ):

            raise WorkspaceIntegrityError(
                "Artifact provenance does not match "
                "the execution metadata."
            )

        key = (
            f"{self.artifact_prefix}"
            f"{artifact.artifact_id}/"
            f"v{artifact.version}/"
            "transformation.py"
        )

        try:

            metadata = self.s3.head_object(key)

            if (
                metadata["size_bytes"]
                != artifact.size_bytes
            ):

                raise WorkspaceIntegrityError(
                    "Stored artifact size does not "
                    "match its metadata."
                )

            result = self.s3.download_object(
                key=key,
                destination=workspace.artifact_path,
                expected_etag=metadata["etag"],
                expected_size_bytes=artifact.size_bytes,
                version_id=metadata["version_id"],
                expected_checksum=artifact.checksum,
            )

        except ClientError as exc:

            self._raise_s3_error(
                exc,
                operation="stage transformation artifact",
            )

        except FileExistsError as exc:

            raise WorkspaceConflictError(
                "Transformation artifact is already staged."
            ) from exc

        except ValueError as exc:

            raise WorkspaceIntegrityError(
                "Transformation artifact failed "
                "download integrity verification."
            ) from exc

        except (BotoCoreError, OSError) as exc:

            raise WorkspaceStorageError(
                "Unable to stage transformation artifact."
            ) from exc

        return result

    # --------------------------------------------------------
    # Stage exact source input
    # --------------------------------------------------------

    def stage_input(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> dict:

        self._validate_staging_request(
            execution,
            workspace,
        )

        self._validate_workspace_directory(
            workspace,
            workspace.input_dir,
        )

        source = execution.input

        self._validate_input_key(
            source.key
        )

        if source.bucket != self.s3.bucket:
            raise WorkspaceIntegrityError(
                "Execution input bucket does not match "
                "the configured storage bucket."
            )

        try:

            result = self.s3.download_object(
                key=source.key,
                destination=workspace.input_path,
                expected_etag=source.etag,
                expected_size_bytes=source.size_bytes,
                version_id=source.version_id,
                expected_checksum=source.checksum,
            )

        except ClientError as exc:

            self._raise_s3_error(
                exc,
                operation="stage source input",
            )

        except FileExistsError as exc:

            raise WorkspaceConflictError(
                "Source input is already staged."
            ) from exc

        except ValueError as exc:

            raise WorkspaceIntegrityError(
                "Source input failed download "
                "integrity verification."
            ) from exc

        except (BotoCoreError, OSError) as exc:

            raise WorkspaceStorageError(
                "Unable to stage source input."
            ) from exc

        return result

    # --------------------------------------------------------
    # Prepare complete execution workspace
    # --------------------------------------------------------

    def prepare_execution(
        self,
        execution: JobExecution,
    ) -> StagedExecution:

        workspace = self._build_workspace(
            execution.execution_id
        )

        self._validate_staging_request(
            execution,
            workspace,
        )

        workspace = self.create_workspace(
            execution.execution_id
        )

        artifact_result = self.stage_artifact(
            execution,
            workspace,
        )

        input_result = self.stage_input(
            execution,
            workspace,
        )

        # Spark requires a nonexistent output root
        # because the generated script uses
        # error-if-exists output semantics.

        if (
            workspace.output_root.exists()
            or self._is_link(workspace.output_root)
        ):

            raise WorkspaceConflictError(
                "Spark output root must not exist "
                "before execution."
            )

        return StagedExecution(
            workspace=workspace,
            artifact_checksum=artifact_result["checksum"],
            artifact_size_bytes=artifact_result["size_bytes"],
            input_checksum=input_result["checksum"],
            input_size_bytes=input_result["size_bytes"],
        )

    # --------------------------------------------------------
    # Check workspace existence
    # --------------------------------------------------------

    def workspace_exists(
        self,
        execution_id: UUID | str,
    ) -> bool:

        workspace = self._build_workspace(
            execution_id
        )

        self._validate_workspace_path(workspace)

        return workspace.root.exists()

    # --------------------------------------------------------
    # Safe workspace cleanup
    # --------------------------------------------------------

    def cleanup_workspace(
        self,
        execution_id: UUID | str,
    ) -> bool:

        workspace = self._build_workspace(
            execution_id
        )

        self._validate_workspace_path(workspace)

        if not workspace.root.exists():
            return False

        if not workspace.root.is_dir():
            raise WorkspaceCleanupError(
                "Execution workspace is not a directory."
            )

        try:

            # Refuse cleanup if the workspace contains
            # unexpected symlinks or Windows junctions.

            for path in workspace.root.rglob("*"):

                if self._is_link(path):

                    raise WorkspaceCleanupError(
                        "Workspace contains a filesystem "
                        f"link: {path.name}"
                    )

            shutil.rmtree(
                workspace.root
            )

        except OSError as exc:

            raise WorkspaceCleanupError(
                f"Unable to remove workspace for "
                f"execution {workspace.execution_id}."
            ) from exc

        if workspace.root.exists():
            raise WorkspaceCleanupError(
                "Workspace cleanup could not be confirmed."
            )

        return True
