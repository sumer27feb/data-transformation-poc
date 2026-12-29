
import unittest

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.models.job_execution import (
    ExecutionStatus,
    JobExecution,
)

from app.services.s3_service import S3Service

from app.services.execution_repository import (
    ExecutionRepository,
    ExecutionNotFoundError,
    ExecutionConflictError,
    ExecutionStateError,
    ExecutionStorageError,
)

from test_job_execution import (
    make_execution,
    make_summary,
    make_output_file,
    CHECKSUM,
)


# ============================================================
# Live S3 repository integration tests
# ============================================================

class ExecutionRepositoryTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        cls.s3 = S3Service()

        cls.repository = ExecutionRepository(
            s3_service=cls.s3
        )

        cls.test_run_id = str(uuid4())

        cls.repository.prefix = (
            cls.repository.prefix
            + "_repository_tests/"
            + cls.test_run_id
            + "/"
        )

        print("\nRepository integration test configuration")
        print(f"Bucket: {cls.s3.bucket}")
        print(f"Prefix: {cls.repository.prefix}")

        # Verify SDK support before making S3 writes.

        operation = (
            cls.s3.client.meta.service_model
            .operation_model("PutObject")
        )

        supported_parameters = (
            operation.input_shape.members
        )

        for parameter in ("IfMatch", "IfNoneMatch"):

            if parameter not in supported_parameters:
                raise RuntimeError(
                    f"Installed botocore does not support "
                    f"PutObject.{parameter}."
                )

        print("Conditional write SDK support: OK\n")

    @classmethod
    def tearDownClass(cls):

        # Do not require additional S3 DeleteObject
        # permissions merely for integration testing.

        print("\nIntegration test objects retained at:")
        print(
            f"s3://{cls.s3.bucket}/"
            f"{cls.repository.prefix}"
        )

    # ========================================================
    # Test helpers
    # ========================================================

    def create_queued(self):

        data = make_execution(
            ExecutionStatus.QUEUED
        )

        now = datetime.now(timezone.utc)

        data["created_at"] = now
        data["updated_at"] = now

        execution = JobExecution.model_validate(data)

        return self.repository.create_execution(
            execution
        )

    def build_update(
        self,
        snapshot,
        *,
        status=None,
        changes=None,
    ):

        data = snapshot.execution.model_dump(
            mode="python"
        )

        now = max(
            datetime.now(timezone.utc),
            snapshot.execution.updated_at
            + timedelta(microseconds=1),
        )

        data["updated_at"] = now

        if status is not None:
            data["status"] = status

        if status == ExecutionStatus.PREPARING:
            if data["started_at"] is None:
                data["started_at"] = now

        if status in {
            ExecutionStatus.SUCCEEDED,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        }:
            data["finished_at"] = now

        if changes:
            changes(data, now)

        return JobExecution.model_validate(data)

    def update(
        self,
        snapshot,
        *,
        status=None,
        changes=None,
    ):

        execution = self.build_update(
            snapshot,
            status=status,
            changes=changes,
        )

        return self.repository.update_execution(
            execution,
            expected_etag=snapshot.etag,
        )

    def prepare(self, snapshot):

        return self.update(
            snapshot,
            status=ExecutionStatus.PREPARING,
        )

    def run_execution(self, snapshot):

        def enrich(data, now):
            data["input"]["checksum"] = CHECKSUM

            data["runtime"]["container_id"] = (
                "test-container-" + str(uuid4())
            )

        return self.update(
            snapshot,
            status=ExecutionStatus.RUNNING,
            changes=enrich,
        )

    def persist(self, snapshot):

        def enrich(data, now):
            data["summary"] = make_summary()

        return self.update(
            snapshot,
            status=ExecutionStatus.PERSISTING,
            changes=enrich,
        )

    def succeed(self, snapshot):

        def enrich(data, now):

            execution_id = data["execution_id"]

            prefix = (
                f"processed/{execution_id}/"
            )

            data["outputs"] = {
                "accepted": make_output_file(
                    prefix + "accepted.ndjson"
                ),
                "rejected": make_output_file(
                    prefix + "rejected.ndjson"
                ),
                "summary": make_output_file(
                    prefix + "summary.json",
                    "application/json",
                ),
            }

            data["log_file"] = make_output_file(
                self.repository.prefix
                + str(execution_id)
                + "/execution.log",
                "text/plain",
            )

        return self.update(
            snapshot,
            status=ExecutionStatus.SUCCEEDED,
            changes=enrich,
        )

    def create_running(self):

        queued = self.create_queued()

        preparing = self.prepare(queued)

        return self.run_execution(preparing)

    def create_successful(self):

        running = self.create_running()

        persisting = self.persist(running)

        return self.succeed(persisting)

    def request_cancellation(self, snapshot):

        def enrich(data, now):
            data["cancel_requested"] = True

        return self.update(
            snapshot,
            changes=enrich,
        )

    def fail(self, snapshot):

        def enrich(data, now):

            data["failure"] = {
                "stage": snapshot.execution.status,
                "code": "TEST_EXECUTION_FAILURE",
                "message": "Synthetic test failure.",
                "exit_code": None,
                "occurred_at": now,
            }

        return self.update(
            snapshot,
            status=ExecutionStatus.FAILED,
            changes=enrich,
        )

    # ========================================================
    # Creation and retrieval
    # ========================================================

    def test_create_and_retrieve_execution(self):

        created = self.create_queued()

        retrieved = (
            self.repository.get_execution_snapshot(
                created.execution.execution_id
            )
        )

        self.assertEqual(
            retrieved.execution,
            created.execution,
        )

        self.assertEqual(
            retrieved.etag,
            created.etag,
        )

        self.assertTrue(created.etag)

    def test_duplicate_creation_rejected(self):

        created = self.create_queued()

        with self.assertRaises(
            ExecutionConflictError
        ):
            self.repository.create_execution(
                created.execution
            )

    def test_nonqueued_creation_rejected(self):

        data = make_execution(
            ExecutionStatus.RUNNING
        )

        execution = JobExecution.model_validate(data)

        with self.assertRaises(
            ExecutionStateError
        ):
            self.repository.create_execution(
                execution
            )

    def test_missing_execution(self):

        with self.assertRaises(
            ExecutionNotFoundError
        ):
            self.repository.get_execution(
                uuid4()
            )

    def test_uuid_string_retrieval(self):

        created = self.create_queued()

        retrieved = self.repository.get_execution(
            str(created.execution.execution_id)
        )

        self.assertEqual(
            retrieved,
            created.execution,
        )

    # ========================================================
    # Conditional S3 writes
    # ========================================================

    def test_etag_changes_after_update(self):

        queued = self.create_queued()

        preparing = self.prepare(queued)

        self.assertNotEqual(
            queued.etag,
            preparing.etag,
        )

    def test_stale_repository_update_rejected(self):

        queued = self.create_queued()

        preparing = self.prepare(queued)

        stale_update = self.build_update(
            queued,
            status=ExecutionStatus.PREPARING,
        )

        with self.assertRaises(
            ExecutionConflictError
        ):
            self.repository.update_execution(
                stale_update,
                expected_etag=queued.etag,
            )

        retrieved = (
            self.repository.get_execution_snapshot(
                queued.execution.execution_id
            )
        )

        self.assertEqual(
            retrieved,
            preparing,
        )

    def test_s3_rejects_stale_etag_directly(self):

        from botocore.exceptions import ClientError

        queued = self.create_queued()

        preparing = self.prepare(queued)

        key = self.repository._metadata_key(
            queued.execution.execution_id
        )

        with self.assertRaises(ClientError) as ctx:

            self.s3.update_json(
                key,
                queued.execution.model_dump(
                    mode="json"
                ),
                expected_etag=queued.etag,
            )

        error = ctx.exception.response

        self.assertIn(
            error["ResponseMetadata"]["HTTPStatusCode"],
            {409, 412},
        )

        retrieved = (
            self.repository.get_execution_snapshot(
                queued.execution.execution_id
            )
        )

        self.assertEqual(
            retrieved,
            preparing,
        )

    # ========================================================
    # Lifecycle
    # ========================================================

    def test_complete_successful_lifecycle(self):

        queued = self.create_queued()

        preparing = self.prepare(queued)

        running = self.run_execution(preparing)

        persisting = self.persist(running)

        successful = self.succeed(persisting)

        self.assertEqual(
            successful.execution.status,
            ExecutionStatus.SUCCEEDED,
        )

        self.assertEqual(
            successful.execution.summary.input_count,
            10,
        )

        self.assertEqual(
            successful.execution.summary.accepted_count,
            6,
        )

        self.assertEqual(
            successful.execution.summary.rejected_count,
            4,
        )

        self.assertIsNotNone(
            successful.execution.outputs
        )

        self.assertTrue(
            successful.execution.is_terminal
        )

        restored = self.repository.get_execution(
            successful.execution.execution_id
        )

        self.assertEqual(
            restored,
            successful.execution,
        )

    def test_invalid_forward_transition(self):

        queued = self.create_queued()

        def enrich(data, now):
            data["started_at"] = now
            data["input"]["checksum"] = CHECKSUM

        proposed = self.build_update(
            queued,
            status=ExecutionStatus.RUNNING,
            changes=enrich,
        )

        with self.assertRaises(
            ExecutionStateError
        ):
            self.repository.update_execution(
                proposed,
                expected_etag=queued.etag,
            )

    def test_backward_transition_rejected(self):

        running = self.create_running()

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                running,
                status=ExecutionStatus.PREPARING,
            )

    def test_failure_from_queued(self):

        queued = self.create_queued()

        failed = self.fail(queued)

        self.assertEqual(
            failed.execution.status,
            ExecutionStatus.FAILED,
        )

        self.assertEqual(
            failed.execution.failure.stage,
            ExecutionStatus.QUEUED,
        )

        self.assertIsNone(
            failed.execution.started_at
        )

    def test_failure_from_running(self):

        running = self.create_running()

        failed = self.fail(running)

        self.assertEqual(
            failed.execution.status,
            ExecutionStatus.FAILED,
        )

        self.assertEqual(
            failed.execution.failure.stage,
            ExecutionStatus.RUNNING,
        )

    def test_failure_from_persisting(self):

        running = self.create_running()

        persisting = self.persist(running)

        failed = self.fail(persisting)

        self.assertEqual(
            failed.execution.status,
            ExecutionStatus.FAILED,
        )

        self.assertIsNotNone(
            failed.execution.summary
        )

        self.assertIsNone(
            failed.execution.outputs
        )

    # ========================================================
    # Immutable provenance
    # ========================================================

    def test_execution_name_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["name"] = "Modified execution name"

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_artifact_reference_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["artifact"]["version"] += 1

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_artifact_checksum_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["artifact_checksum"] = "b" * 64

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_source_reference_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["source"]["version"] += 1

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_target_reference_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["target"]["version"] += 1

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_mapping_reference_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["mapping"]["version"] += 1

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_input_identity_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["input"]["key"] = "raw/other.ndjson"

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_runtime_configuration_immutable(self):

        queued = self.create_queued()

        def change(data, now):
            data["runtime"]["docker_cpus"] = 4

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    # ========================================================
    # Write-once metadata
    # ========================================================

    def test_input_checksum_write_once(self):

        running = self.create_running()

        def change(data, now):
            data["input"]["checksum"] = "b" * 64

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                running,
                changes=change,
            )

    def test_container_id_write_once(self):

        running = self.create_running()

        def change(data, now):
            data["runtime"]["container_id"] = (
                "different-container"
            )

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                running,
                changes=change,
            )

    def test_started_at_write_once(self):

        running = self.create_running()

        def change(data, now):
            data["started_at"] = now

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                running,
                changes=change,
            )

    def test_summary_write_once(self):

        running = self.create_running()

        persisting = self.persist(running)

        def change(data, now):
            data["summary"] = {
                "input_count": 10,
                "accepted_count": 8,
                "rejected_count": 2,
            }

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                persisting,
                changes=change,
            )

    def test_checksum_cannot_be_staged_while_queued(self):

        queued = self.create_queued()

        def change(data, now):
            data["input"]["checksum"] = CHECKSUM

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                queued,
                changes=change,
            )

    def test_updated_at_must_advance(self):

        queued = self.create_queued()

        with self.assertRaises(
            ExecutionStateError
        ):
            self.repository.update_execution(
                queued.execution,
                expected_etag=queued.etag,
            )

    # ========================================================
    # Terminal-state protection
    # ========================================================

    def test_successful_execution_immutable(self):

        successful = self.create_successful()

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(successful)

    def test_failed_execution_immutable(self):

        queued = self.create_queued()

        failed = self.fail(queued)

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(failed)

    def test_cancelled_execution_immutable(self):

        queued = self.create_queued()

        requested = self.request_cancellation(
            queued
        )

        cancelled = self.update(
            requested,
            status=ExecutionStatus.CANCELLED,
        )

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(cancelled)

    # ========================================================
    # Cancellation
    # ========================================================

    def test_queued_execution_cancellation(self):

        queued = self.create_queued()

        requested = self.request_cancellation(
            queued
        )

        self.assertTrue(
            requested.execution.cancel_requested
        )

        self.assertEqual(
            requested.execution.status,
            ExecutionStatus.QUEUED,
        )

        cancelled = self.update(
            requested,
            status=ExecutionStatus.CANCELLED,
        )

        self.assertEqual(
            cancelled.execution.status,
            ExecutionStatus.CANCELLED,
        )

    def test_running_execution_cancellation(self):

        running = self.create_running()

        requested = self.request_cancellation(
            running
        )

        cancelled = self.update(
            requested,
            status=ExecutionStatus.CANCELLED,
        )

        self.assertTrue(
            cancelled.execution.is_terminal
        )

        self.assertEqual(
            cancelled.execution.status,
            ExecutionStatus.CANCELLED,
        )

    def test_cancellation_requires_prior_request(self):

        running = self.create_running()

        def change(data, now):
            data["cancel_requested"] = True

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                running,
                status=ExecutionStatus.CANCELLED,
                changes=change,
            )

    def test_cancellation_cannot_be_withdrawn(self):

        running = self.create_running()

        requested = self.request_cancellation(
            running
        )

        def change(data, now):
            data["cancel_requested"] = False

        with self.assertRaises(
            ExecutionStateError
        ):
            self.update(
                requested,
                changes=change,
            )

    def test_cancellation_blocks_forward_progress(self):

        queued = self.create_queued()

        requested = self.request_cancellation(
            queued
        )

        with self.assertRaises(
            ExecutionStateError
        ):
            self.prepare(requested)

    def test_cancellation_can_end_in_failure(self):

        running = self.create_running()

        requested = self.request_cancellation(
            running
        )

        failed = self.fail(requested)

        self.assertEqual(
            failed.execution.status,
            ExecutionStatus.FAILED,
        )

        self.assertTrue(
            failed.execution.cancel_requested
        )

    def test_cancellation_wins_race(self):

        running = self.create_running()

        def enrich(data, now):
            data["summary"] = make_summary()

        pending_persist = self.build_update(
            running,
            status=ExecutionStatus.PERSISTING,
            changes=enrich,
        )

        requested = self.request_cancellation(
            running
        )

        with self.assertRaises(
            ExecutionConflictError
        ):
            self.repository.update_execution(
                pending_persist,
                expected_etag=running.etag,
            )

        restored = (
            self.repository.get_execution_snapshot(
                running.execution.execution_id
            )
        )

        self.assertEqual(
            restored,
            requested,
        )

    def test_persisting_wins_race(self):

        running = self.create_running()

        def change(data, now):
            data["cancel_requested"] = True

        pending_cancel = self.build_update(
            running,
            changes=change,
        )

        persisting = self.persist(running)

        with self.assertRaises(
            ExecutionConflictError
        ):
            self.repository.update_execution(
                pending_cancel,
                expected_etag=running.etag,
            )

        restored = (
            self.repository.get_execution_snapshot(
                running.execution.execution_id
            )
        )

        self.assertEqual(
            restored,
            persisting,
        )

        self.assertFalse(
            restored.execution.is_cancellable
        )

    # ========================================================
    # History and discovery
    # ========================================================

    def test_execution_history_listing(self):

        first = self.create_queued()

        second = self.create_queued()

        executions = (
            self.repository.list_executions()
        )

        ids = [
            execution.execution_id
            for execution in executions
        ]

        self.assertIn(
            first.execution.execution_id,
            ids,
        )

        self.assertIn(
            second.execution.execution_id,
            ids,
        )

        expected = sorted(
            executions,
            key=lambda execution: (
                execution.created_at,
                str(execution.execution_id),
            ),
            reverse=True,
        )

        self.assertEqual(
            executions,
            expected,
        )

    def test_status_filtered_listing(self):

        successful = self.create_successful()

        executions = (
            self.repository.list_executions(
                status=ExecutionStatus.SUCCEEDED
            )
        )

        self.assertTrue(
            all(
                execution.status
                == ExecutionStatus.SUCCEEDED
                for execution in executions
            )
        )

        self.assertIn(
            successful.execution.execution_id,
            [
                execution.execution_id
                for execution in executions
            ],
        )

    def test_active_execution_discovery(self):

        running = self.create_running()

        successful = self.create_successful()

        active = (
            self.repository.list_active_executions()
        )

        ids = [
            execution.execution_id
            for execution in active
        ]

        self.assertIn(
            running.execution.execution_id,
            ids,
        )

        self.assertNotIn(
            successful.execution.execution_id,
            ids,
        )

        self.assertTrue(
            all(
                not execution.is_terminal
                for execution in active
            )
        )

    def test_nonmetadata_objects_ignored(self):

        execution_id = uuid4()

        key = (
            self.repository.prefix
            + str(execution_id)
            + "/execution.log"
        )

        self.s3.write_text(
            key,
            "Synthetic execution log",
        )

        discovered = (
            self.repository._discover_execution_ids()
        )

        self.assertNotIn(
            execution_id,
            discovered,
        )

    # ========================================================
    # Corrupted metadata handling
    # ========================================================

    def test_invalid_metadata_rejected(self):

        # Use a separate sub-prefix so deliberately
        # corrupted objects cannot affect history tests.

        repository = ExecutionRepository(
            s3_service=self.s3
        )

        repository.prefix = (
            self.repository.prefix
            + "_corruption/"
        )

        execution_id = uuid4()

        key = repository._metadata_key(
            execution_id
        )

        self.s3.create_json(
            key,
            {"invalid": "metadata"},
        )

        with self.assertRaises(
            ExecutionStorageError
        ):
            repository.get_execution(
                execution_id
            )

    def test_metadata_identity_mismatch(self):

        repository = ExecutionRepository(
            s3_service=self.s3
        )

        repository.prefix = (
            self.repository.prefix
            + "_corruption/"
        )

        data = make_execution(
            ExecutionStatus.QUEUED
        )

        execution = JobExecution.model_validate(data)

        different_id = uuid4()

        key = repository._metadata_key(
            different_id
        )

        self.s3.create_json(
            key,
            execution.model_dump(mode="json"),
        )

        with self.assertRaises(
            ExecutionStorageError
        ):
            repository.get_execution(
                different_id
            )


# ============================================================
# Test runner
# ============================================================

if __name__ == "__main__":
    unittest.main(verbosity=2)
