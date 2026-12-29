
import unittest

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import ValidationError

from app.models.job_execution import (
    ExecutionStatus,
    ExecutionSummary,
    ExecutionOutputs,
    ExecutionFailure,
    JobExecutionCreate,
    JobExecution,
    is_terminal_status,
    is_valid_transition,
)


CHECKSUM = "a" * 64

NOW = datetime.now(timezone.utc)


# ============================================================
# Test fixtures
# ============================================================

def make_output_file(key, content_type="application/x-ndjson"):
    return {
        "key": key,
        "size_bytes": 100,
        "checksum": CHECKSUM,
        "content_type": content_type,
    }


def make_summary():
    return {
        "input_count": 10,
        "accepted_count": 6,
        "rejected_count": 4,
    }


def make_request():
    return {
        "name": "Healthcare transformation test",
        "description": "Execution model contract test",
        "artifact": {
            "artifact_id": str(uuid4()),
            "version": 1,
        },
        "input_key": "raw/test.ndjson",
    }


def make_execution(status=ExecutionStatus.QUEUED):
    execution_id = str(uuid4())

    output_prefix = f"processed/{execution_id}/"

    metadata_prefix = (
        f"metadata/job_executions/{execution_id}/"
    )

    data = {
        "execution_id": execution_id,
        "name": "Healthcare transformation test",
        "description": "Execution model contract test",

        "artifact": {
            "artifact_id": str(uuid4()),
            "version": 1,
        },

        "artifact_checksum": CHECKSUM,

        "source": {
            "source_id": str(uuid4()),
            "version": 1,
        },

        "target": {
            "target_id": str(uuid4()),
            "version": 1,
        },

        "mapping": {
            "mapping_id": str(uuid4()),
            "version": 1,
        },

        "input": {
            "bucket": "test-bucket",
            "key": "raw/test.ndjson",
            "size_bytes": 5014,
            "etag": '"test-etag"',
            "version_id": None,
            "last_modified": NOW,
            "checksum": None,
        },

        "runtime": {
            "docker_image": "apache/spark:3.5.0-python3",
            "spark_version": "3.5.0",
            "spark_master": "local[2]",
            "docker_cpus": 2,
            "docker_memory": "3g",
            "driver_memory": "1g",
            "timeout_seconds": 600,
            "container_name": (
                f"spark-execution-{execution_id}"
            ),
            "container_id": None,
        },

        "status": status,
        "cancel_requested": False,

        "summary": None,
        "outputs": None,
        "failure": None,
        "log_file": None,

        "created_at": NOW,
        "updated_at": NOW,
        "started_at": None,
        "finished_at": None,
    }

    if status != ExecutionStatus.QUEUED:
        data["started_at"] = NOW + timedelta(seconds=1)
        data["updated_at"] = NOW + timedelta(seconds=1)

    if status in {
        ExecutionStatus.RUNNING,
        ExecutionStatus.PERSISTING,
        ExecutionStatus.SUCCEEDED,
    }:
        data["input"]["checksum"] = CHECKSUM
        data["runtime"]["container_id"] = "test-container-id"

    if status in {
        ExecutionStatus.PERSISTING,
        ExecutionStatus.SUCCEEDED,
    }:
        data["summary"] = make_summary()

    if status == ExecutionStatus.SUCCEEDED:
        data["outputs"] = {
            "accepted": make_output_file(
                output_prefix + "accepted.ndjson"
            ),
            "rejected": make_output_file(
                output_prefix + "rejected.ndjson"
            ),
            "summary": make_output_file(
                output_prefix + "summary.json",
                "application/json",
            ),
        }

        data["log_file"] = make_output_file(
            metadata_prefix + "execution.log",
            "text/plain",
        )

    if status == ExecutionStatus.FAILED:
        data["failure"] = {
            "stage": ExecutionStatus.RUNNING,
            "code": "SPARK_EXECUTION_FAILED",
            "message": "Spark exited with an error.",
            "exit_code": 1,
            "occurred_at": NOW + timedelta(seconds=10),
        }

    if status == ExecutionStatus.CANCELLED:
        data["cancel_requested"] = True

    if is_terminal_status(status):
        data["finished_at"] = NOW + timedelta(seconds=20)
        data["updated_at"] = data["finished_at"]

    return data


# ============================================================
# Submission request tests
# ============================================================

class JobExecutionCreateTests(unittest.TestCase):

    def test_valid_request(self):
        model = JobExecutionCreate.model_validate(
            make_request()
        )

        self.assertEqual(model.artifact.version, 1)
        self.assertEqual(model.input_key, "raw/test.ndjson")

    def test_default_description(self):
        data = make_request()
        del data["description"]

        model = JobExecutionCreate.model_validate(data)

        self.assertEqual(model.description, "")

    def test_blank_name_rejected(self):
        data = make_request()
        data["name"] = "   "

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_blank_input_key_rejected(self):
        data = make_request()
        data["input_key"] = "   "

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_invalid_artifact_uuid_rejected(self):
        data = make_request()
        data["artifact"]["artifact_id"] = "invalid"

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_invalid_artifact_version_rejected(self):
        data = make_request()
        data["artifact"]["version"] = 0

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_unknown_field_rejected(self):
        data = make_request()
        data["docker_command"] = "untrusted-command"

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_missing_input_key_rejected(self):
        data = make_request()
        del data["input_key"]

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_name_length_limit(self):
        data = make_request()
        data["name"] = "x" * 201

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)

    def test_description_length_limit(self):
        data = make_request()
        data["description"] = "x" * 2001

        with self.assertRaises(ValidationError):
            JobExecutionCreate.model_validate(data)


# ============================================================
# Execution summary tests
# ============================================================

class ExecutionSummaryTests(unittest.TestCase):

    def test_valid_summary(self):
        summary = ExecutionSummary.model_validate(
            make_summary()
        )

        self.assertEqual(summary.input_count, 10)
        self.assertEqual(summary.accepted_count, 6)
        self.assertEqual(summary.rejected_count, 4)

    def test_empty_dataset(self):
        summary = ExecutionSummary(
            input_count=0,
            accepted_count=0,
            rejected_count=0,
        )

        self.assertEqual(summary.input_count, 0)

    def test_all_records_accepted(self):
        summary = ExecutionSummary(
            input_count=10,
            accepted_count=10,
            rejected_count=0,
        )

        self.assertEqual(summary.rejected_count, 0)

    def test_all_records_rejected(self):
        summary = ExecutionSummary(
            input_count=10,
            accepted_count=0,
            rejected_count=10,
        )

        self.assertEqual(summary.accepted_count, 0)

    def test_reconciliation_failure(self):
        with self.assertRaises(ValidationError):
            ExecutionSummary(
                input_count=10,
                accepted_count=6,
                rejected_count=3,
            )

    def test_negative_count_rejected(self):
        with self.assertRaises(ValidationError):
            ExecutionSummary(
                input_count=10,
                accepted_count=11,
                rejected_count=-1,
            )

    def test_string_count_rejected(self):
        with self.assertRaises(ValidationError):
            ExecutionSummary(
                input_count="10",
                accepted_count=6,
                rejected_count=4,
            )

    def test_float_count_rejected(self):
        with self.assertRaises(ValidationError):
            ExecutionSummary(
                input_count=10.0,
                accepted_count=6,
                rejected_count=4,
            )

    def test_boolean_count_rejected(self):
        with self.assertRaises(ValidationError):
            ExecutionSummary(
                input_count=True,
                accepted_count=1,
                rejected_count=0,
            )


# ============================================================
# State machine tests
# ============================================================

class ExecutionTransitionTests(unittest.TestCase):

    def test_complete_transition_matrix(self):
        expected = {
            ExecutionStatus.QUEUED: {
                ExecutionStatus.PREPARING,
                ExecutionStatus.FAILED,
                ExecutionStatus.CANCELLED,
            },
            ExecutionStatus.PREPARING: {
                ExecutionStatus.RUNNING,
                ExecutionStatus.FAILED,
                ExecutionStatus.CANCELLED,
            },
            ExecutionStatus.RUNNING: {
                ExecutionStatus.PERSISTING,
                ExecutionStatus.FAILED,
                ExecutionStatus.CANCELLED,
            },
            ExecutionStatus.PERSISTING: {
                ExecutionStatus.SUCCEEDED,
                ExecutionStatus.FAILED,
            },
            ExecutionStatus.SUCCEEDED: set(),
            ExecutionStatus.FAILED: set(),
            ExecutionStatus.CANCELLED: set(),
        }

        for current in ExecutionStatus:
            for target in ExecutionStatus:
                with self.subTest(
                    current=current,
                    target=target,
                ):
                    self.assertEqual(
                        is_valid_transition(current, target),
                        target in expected[current],
                    )

    def test_terminal_statuses(self):
        terminal = {
            ExecutionStatus.SUCCEEDED,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        }

        for status in ExecutionStatus:
            with self.subTest(status=status):
                self.assertEqual(
                    is_terminal_status(status),
                    status in terminal,
                )


# ============================================================
# Execution snapshot tests
# ============================================================

class JobExecutionTests(unittest.TestCase):

    def test_all_valid_lifecycle_snapshots(self):
        for status in ExecutionStatus:
            with self.subTest(status=status):
                execution = JobExecution.model_validate(
                    make_execution(status)
                )

                self.assertEqual(execution.status, status)

    def test_terminal_status_requires_finished_at(self):
        for status in {
            ExecutionStatus.SUCCEEDED,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        }:
            with self.subTest(status=status):
                data = make_execution(status)
                data["finished_at"] = None

                with self.assertRaises(ValidationError):
                    JobExecution.model_validate(data)

    def test_nonterminal_status_forbids_finished_at(self):
        for status in {
            ExecutionStatus.QUEUED,
            ExecutionStatus.PREPARING,
            ExecutionStatus.RUNNING,
            ExecutionStatus.PERSISTING,
        }:
            with self.subTest(status=status):
                data = make_execution(status)
                data["finished_at"] = data["updated_at"]

                with self.assertRaises(ValidationError):
                    JobExecution.model_validate(data)

    def test_queued_cannot_have_started_at(self):
        data = make_execution()
        data["started_at"] = NOW

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_active_execution_requires_started_at(self):
        for status in {
            ExecutionStatus.PREPARING,
            ExecutionStatus.RUNNING,
            ExecutionStatus.PERSISTING,
            ExecutionStatus.SUCCEEDED,
        }:
            with self.subTest(status=status):
                data = make_execution(status)
                data["started_at"] = None

                with self.assertRaises(ValidationError):
                    JobExecution.model_validate(data)

    def test_running_requires_input_checksum(self):
        data = make_execution(ExecutionStatus.RUNNING)
        data["input"]["checksum"] = None

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_persisting_requires_container_id(self):
        data = make_execution(ExecutionStatus.PERSISTING)
        data["runtime"]["container_id"] = None

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_success_requires_summary(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["summary"] = None

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_success_requires_outputs(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["outputs"] = None

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_success_requires_log_file(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["log_file"] = None

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_outputs_not_published_before_success(self):
        successful = make_execution(
            ExecutionStatus.SUCCEEDED
        )

        for status in ExecutionStatus:
            if status == ExecutionStatus.SUCCEEDED:
                continue

            with self.subTest(status=status):
                data = make_execution(status)
                data["outputs"] = successful["outputs"]

                with self.assertRaises(ValidationError):
                    JobExecution.model_validate(data)

    def test_summary_not_available_while_running(self):
        data = make_execution(ExecutionStatus.RUNNING)
        data["summary"] = make_summary()

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_failed_requires_failure_diagnostics(self):
        data = make_execution(ExecutionStatus.FAILED)
        data["failure"] = None

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_success_cannot_have_failure_diagnostics(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)

        failed = make_execution(ExecutionStatus.FAILED)
        data["failure"] = failed["failure"]

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_cancelled_requires_cancellation_request(self):
        data = make_execution(ExecutionStatus.CANCELLED)
        data["cancel_requested"] = False

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_persisting_forbids_cancellation(self):
        data = make_execution(ExecutionStatus.PERSISTING)
        data["cancel_requested"] = True

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_success_forbids_cancellation(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["cancel_requested"] = True

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_running_allows_cancellation_request(self):
        data = make_execution(ExecutionStatus.RUNNING)
        data["cancel_requested"] = True

        execution = JobExecution.model_validate(data)

        self.assertTrue(execution.cancel_requested)
        self.assertFalse(execution.is_cancellable)

    def test_invalid_artifact_checksum(self):
        data = make_execution()
        data["artifact_checksum"] = "invalid"

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_invalid_input_checksum(self):
        data = make_execution(ExecutionStatus.RUNNING)
        data["input"]["checksum"] = "invalid"

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_invalid_output_checksum(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["outputs"]["accepted"]["checksum"] = "invalid"

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_invalid_cpu_count(self):
        data = make_execution()
        data["runtime"]["docker_cpus"] = 0

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_invalid_timeout(self):
        data = make_execution()
        data["runtime"]["timeout_seconds"] = -1

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_negative_input_size(self):
        data = make_execution()
        data["input"]["size_bytes"] = -1

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_updated_at_before_created_at(self):
        data = make_execution()
        data["updated_at"] = NOW - timedelta(seconds=1)

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_started_at_before_created_at(self):
        data = make_execution(ExecutionStatus.RUNNING)
        data["started_at"] = NOW - timedelta(seconds=1)

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_started_at_after_updated_at(self):
        data = make_execution(ExecutionStatus.RUNNING)
        data["started_at"] = (
            data["updated_at"] + timedelta(seconds=1)
        )

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_finished_at_before_started_at(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["finished_at"] = NOW

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_finished_at_after_updated_at(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)
        data["finished_at"] = (
            data["updated_at"] + timedelta(seconds=1)
        )

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_naive_datetime_rejected(self):
        data = make_execution()
        data["created_at"] = NOW.replace(tzinfo=None)

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_failure_before_creation_rejected(self):
        data = make_execution(ExecutionStatus.FAILED)
        data["failure"]["occurred_at"] = (
            NOW - timedelta(seconds=1)
        )

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_failure_after_completion_rejected(self):
        data = make_execution(ExecutionStatus.FAILED)
        data["failure"]["occurred_at"] = (
            data["finished_at"] + timedelta(seconds=1)
        )

        with self.assertRaises(ValidationError):
            JobExecution.model_validate(data)

    def test_success_with_all_records_rejected(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)

        data["summary"] = {
            "input_count": 10,
            "accepted_count": 0,
            "rejected_count": 10,
        }

        data["outputs"]["accepted"]["size_bytes"] = 0

        execution = JobExecution.model_validate(data)

        self.assertEqual(
            execution.status,
            ExecutionStatus.SUCCEEDED,
        )

        self.assertEqual(
            execution.summary.accepted_count,
            0,
        )

    def test_success_with_zero_rejected_records(self):
        data = make_execution(ExecutionStatus.SUCCEEDED)

        data["summary"] = {
            "input_count": 10,
            "accepted_count": 10,
            "rejected_count": 0,
        }

        data["outputs"]["rejected"]["size_bytes"] = 0

        execution = JobExecution.model_validate(data)

        self.assertEqual(
            execution.summary.rejected_count,
            0,
        )

    def test_duration_seconds(self):
        execution = JobExecution.model_validate(
            make_execution(ExecutionStatus.SUCCEEDED)
        )

        self.assertEqual(execution.duration_seconds, 19.0)

    def test_unfinished_duration_is_none(self):
        execution = JobExecution.model_validate(
            make_execution(ExecutionStatus.RUNNING)
        )

        self.assertIsNone(execution.duration_seconds)

    def test_cancellable_states(self):
        cancellable = {
            ExecutionStatus.QUEUED,
            ExecutionStatus.PREPARING,
            ExecutionStatus.RUNNING,
        }

        for status in ExecutionStatus:
            with self.subTest(status=status):
                execution = JobExecution.model_validate(
                    make_execution(status)
                )

                self.assertEqual(
                    execution.is_cancellable,
                    status in cancellable,
                )

    def test_terminal_property(self):
        for status in ExecutionStatus:
            with self.subTest(status=status):
                execution = JobExecution.model_validate(
                    make_execution(status)
                )

                self.assertEqual(
                    execution.is_terminal,
                    is_terminal_status(status),
                )

    def test_json_serialization_roundtrip(self):
        for status in ExecutionStatus:
            with self.subTest(status=status):
                original = JobExecution.model_validate(
                    make_execution(status)
                )

                serialized = original.model_dump_json()

                restored = JobExecution.model_validate_json(
                    serialized
                )

                self.assertEqual(original, restored)

    def test_snapshot_revalidation(self):
        original = JobExecution.model_validate(
            make_execution()
        )

        updated = deepcopy(
            original.model_dump(mode="python")
        )

        updated["status"] = ExecutionStatus.PREPARING
        updated["started_at"] = NOW + timedelta(seconds=1)
        updated["updated_at"] = updated["started_at"]

        restored = JobExecution.model_validate(updated)

        self.assertEqual(
            restored.status,
            ExecutionStatus.PREPARING,
        )

        self.assertEqual(
            original.status,
            ExecutionStatus.QUEUED,
        )


# ============================================================
# Output and failure model tests
# ============================================================

class ExecutionDiagnosticsTests(unittest.TestCase):

    def test_duplicate_output_keys_rejected(self):
        data = make_execution(
            ExecutionStatus.SUCCEEDED
        )["outputs"]

        data["rejected"]["key"] = data["accepted"]["key"]

        with self.assertRaises(ValidationError):
            ExecutionOutputs.model_validate(data)

    def test_negative_output_size_rejected(self):
        data = make_execution(
            ExecutionStatus.SUCCEEDED
        )["outputs"]

        data["accepted"]["size_bytes"] = -1

        with self.assertRaises(ValidationError):
            ExecutionOutputs.model_validate(data)

    def test_terminal_failure_stage_rejected(self):
        data = make_execution(
            ExecutionStatus.FAILED
        )["failure"]

        for status in {
            ExecutionStatus.SUCCEEDED,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        }:
            with self.subTest(status=status):
                data["stage"] = status

                with self.assertRaises(ValidationError):
                    ExecutionFailure.model_validate(data)

    def test_failure_without_container_exit_code(self):
        data = {
            "stage": ExecutionStatus.PREPARING,
            "code": "INPUT_DOWNLOAD_FAILED",
            "message": "Unable to download source file.",
            "occurred_at": NOW,
        }

        failure = ExecutionFailure.model_validate(data)

        self.assertIsNone(failure.exit_code)


# ============================================================
# Test runner
# ============================================================

if __name__ == "__main__":
    unittest.main(verbosity=2)
