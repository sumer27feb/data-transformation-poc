import hashlib
import unittest

from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.models.job_execution import (
    ExecutionStatus,
)

from app.execution.execution_manager import (
    ExecutionManager,
    ExecutionBusyError,
    ExecutionRuntimeBlockedError,
    ExecutionCancellationError,
    ExecutionCancellationSignalError,
)

from app.services.execution_repository import (
    ExecutionNotFoundError,
    ExecutionConflictError,
    ExecutionStorageError,
)
from app.routers.executions import router

from test_orchestrator import make_execution


class TestExecutionAPI(unittest.TestCase):

    def setUp(self):

        self.manager = MagicMock(
            spec=ExecutionManager
        )

        self.app = FastAPI()

        self.app.state.execution_manager = (
            self.manager
        )

        self.app.include_router(router)

        self.client = TestClient(self.app)

        self.addCleanup(self.client.close)

        self.execution = make_execution()

        self.execution_id = (
            self.execution.execution_id
        )

        self.url = (
            f"/api/executions/{self.execution_id}"
        )

        self.payload = {
            "name": "Execution API Test",
            "description": "Mock execution",
            "artifact": {
                "artifact_id": str(
                    self.execution.artifact.artifact_id
                ),
                "version": (
                    self.execution.artifact.version
                ),
            },
            "input_key": self.execution.input.key,
        }

        self.manager.get_execution.return_value = (
            self.execution
        )

        self.manager.submit_execution.return_value = (
            self.execution
        )

        self.manager.list_executions.return_value = [
            self.execution
        ]

    def assert_error(
        self,
        response,
        expected_status,
        expected_code,
    ):

        self.assertEqual(
            response.status_code,
            expected_status,
            response.text,
        )

        self.assertEqual(
            response.json()["detail"]["code"],
            expected_code,
        )

    def make_response_execution(
        self,
        **changes,
    ):

        # Mock response states without modifying
        # production models or their validators.

        return self.execution.model_copy(
            update=changes
        )

    def make_log_file(
        self,
        content,
    ):

        from app.models.job_execution import (
            ExecutionOutputFile,
        )

        data = content.encode("utf-8")

        return ExecutionOutputFile(
            key=(
                "metadata/job_executions/"
                f"{self.execution_id}/execution.log"
            ),
            size_bytes=len(data),
            checksum=hashlib.sha256(data).hexdigest(),
            content_type="text/plain",
        )

    # ========================================================
    # Router registration
    # ========================================================

    def test_all_six_endpoints_registered(self):

        paths = self.app.openapi()["paths"]

        expected = [
            ("/api/executions", "post"),
            ("/api/executions", "get"),
            (
                "/api/executions/{execution_id}",
                "get",
            ),
            (
                "/api/executions/{execution_id}/cancel",
                "post",
            ),
            (
                "/api/executions/{execution_id}/logs",
                "get",
            ),
            (
                "/api/executions/{execution_id}/results",
                "get",
            ),
        ]

        for path, method in expected:

            with self.subTest(
                path=path,
                method=method,
            ):

                self.assertIn(path, paths)

                self.assertIn(
                    method,
                    paths[path],
                )

    # ========================================================
    # Execution submission
    # ========================================================

    def test_submit_execution(self):

        response = self.client.post(
            "/api/executions",
            json=self.payload,
        )

        self.assertEqual(
            response.status_code,
            202,
            response.text,
        )

        self.assertEqual(
            response.json()["execution_id"],
            str(self.execution_id),
        )

        self.assertEqual(
            response.headers["Location"],
            self.url,
        )

        self.manager.submit_execution.assert_called_once()

    def test_submit_cache_control(self):

        response = self.client.post(
            "/api/executions",
            json=self.payload,
        )

        self.assertEqual(
            response.headers["Cache-Control"],
            "no-store",
        )

    def test_submit_passes_background_tasks(self):

        from fastapi import BackgroundTasks

        self.client.post(
            "/api/executions",
            json=self.payload,
        )

        args = (
            self.manager.submit_execution.call_args.args
        )

        self.assertIsInstance(
            args[1],
            BackgroundTasks,
        )

    def test_submit_invalid_artifact_uuid(self):

        payload = {
            **self.payload,
            "artifact": {
                "artifact_id": "invalid-uuid",
                "version": 1,
            },
        }

        response = self.client.post(
            "/api/executions",
            json=payload,
        )

        self.assertEqual(
            response.status_code,
            422,
        )

        self.manager.submit_execution.assert_not_called()

    def test_submit_invalid_artifact_version(self):

        payload = {
            **self.payload,
            "artifact": {
                **self.payload["artifact"],
                "version": 0,
            },
        }

        response = self.client.post(
            "/api/executions",
            json=payload,
        )

        self.assertEqual(
            response.status_code,
            422,
        )

    def test_submit_missing_input_key(self):

        payload = dict(self.payload)

        del payload["input_key"]

        response = self.client.post(
            "/api/executions",
            json=payload,
        )

        self.assertEqual(
            response.status_code,
            422,
        )

    def test_submit_unknown_field(self):

        payload = {
            **self.payload,
            "unexpected": True,
        }

        response = self.client.post(
            "/api/executions",
            json=payload,
        )

        self.assertEqual(
            response.status_code,
            422,
        )

    def test_submit_busy(self):

        self.manager.submit_execution.side_effect = (
            ExecutionBusyError(
                "Execution already active."
            )
        )

        response = self.client.post(
            "/api/executions",
            json=self.payload,
        )

        self.assert_error(
            response,
            409,
            "EXECUTION_BUSY",
        )

    def test_submit_runtime_blocked(self):

        self.manager.submit_execution.side_effect = (
            ExecutionRuntimeBlockedError(
                "Runtime blocked."
            )
        )

        response = self.client.post(
            "/api/executions",
            json=self.payload,
        )

        self.assert_error(
            response,
            503,
            "EXECUTION_RUNTIME_BLOCKED",
        )

    def test_submit_metadata_conflict(self):

        self.manager.submit_execution.side_effect = (
            ExecutionConflictError(
                "Metadata conflict."
            )
        )

        response = self.client.post(
            "/api/executions",
            json=self.payload,
        )

        self.assert_error(
            response,
            409,
            "EXECUTION_METADATA_CONFLICT",
        )

    # ========================================================
    # Execution history
    # ========================================================

    def test_list_executions(self):

        response = self.client.get(
            "/api/executions"
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            len(response.json()),
            1,
        )

        self.manager.list_executions.assert_called_once_with(
            status=None
        )

    def test_list_empty(self):

        self.manager.list_executions.return_value = []

        response = self.client.get(
            "/api/executions"
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.json(),
            [],
        )

    def test_list_status_filter(self):

        for execution_status in ExecutionStatus:

            with self.subTest(
                status=execution_status.value
            ):

                response = self.client.get(
                    "/api/executions",
                    params={
                        "status": execution_status.value
                    },
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                self.manager.list_executions.assert_called_with(
                    status=execution_status
                )

    def test_list_invalid_status(self):

        response = self.client.get(
            "/api/executions",
            params={
                "status": "INVALID"
            },
        )

        self.assertEqual(
            response.status_code,
            422,
        )

        self.manager.list_executions.assert_not_called()

    def test_list_cache_control(self):

        response = self.client.get(
            "/api/executions"
        )

        self.assertEqual(
            response.headers["Cache-Control"],
            "no-store",
        )

    def test_list_storage_unavailable(self):

        self.manager.list_executions.side_effect = (
            ExecutionStorageError(
                "Storage unavailable."
            )
        )

        response = self.client.get(
            "/api/executions"
        )

        self.assert_error(
            response,
            503,
            "EXECUTION_STORAGE_UNAVAILABLE",
        )

    # ========================================================
    # Execution metadata
    # ========================================================

    def test_get_execution(self):

        response = self.client.get(
            self.url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.json()["execution_id"],
            str(self.execution_id),
        )

        self.manager.get_execution.assert_called_once_with(
            self.execution_id
        )

    def test_get_execution_not_found(self):

        self.manager.get_execution.side_effect = (
            ExecutionNotFoundError(
                "Execution not found."
            )
        )

        response = self.client.get(
            f"/api/executions/{uuid4()}"
        )

        self.assert_error(
            response,
            404,
            "EXECUTION_NOT_FOUND",
        )

    def test_get_execution_invalid_uuid(self):

        response = self.client.get(
            "/api/executions/invalid"
        )

        self.assertEqual(
            response.status_code,
            422,
        )

        self.manager.get_execution.assert_not_called()

    def test_get_execution_cache_control(self):

        response = self.client.get(
            self.url
        )

        self.assertEqual(
            response.headers["Cache-Control"],
            "no-store",
        )

    def test_get_execution_internal_error(self):

        self.manager.get_execution.side_effect = (
            RuntimeError(
                "Internal sensitive error details."
            )
        )

        response = self.client.get(
            self.url
        )

        self.assert_error(
            response,
            500,
            "INTERNAL_EXECUTION_ERROR",
        )

        self.assertNotIn(
            "Internal sensitive error details.",
            response.text,
        )

    # ========================================================
    # Cancellation
    # ========================================================

    def test_cancel_execution_accepted(self):

        execution = self.make_response_execution(
            status=ExecutionStatus.QUEUED,
            cancel_requested=True,
        )

        self.manager.cancel_execution.return_value = (
            execution
        )

        response = self.client.post(
            f"{self.url}/cancel"
        )

        self.assertEqual(
            response.status_code,
            202,
        )

        self.assertTrue(
            response.json()["cancel_requested"]
        )

        self.manager.cancel_execution.assert_called_once_with(
            self.execution_id
        )

    def test_cancel_running_execution(self):

        execution = self.make_response_execution(
            status=ExecutionStatus.RUNNING,
            cancel_requested=True,
            started_at=self.execution.created_at,
            input=self.execution.input.model_copy(
                update={
                    "checksum": "b" * 64,
                }
            ),
            runtime=self.execution.runtime.model_copy(
                update={
                    "container_id": "c" * 64,
                }
            ),
        )

        self.manager.cancel_execution.return_value = (
            execution
        )

        response = self.client.post(
            f"{self.url}/cancel"
        )

        self.assertEqual(
            response.status_code,
            202,
        )

        self.assertEqual(
            response.json()["status"],
            "RUNNING",
        )

    def test_cancel_already_cancelled(self):

        execution = self.make_response_execution(
            status=ExecutionStatus.CANCELLED,
            cancel_requested=True,
            finished_at=self.execution.updated_at,
        )

        self.manager.cancel_execution.return_value = (
            execution
        )

        response = self.client.post(
            f"{self.url}/cancel"
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.json()["status"],
            "CANCELLED",
        )

    def test_cancel_not_allowed(self):

        self.manager.cancel_execution.side_effect = (
            ExecutionCancellationError(
                "Cancellation not allowed."
            )
        )

        response = self.client.post(
            f"{self.url}/cancel"
        )

        self.assert_error(
            response,
            409,
            "CANCELLATION_NOT_ALLOWED",
        )

    def test_cancel_signal_failed(self):

        self.manager.cancel_execution.side_effect = (
            ExecutionCancellationSignalError(
                "Cancellation signal failed."
            )
        )

        response = self.client.post(
            f"{self.url}/cancel"
        )

        self.assert_error(
            response,
            503,
            "CANCELLATION_SIGNAL_FAILED",
        )

    def test_cancel_not_found(self):

        self.manager.cancel_execution.side_effect = (
            ExecutionNotFoundError(
                "Execution not found."
            )
        )

        response = self.client.post(
            f"{self.url}/cancel"
        )

        self.assert_error(
            response,
            404,
            "EXECUTION_NOT_FOUND",
        )

    def test_cancel_invalid_uuid(self):

        response = self.client.post(
            "/api/executions/invalid/cancel"
        )

        self.assertEqual(
            response.status_code,
            422,
        )

        self.manager.cancel_execution.assert_not_called()

    # ========================================================
    # Persisted execution logs
    # ========================================================

    @patch("app.routers.executions.S3Service")
    def test_get_valid_log(self, mock_s3):

        content = "Spark execution completed.\n"

        log_file = self.make_log_file(
            content
        )

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                log_file=log_file,
            )
        )

        mock_s3.return_value.read_text.return_value = (
            content
        )

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )

        self.assertEqual(
            response.text,
            content,
        )

        self.assertIn(
            "text/plain",
            response.headers["Content-Type"],
        )

        mock_s3.return_value.read_text.assert_called_once_with(
            log_file.key
        )

    @patch("app.routers.executions.S3Service")
    def test_get_log_active_execution(
        self,
        mock_s3,
    ):

        for execution_status in [
            ExecutionStatus.QUEUED,
            ExecutionStatus.PREPARING,
            ExecutionStatus.RUNNING,
            ExecutionStatus.PERSISTING,
        ]:

            with self.subTest(
                status=execution_status
            ):

                self.manager.get_execution.return_value = (
                    self.make_response_execution(
                        status=execution_status
                    )
                )

                response = self.client.get(
                    f"{self.url}/logs"
                )

                self.assert_error(
                    response,
                    409,
                    "EXECUTION_LOG_NOT_READY",
                )

        mock_s3.assert_not_called()

    @patch("app.routers.executions.S3Service")
    def test_get_missing_log(self, mock_s3):

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.FAILED,
                log_file=None,
            )
        )

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assert_error(
            response,
            404,
            "EXECUTION_LOG_NOT_FOUND",
        )

        mock_s3.assert_not_called()

    @patch("app.routers.executions.S3Service")
    def test_log_size_mismatch(self, mock_s3):

        log_file = self.make_log_file(
            "Original log."
        )

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                log_file=log_file,
            )
        )

        mock_s3.return_value.read_text.return_value = (
            "Truncated"
        )

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assert_error(
            response,
            500,
            "EXECUTION_LOG_INTEGRITY_FAILED",
        )

    @patch("app.routers.executions.S3Service")
    def test_log_checksum_mismatch(
        self,
        mock_s3,
    ):

        log_file = self.make_log_file(
            "ABC"
        )

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                log_file=log_file,
            )
        )

        # Same size, different checksum.

        mock_s3.return_value.read_text.return_value = (
            "XYZ"
        )

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assert_error(
            response,
            500,
            "EXECUTION_LOG_INTEGRITY_FAILED",
        )

    @patch("app.routers.executions.S3Service")
    def test_failed_and_cancelled_logs(
        self,
        mock_s3,
    ):

        content = "Execution terminated.\n"

        log_file = self.make_log_file(
            content
        )

        mock_s3.return_value.read_text.return_value = (
            content
        )

        for execution_status in [
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        ]:

            with self.subTest(
                status=execution_status
            ):

                self.manager.get_execution.return_value = (
                    self.make_response_execution(
                        status=execution_status,
                        log_file=log_file,
                    )
                )

                response = self.client.get(
                    f"{self.url}/logs"
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                self.assertEqual(
                    response.text,
                    content,
                )

    @patch("app.routers.executions.S3Service")
    def test_log_unicode_integrity(
        self,
        mock_s3,
    ):

        content = "Processing patient José.\n"

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                log_file=self.make_log_file(
                    content
                ),
            )
        )

        mock_s3.return_value.read_text.return_value = (
            content
        )

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.text,
            content,
        )

    @patch("app.routers.executions.S3Service")
    def test_empty_log(self, mock_s3):

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                log_file=self.make_log_file(""),
            )
        )

        mock_s3.return_value.read_text.return_value = ""

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.text,
            "",
        )

    def test_log_execution_not_found(self):

        self.manager.get_execution.side_effect = (
            ExecutionNotFoundError(
                "Execution not found."
            )
        )

        response = self.client.get(
            f"{self.url}/logs"
        )

        self.assert_error(
            response,
            404,
            "EXECUTION_NOT_FOUND",
        )

    # ========================================================
    # Committed execution results
    # ========================================================

    def test_get_successful_results(self):

        from app.models.job_execution import (
            ExecutionSummary,
            ExecutionOutputs,
            ExecutionOutputFile,
        )

        summary = ExecutionSummary(
            input_count=10,
            accepted_count=6,
            rejected_count=4,
        )

        def output_file(name, content_type):

            return ExecutionOutputFile(
                key=(
                    f"processed/{self.execution_id}/"
                    f"{name}"
                ),
                size_bytes=100,
                checksum="a" * 64,
                content_type=content_type,
            )

        outputs = ExecutionOutputs(
            accepted=output_file(
                "accepted.ndjson",
                "application/x-ndjson",
            ),
            rejected=output_file(
                "rejected.ndjson",
                "application/x-ndjson",
            ),
            summary=output_file(
                "summary.json",
                "application/json",
            ),
        )

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                summary=summary,
                outputs=outputs,
            )
        )

        response = self.client.get(
            f"{self.url}/results"
        )

        self.assertEqual(
            response.status_code,
            200,
            response.text,
        )

        result = response.json()

        self.assertEqual(
            result["execution_id"],
            str(self.execution_id),
        )

        self.assertEqual(
            result["status"],
            "SUCCEEDED",
        )

        self.assertEqual(
            result["summary"],
            {
                "input_count": 10,
                "accepted_count": 6,
                "rejected_count": 4,
            },
        )

        self.assertEqual(
            result["outputs"],
            outputs.model_dump(mode="json"),
        )

        self.assertEqual(
            response.headers["Cache-Control"],
            "no-store",
        )

    def test_results_unavailable(self):

        for execution_status in ExecutionStatus:

            if execution_status == ExecutionStatus.SUCCEEDED:

                continue

            with self.subTest(
                status=execution_status
            ):

                self.manager.get_execution.return_value = (
                    self.make_response_execution(
                        status=execution_status
                    )
                )

                response = self.client.get(
                    f"{self.url}/results"
                )

                self.assert_error(
                    response,
                    409,
                    "EXECUTION_RESULTS_UNAVAILABLE",
                )

    def test_results_missing_committed_metadata(self):

        self.manager.get_execution.return_value = (
            self.make_response_execution(
                status=ExecutionStatus.SUCCEEDED,
                summary=None,
                outputs=None,
            )
        )

        response = self.client.get(
            f"{self.url}/results"
        )

        self.assert_error(
            response,
            500,
            "EXECUTION_RESULTS_INTEGRITY_FAILED",
        )

    def test_results_execution_not_found(self):

        self.manager.get_execution.side_effect = (
            ExecutionNotFoundError(
                "Execution not found."
            )
        )

        response = self.client.get(
            f"{self.url}/results"
        )

        self.assert_error(
            response,
            404,
            "EXECUTION_NOT_FOUND",
        )

    def test_results_invalid_uuid(self):

        response = self.client.get(
            "/api/executions/invalid/results"
        )

        self.assertEqual(
            response.status_code,
            422,
        )

    # ========================================================
    # Execution manager dependency
    # ========================================================

    def test_execution_manager_unavailable(self):

        app = FastAPI()

        app.include_router(router)

        with TestClient(app) as client:

            response = client.get(
                "/api/executions"
            )

        self.assert_error(
            response,
            503,
            "EXECUTION_MANAGER_UNAVAILABLE",
        )


if __name__ == "__main__":

    unittest.main(verbosity=2)