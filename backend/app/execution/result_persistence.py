
import hashlib
import json
import os

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.models.job_execution import (
    ExecutionStatus,
    ExecutionSummary,
    JobExecution,
)

from app.execution.workspace_manager import (
    ExecutionWorkspace,
)

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)

from app.core.config import (
    S3_PROCESSED_PREFIX,
    S3_JOB_EXECUTION_PREFIX,
)

from app.models.job_execution import (
    ExecutionOutputFile,
    ExecutionOutputs,
)

from app.services.s3_service import (
    S3Service,
)


# ============================================================
# Result persistence exceptions
# ============================================================

class ResultPersistenceError(Exception):
    pass


class ResultNotFoundError(ResultPersistenceError):
    pass


class ResultIntegrityError(ResultPersistenceError):
    pass


class ResultConflictError(ResultPersistenceError):
    pass


class ResultStorageError(ResultPersistenceError):
    pass


class ResultStateError(ResultPersistenceError):
    pass


# ============================================================
# Local consolidated file metadata
# ============================================================

@dataclass(frozen=True)
class ConsolidatedFile:

    path: Path

    size_bytes: int

    checksum: str

    record_count: int

    content_type: str


# ============================================================
# Consolidated execution result
# ============================================================

@dataclass(frozen=True)
class ConsolidatedExecutionResult:

    summary: ExecutionSummary

    accepted: ConsolidatedFile

    rejected: ConsolidatedFile

    summary_file: ConsolidatedFile


# ============================================================
# Persisted execution result
# ============================================================

@dataclass(frozen=True)
class PersistedExecutionResult:

    summary: ExecutionSummary

    outputs: ExecutionOutputs

    log_file: ExecutionOutputFile

# ============================================================
# Result persistence
# ============================================================

class ResultPersistence:

    # --------------------------------------------------------
    # Validate execution state
    # --------------------------------------------------------

    def __init__(
        self,
        s3_service: S3Service | None = None,
    ):

        self.s3 = (
            s3_service
            if s3_service is not None
            else S3Service()
        )

        self.processed_prefix = (
            S3_PROCESSED_PREFIX.rstrip("/")
            + "/"
        )

        self.execution_prefix = (
            S3_JOB_EXECUTION_PREFIX.rstrip("/")
            + "/"
        )

        if self.processed_prefix == "/":

            raise ValueError(
                "Processed output prefix "
                "must not be empty."
            )

        if self.execution_prefix == "/":

            raise ValueError(
                "Execution metadata prefix "
                "must not be empty."
            )

    @staticmethod
    def _validate_execution(
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> None:

        if execution.status != (
            ExecutionStatus.PERSISTING
        ):

            raise ResultStateError(
                "Execution must be in PERSISTING "
                "state before result consolidation."
            )

        if execution.cancel_requested:

            raise ResultStateError(
                "Cannot persist results for an "
                "execution with pending cancellation."
            )

        if (
            execution.execution_id
            != workspace.execution_id
        ):

            raise ResultIntegrityError(
                "Execution and workspace "
                "identities do not match."
            )

    # --------------------------------------------------------
    # Validate directory
    # --------------------------------------------------------

    @staticmethod
    def _validate_directory(
        directory: Path,
    ) -> None:

        if not directory.is_dir():

            raise ResultNotFoundError(
                f"Required directory does not exist: "
                f"{directory}"
            )

        if (
            directory.is_symlink()
            or directory.resolve() != directory
        ):

            raise ResultIntegrityError(
                f"Invalid result directory: "
                f"{directory}"
            )

    # --------------------------------------------------------
    # Validate regular file
    # --------------------------------------------------------

    @staticmethod
    def _validate_file(
        path: Path,
    ) -> None:

        if not path.is_file():

            raise ResultNotFoundError(
                f"Required file does not exist: "
                f"{path}"
            )

        if (
            path.is_symlink()
            or path.resolve() != path
        ):

            raise ResultIntegrityError(
                f"Invalid result file: {path}"
            )

    # --------------------------------------------------------
    # Discover Spark output partitions
    # --------------------------------------------------------

    def discover_partitions(
        self,
        directory: Path,
    ) -> tuple[Path, ...]:

        self._validate_directory(
            directory
        )

        success_marker = (
            directory / "_SUCCESS"
        )

        self._validate_file(
            success_marker
        )

        partitions = []

        for path in directory.iterdir():

            if (
                path.name.startswith("part-")
                and path.name.endswith(".json")
            ):

                self._validate_file(path)

                partitions.append(path)

        return tuple(
            sorted(
                partitions,
                key=lambda path: path.name,
            )
        )

    # --------------------------------------------------------
    # Verify Spark output structure
    # --------------------------------------------------------

    def verify_output_structure(
        self,
        workspace: ExecutionWorkspace,
    ) -> dict[str, tuple[Path, ...]]:

        self._validate_directory(
            workspace.root
        )

        self._validate_directory(
            workspace.results_dir
        )

        self._validate_directory(
            workspace.output_root
        )

        return {
            "accepted": self.discover_partitions(
                workspace.accepted_dir
            ),

            "rejected": self.discover_partitions(
                workspace.rejected_dir
            ),

            "summary": self.discover_partitions(
                workspace.summary_dir
            ),
        }

    # --------------------------------------------------------
    # Reject nonstandard JSON numeric constants
    # --------------------------------------------------------

    @staticmethod
    def _reject_json_constant(
        value: str,
    ):

        raise ValueError(
            f"Invalid JSON numeric constant: "
            f"{value}"
        )

    # --------------------------------------------------------
    # Parse a single JSON object
    # --------------------------------------------------------

    @classmethod
    def _parse_json_record(
        cls,
        raw_line: bytes,
        *,
        path: Path,
        line_number: int,
    ) -> dict:

        try:

            record = json.loads(
                raw_line.decode("utf-8"),
                parse_constant=(
                    cls._reject_json_constant
                ),
            )

        except (
            UnicodeDecodeError,
            ValueError,
        ) as exc:

            raise ResultIntegrityError(
                f"Invalid JSON record in "
                f"{path.name}, "
                f"line {line_number}."
            ) from exc

        if not isinstance(record, dict):

            raise ResultIntegrityError(
                f"Expected a JSON object in "
                f"{path.name}, "
                f"line {line_number}."
            )

        return record

    # --------------------------------------------------------
    # Count physical input records
    # --------------------------------------------------------

    def count_input_records(
        self,
        workspace: ExecutionWorkspace,
    ) -> int:

        self._validate_file(
            workspace.input_path
        )

        try:

            with workspace.input_path.open(
                "rb"
            ) as file:

                return sum(
                    1 for _ in file
                )

        except OSError as exc:

            raise ResultStorageError(
                "Unable to count staged "
                "source records."
            ) from exc

    # --------------------------------------------------------
    # Read Spark-generated summary
    # --------------------------------------------------------

    def read_spark_summary(
        self,
        partitions: tuple[Path, ...],
    ) -> ExecutionSummary:

        summary_record = None

        try:

            for path in partitions:

                self._validate_file(path)

                with path.open("rb") as file:

                    for line_number, raw_line in enumerate(
                        file,
                        start=1,
                    ):

                        record = (
                            self._parse_json_record(
                                raw_line,
                                path=path,
                                line_number=line_number,
                            )
                        )

                        if summary_record is not None:

                            raise ResultIntegrityError(
                                "Spark summary contains "
                                "more than one record."
                            )

                        summary_record = record

        except OSError as exc:

            raise ResultStorageError(
                "Unable to read Spark summary."
            ) from exc

        if summary_record is None:

            raise ResultIntegrityError(
                "Spark summary contains no records."
            )

        try:

            return ExecutionSummary.model_validate(
                summary_record
            )

        except ValueError as exc:

            raise ResultIntegrityError(
                "Spark summary failed "
                "validation."
            ) from exc

    # --------------------------------------------------------
    # Validate destination
    # --------------------------------------------------------

    def _validate_destination(
        self,
        destination: Path,
    ) -> None:

        self._validate_directory(
            destination.parent
        )

        if (
            destination.exists()
            or destination.is_symlink()
        ):

            raise ResultConflictError(
                f"Consolidated file already exists: "
                f"{destination.name}"
            )

    # --------------------------------------------------------
    # Publish temporary file without overwriting
    # --------------------------------------------------------

    @staticmethod
    def _publish_file(
        temporary_path: Path,
        destination: Path,
    ) -> None:

        try:

            destination.hardlink_to(
                temporary_path
            )

        except FileExistsError as exc:

            raise ResultConflictError(
                f"Destination already exists: "
                f"{destination.name}"
            ) from exc

        except OSError as exc:

            raise ResultStorageError(
                f"Unable to publish consolidated file: "
                f"{destination.name}"
            ) from exc

    # --------------------------------------------------------
    # Consolidate Spark NDJSON partitions
    # --------------------------------------------------------

    def consolidate_partitions(
        self,
        partitions: tuple[Path, ...],
        destination: Path,
    ) -> ConsolidatedFile:

        self._validate_destination(
            destination
        )

        temporary_path = (
            destination.with_name(
                f".{destination.name}."
                f"{uuid4().hex}.part"
            )
        )

        digest = hashlib.sha256()

        record_count = 0

        size_bytes = 0

        temporary_created = False

        try:

            with temporary_path.open(
                "xb"
            ) as output:

                temporary_created = True

                for partition in partitions:

                    self._validate_file(
                        partition
                    )

                    with partition.open(
                        "rb"
                    ) as source:

                        for line_number, raw_line in enumerate(
                            source,
                            start=1,
                        ):

                            # Validate each record without
                            # changing its JSON representation.

                            self._parse_json_record(
                                raw_line,
                                path=partition,
                                line_number=line_number,
                            )

                            # Normalize line endings.
                            #
                            # Ensure exactly one newline
                            # terminates every record.

                            normalized_line = (
                                raw_line.rstrip(
                                    b"\r\n"
                                )
                                + b"\n"
                            )

                            output.write(
                                normalized_line
                            )

                            digest.update(
                                normalized_line
                            )

                            size_bytes += len(
                                normalized_line
                            )

                            record_count += 1

                output.flush()

                os.fsync(
                    output.fileno()
                )

            self._publish_file(
                temporary_path,
                destination,
            )

        except OSError as exc:

            raise ResultStorageError(
                f"Unable to consolidate "
                f"{destination.name}."
            ) from exc

        finally:

            if temporary_created:

                temporary_path.unlink(
                    missing_ok=True
                )

        return ConsolidatedFile(
            path=destination,
            size_bytes=size_bytes,
            checksum=digest.hexdigest(),
            record_count=record_count,
            content_type="application/x-ndjson",
        )

    # --------------------------------------------------------
    # Reconcile independently measured record counts
    # --------------------------------------------------------

    @staticmethod
    def reconcile_counts(
        summary: ExecutionSummary,
        *,
        actual_input_count: int,
        actual_accepted_count: int,
        actual_rejected_count: int,
    ) -> None:

        if (
            actual_input_count
            != summary.input_count
        ):

            raise ResultIntegrityError(
                "Input record count mismatch. "
                f"Spark reported "
                f"{summary.input_count}, "
                f"but staged input contains "
                f"{actual_input_count} records."
            )

        if (
            actual_accepted_count
            != summary.accepted_count
        ):

            raise ResultIntegrityError(
                "Accepted record count mismatch. "
                f"Spark reported "
                f"{summary.accepted_count}, "
                f"but consolidated output contains "
                f"{actual_accepted_count} records."
            )

        if (
            actual_rejected_count
            != summary.rejected_count
        ):

            raise ResultIntegrityError(
                "Rejected record count mismatch. "
                f"Spark reported "
                f"{summary.rejected_count}, "
                f"but consolidated output contains "
                f"{actual_rejected_count} records."
            )

        if actual_input_count != (
            actual_accepted_count
            + actual_rejected_count
        ):

            raise ResultIntegrityError(
                "Record conservation check failed. "
                "Input count must equal accepted "
                "count plus rejected count."
            )

    # --------------------------------------------------------
    # Write canonical summary JSON
    # --------------------------------------------------------

    def write_summary(
        self,
        summary: ExecutionSummary,
        destination: Path,
    ) -> ConsolidatedFile:

        self._validate_destination(
            destination
        )

        payload = (
            json.dumps(
                summary.model_dump(
                    mode="json"
                ),
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")

        temporary_path = (
            destination.with_name(
                f".{destination.name}."
                f"{uuid4().hex}.part"
            )
        )

        temporary_created = False

        try:

            with temporary_path.open(
                "xb"
            ) as file:

                temporary_created = True

                file.write(payload)

                file.flush()

                os.fsync(
                    file.fileno()
                )

            self._publish_file(
                temporary_path,
                destination,
            )

        except OSError as exc:

            raise ResultStorageError(
                "Unable to write consolidated "
                "execution summary."
            ) from exc

        finally:

            if temporary_created:

                temporary_path.unlink(
                    missing_ok=True
                )

        return ConsolidatedFile(
            path=destination,
            size_bytes=len(payload),
            checksum=(
                hashlib.sha256(
                    payload
                ).hexdigest()
            ),
            record_count=1,
            content_type="application/json",
        )

    # --------------------------------------------------------
    # Consolidate complete execution results
    # --------------------------------------------------------

    def consolidate_results(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> ConsolidatedExecutionResult:

        self._validate_execution(
            execution,
            workspace,
        )

        self._validate_directory(
            workspace.consolidated_dir
        )

        # Reject existing consolidated outputs before
        # beginning any new consolidation work.

        for destination in (
            workspace.accepted_path,
            workspace.rejected_path,
            workspace.summary_path,
        ):

            self._validate_destination(
                destination
            )

        partitions = (
            self.verify_output_structure(
                workspace
            )
        )

        summary = self.read_spark_summary(
            partitions["summary"]
        )

        actual_input_count = (
            self.count_input_records(
                workspace
            )
        )

        # Fail before consolidation if Spark's input
        # count does not match the staged source.

        if (
            actual_input_count
            != summary.input_count
        ):

            raise ResultIntegrityError(
                "Spark input count does not match "
                "the staged source record count."
            )

        if (
            execution.summary is not None
            and execution.summary != summary
        ):

            raise ResultIntegrityError(
                "Spark summary does not match "
                "existing execution metadata."
            )

        accepted = (
            self.consolidate_partitions(
                partitions=partitions["accepted"],
                destination=workspace.accepted_path,
            )
        )

        rejected = (
            self.consolidate_partitions(
                partitions=partitions["rejected"],
                destination=workspace.rejected_path,
            )
        )

        self.reconcile_counts(
            summary,
            actual_input_count=actual_input_count,
            actual_accepted_count=(
                accepted.record_count
            ),
            actual_rejected_count=(
                rejected.record_count
            ),
        )

        summary_file = self.write_summary(
            summary=summary,
            destination=workspace.summary_path,
        )

        return ConsolidatedExecutionResult(
            summary=summary,
            accepted=accepted,
            rejected=rejected,
            summary_file=summary_file,
        )

    # ========================================================
    # R5.5 — S3 result persistence
    # ========================================================

    @staticmethod
    def _raise_s3_error(exc: ClientError, *, key: str) -> None:
        code = str(exc.response.get('Error', {}).get('Code', ''))
        status = exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode')
        if code in {'PreconditionFailed', 'ConditionalRequestConflict', '409', '412'} or status in {409, 412}:
            raise ResultConflictError(f'Execution output already exists or conflicts with another write: {key}') from exc
        if code in {'BadDigest', 'InvalidDigest', 'ChecksumMismatch'}:
            raise ResultIntegrityError(f'S3 rejected the uploaded file checksum: {key}') from exc
        raise ResultStorageError(f'S3 persistence failed for {key}. AWS error: {code or "unknown"}.') from exc

    def build_output_keys(self, execution: JobExecution) -> dict[str, str]:
        execution_id = str(execution.execution_id)
        output_prefix = f'{self.processed_prefix}{execution_id}/'
        log_prefix = f'{self.execution_prefix}{execution_id}/'
        return {
            'accepted': output_prefix + 'accepted.ndjson',
            'rejected': output_prefix + 'rejected.ndjson',
            'summary': output_prefix + 'summary.json',
            'log': log_prefix + 'execution.log',
        }

    def inspect_local_file(self, path: Path, *, content_type: str, record_count: int = 0) -> ConsolidatedFile:
        self._validate_file(path)
        digest = hashlib.sha256()
        size_bytes = 0
        try:
            with path.open('rb') as file:
                while True:
                    chunk = file.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    size_bytes += len(chunk)
        except OSError as exc:
            raise ResultStorageError(f'Unable to inspect local file: {path.name}') from exc
        return ConsolidatedFile(path=path, size_bytes=size_bytes, checksum=digest.hexdigest(), record_count=record_count, content_type=content_type)

    def upload_result_file(self, key: str, file: ConsolidatedFile) -> ExecutionOutputFile:
        self._validate_file(file.path)
        try:
            result = self.s3.upload_file(
                key=key, source=file.path, content_type=file.content_type,
                expected_size_bytes=file.size_bytes, expected_checksum=file.checksum,
            )
        except ClientError as exc:
            self._raise_s3_error(exc, key=key)
        except ValueError as exc:
            raise ResultIntegrityError(f'File integrity verification failed during persistence: {file.path.name}') from exc
        except (BotoCoreError, OSError) as exc:
            raise ResultStorageError(f'Unable to persist execution file: {file.path.name}') from exc
        if (result['key'] != key or result['size_bytes'] != file.size_bytes
                or result['checksum'] != file.checksum or result['content_type'] != file.content_type):
            raise ResultIntegrityError('Uploaded object metadata does not match the local file metadata.')
        return ExecutionOutputFile(key=result['key'], size_bytes=result['size_bytes'], checksum=result['checksum'], content_type=result['content_type'])

    def persist_execution_log(self, execution: JobExecution, workspace: ExecutionWorkspace) -> ExecutionOutputFile:
        if execution.execution_id != workspace.execution_id:
            raise ResultIntegrityError('Execution and workspace identities do not match.')
        if execution.status not in {ExecutionStatus.PREPARING, ExecutionStatus.RUNNING, ExecutionStatus.PERSISTING}:
            raise ResultStateError('Execution logs must be persisted before the terminal state transition.')
        keys = self.build_output_keys(execution)
        log_file = self.inspect_local_file(workspace.log_path, content_type='text/plain; charset=utf-8')
        return self.upload_result_file(key=keys['log'], file=log_file)

    def _validate_consolidated_result(self, execution: JobExecution, workspace: ExecutionWorkspace, consolidated: ConsolidatedExecutionResult) -> None:
        self._validate_execution(execution, workspace)
        expected_files = (
            (consolidated.accepted, workspace.accepted_path, 'application/x-ndjson'),
            (consolidated.rejected, workspace.rejected_path, 'application/x-ndjson'),
            (consolidated.summary_file, workspace.summary_path, 'application/json'),
        )
        for file, expected_path, expected_content_type in expected_files:
            if file.path != expected_path:
                raise ResultIntegrityError('Consolidated file path does not match the execution workspace.')
            if file.content_type != expected_content_type:
                raise ResultIntegrityError('Unexpected consolidated file content type.')
            self._validate_file(file.path)
            if file.path.stat().st_size != file.size_bytes:
                raise ResultIntegrityError('Consolidated file size has changed.')
        if consolidated.accepted.record_count != consolidated.summary.accepted_count:
            raise ResultIntegrityError('Accepted record metadata does not match the execution summary.')
        if consolidated.rejected.record_count != consolidated.summary.rejected_count:
            raise ResultIntegrityError('Rejected record metadata does not match the execution summary.')
        if consolidated.summary_file.record_count != 1:
            raise ResultIntegrityError('Consolidated summary must contain exactly one record.')
        if execution.summary is not None and execution.summary != consolidated.summary:
            raise ResultIntegrityError('Consolidated summary does not match execution metadata.')

    def persist_consolidated_results(self, execution: JobExecution, workspace: ExecutionWorkspace, consolidated: ConsolidatedExecutionResult) -> PersistedExecutionResult:
        self._validate_consolidated_result(execution, workspace, consolidated)
        log_file = self.inspect_local_file(workspace.log_path, content_type='text/plain; charset=utf-8')
        keys = self.build_output_keys(execution)
        accepted_output = self.upload_result_file(key=keys['accepted'], file=consolidated.accepted)
        rejected_output = self.upload_result_file(key=keys['rejected'], file=consolidated.rejected)
        summary_output = self.upload_result_file(key=keys['summary'], file=consolidated.summary_file)
        persisted_log = self.upload_result_file(key=keys['log'], file=log_file)
        outputs = ExecutionOutputs(accepted=accepted_output, rejected=rejected_output, summary=summary_output)
        return PersistedExecutionResult(summary=consolidated.summary, outputs=outputs, log_file=persisted_log)

    def persist_results(self, execution: JobExecution, workspace: ExecutionWorkspace) -> PersistedExecutionResult:
        self._validate_execution(execution, workspace)
        consolidated = self.consolidate_results(execution=execution, workspace=workspace)
        return self.persist_consolidated_results(execution=execution, workspace=workspace, consolidated=consolidated)
