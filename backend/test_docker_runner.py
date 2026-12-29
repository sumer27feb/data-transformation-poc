
import hashlib
import json
import subprocess
import threading
import time
import unittest

from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.core.config import (
    EXECUTION_WORKSPACE_DIR,
    SPARK_CONTAINER_NAME,
    SPARK_CONTAINER_WORKSPACE_DIR,
    SPARK_DOCKER_IMAGE,
    SPARK_DOCKER_CPUS,
    SPARK_DOCKER_MEMORY,
    SPARK_MASTER,
    SPARK_DRIVER_MEMORY,
    SPARK_EXECUTION_TIMEOUT_SECONDS,
)

from app.models.job_execution import (
    JobExecution,
    ExecutionStatus,
)

from app.execution.workspace_manager import (
    WorkspaceManager,
)

from app.execution.docker_runner import (
    DockerRunner,
    DockerRuntimeMismatchError,
    DockerWorkspaceError,
    DockerExecutionConflictError,
    DockerExecutionStateError,
    DockerContainerUnavailableError,
    DockerCommunicationError,
    SUPERVISOR_CODE,
    CONTAINER_PYTHON,
)

from test_job_execution import make_execution


# ============================================================
# Test configuration
# ============================================================

PROCESS_WAIT_TIMEOUT = 30


# ============================================================
# Test helpers
# ============================================================

def checksum(path: Path) -> str:

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


# ============================================================
# Docker runner integration tests
# ============================================================

class DockerRunnerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        cls.runner = DockerRunner()

        # Workspace operations are local only.
        # No S3 methods will be invoked.

        cls.manager = WorkspaceManager(
            s3_service=object(),
            workspace_root=EXECUTION_WORKSPACE_DIR,
        )

        cls.runtime = (
            cls.runner.inspect_runtime()
        )

        print("\nDocker integration test configuration")

        print(
            f"Container: "
            f"{cls.runtime.container_name}"
        )

        print(
            f"Container ID: "
            f"{cls.runtime.container_id}"
        )

        print(
            f"Image: "
            f"{cls.runtime.docker_image}"
        )

        print(
            f"Host workspace: "
            f"{EXECUTION_WORKSPACE_DIR}"
        )

        print(
            f"Container workspace: "
            f"{SPARK_CONTAINER_WORKSPACE_DIR}"
        )

        print()

    # --------------------------------------------------------
    # Create isolated test workspace
    # --------------------------------------------------------

    def create_workspace(self):

        execution_id = uuid4()

        workspace = (
            self.manager.create_workspace(
                execution_id
            )
        )

        self.addCleanup(
            self.manager.cleanup_workspace,
            execution_id,
        )

        return workspace

    # --------------------------------------------------------
    # Construct execution fixture
    # --------------------------------------------------------

    def make_job(
        self,
        workspace,
        changes=None,
    ):

        workspace.artifact_path.write_text(
            "print('Test artifact')\n",
            encoding="utf-8",
        )

        workspace.input_path.write_text(
            '{"id":1}\n',
            encoding="utf-8",
        )

        data = make_execution(
            ExecutionStatus.RUNNING
        )

        data["execution_id"] = (
            workspace.execution_id
        )

        data["artifact_checksum"] = (
            checksum(workspace.artifact_path)
        )

        data["input"]["checksum"] = (
            checksum(workspace.input_path)
        )

        data["input"]["size_bytes"] = (
            workspace.input_path.stat().st_size
        )

        data["runtime"].update(
            {
                "docker_image": SPARK_DOCKER_IMAGE,

                "spark_version": "3.5.0",

                "spark_master": SPARK_MASTER,

                "docker_cpus": SPARK_DOCKER_CPUS,

                "docker_memory": SPARK_DOCKER_MEMORY,

                "driver_memory": SPARK_DRIVER_MEMORY,

                "timeout_seconds": (
                    SPARK_EXECUTION_TIMEOUT_SECONDS
                ),

                "container_name": (
                    self.runtime.container_name
                ),

                "container_id": (
                    self.runtime.container_id
                ),
            }
        )

        if changes is not None:

            changes(data)

        return JobExecution.model_validate(
            data
        )

    # --------------------------------------------------------
    # Build lightweight supervised command
    # --------------------------------------------------------

    def build_test_command(
        self,
        workspace,
        python_code,
        timeout_seconds=10,
    ):

        container_workspace = (
            self.runner.get_container_workspace(
                workspace
            )
        )

        return [
            "docker",

            "exec",

            self.runtime.container_id,

            CONTAINER_PYTHON,

            "-u",

            "-c",

            SUPERVISOR_CODE,

            str(workspace.execution_id),

            str(timeout_seconds),

            "2",

            str(
                container_workspace.process_path
            ),

            str(
                container_workspace.cancellation_path
            ),

            str(
                container_workspace.outcome_path
            ),

            CONTAINER_PYTHON,

            "-u",

            "-c",

            python_code,
        ]

    # --------------------------------------------------------
    # Run supervised test process
    # --------------------------------------------------------

    def run_test_process(
        self,
        workspace,
        python_code,
        timeout_seconds=10,
    ):

        command = self.build_test_command(
            workspace,
            python_code,
            timeout_seconds,
        )

        with workspace.log_path.open(
            "wb"
        ) as log_file:

            process = subprocess.Popen(
                command,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                shell=False,
            )

            try:

                return process.wait(
                    timeout=PROCESS_WAIT_TIMEOUT
                )

            finally:

                if process.poll() is None:

                    self.runner.cancel(
                        workspace.execution_id
                    )

                    try:

                        process.wait(timeout=20)

                    except subprocess.TimeoutExpired:

                        process.kill()

                        process.wait()

                        self.fail(
                            "Test process termination "
                            "could not be confirmed."
                        )

    # ========================================================
    # Docker communication tests
    # ========================================================

    def test_docker_daemon_available(self):

        self.runner.check_docker_available()

    def test_inspect_runtime(self):

        runtime = (
            self.runner.inspect_runtime()
        )

        self.assertTrue(runtime.running)

        self.assertEqual(
            runtime.container_name,
            SPARK_CONTAINER_NAME,
        )

        self.assertEqual(
            runtime.docker_image,
            SPARK_DOCKER_IMAGE,
        )

        self.assertEqual(
            runtime.container_id,
            self.runtime.container_id,
        )

        self.assertTrue(runtime.image_id)

        self.assertTrue(
            runtime.workspace_writable
        )

    def test_runtime_resource_limits(self):

        runtime = (
            self.runner.inspect_runtime()
        )

        self.assertEqual(
            runtime.memory_bytes,
            self.runner._memory_to_bytes(
                SPARK_DOCKER_MEMORY
            ),
        )

        self.assertEqual(
            runtime.nano_cpus,
            SPARK_DOCKER_CPUS
            * 1_000_000_000,
        )

    def test_missing_container(self):

        runner = DockerRunner()

        runner.container_name = (
            f"missing-container-{uuid4().hex}"
        )

        with self.assertRaises(
            DockerContainerUnavailableError
        ):

            runner.inspect_runtime()

    def test_wrong_image(self):

        runner = DockerRunner()

        runner.expected_image = (
            "invalid-spark-image:test"
        )

        with self.assertRaises(
            DockerRuntimeMismatchError
        ):

            runner.inspect_runtime()

    # ========================================================
    # Shared filesystem tests
    # ========================================================

    def test_workspace_mount_verification(self):

        self.runner.verify_workspace_mount(
            self.runtime
        )

    def test_workspace_probe_cleanup(self):

        before = set(
            EXECUTION_WORKSPACE_DIR.glob(
                ".docker_probe_*"
            )
        )

        self.runner.verify_workspace_mount(
            self.runtime
        )

        after = set(
            EXECUTION_WORKSPACE_DIR.glob(
                ".docker_probe_*"
            )
        )

        self.assertEqual(before, after)

    def test_incorrect_workspace_mount(self):

        runner = DockerRunner()

        runner.container_workspace_root = (
            SPARK_CONTAINER_WORKSPACE_DIR
            / "incorrect_mount"
        )

        with self.assertRaises(
            DockerWorkspaceError
        ):

            runner.inspect_runtime()

    def test_container_can_read_staged_file(self):

        workspace = self.create_workspace()

        workspace.input_path.write_text(
            '{"id":123}\n',
            encoding="utf-8",
        )

        container_workspace = (
            self.runner.get_container_workspace(
                workspace
            )
        )

        result = self.runner._run_command(
            [
                "exec",

                self.runtime.container_id,

                "cat",

                str(
                    container_workspace.input_path
                ),
            ]
        )

        self.assertEqual(
            result.returncode,
            0,
        )

        self.assertEqual(
            result.stdout.strip(),
            '{"id":123}',
        )

    def test_container_can_write_result(self):

        workspace = self.create_workspace()

        container_workspace = (
            self.runner.get_container_workspace(
                workspace
            )
        )

        result_path = (
            container_workspace.results_dir
            / "test_result.json"
        )

        result = self.runner._run_command(
            [
                "exec",

                self.runtime.container_id,

                CONTAINER_PYTHON,

                "-c",

                (
                    "from pathlib import Path; "
                    "import sys; "
                    "Path(sys.argv[1]).write_text("
                    "'{\"success\":true}')"
                ),

                str(result_path),
            ]
        )

        self.assertEqual(
            result.returncode,
            0,
        )

        host_result = (
            workspace.results_dir
            / "test_result.json"
        )

        self.assertEqual(
            json.loads(
                host_result.read_text(
                    encoding="utf-8"
                )
            ),
            {"success": True},
        )

    # ========================================================
    # Path translation and command construction
    # ========================================================

    def test_container_workspace_paths(self):

        workspace = self.create_workspace()

        paths = (
            self.runner.get_container_workspace(
                workspace
            )
        )

        expected_root = (
            SPARK_CONTAINER_WORKSPACE_DIR
            / str(workspace.execution_id)
        )

        self.assertEqual(
            paths.root,
            expected_root,
        )

        self.assertEqual(
            paths.artifact_path,
            expected_root
            / "artifact"
            / "transformation.py",
        )

        self.assertEqual(
            paths.input_path,
            expected_root
            / "input"
            / "source.ndjson",
        )

        self.assertEqual(
            paths.output_root,
            expected_root
            / "results"
            / "output",
        )

        self.assertNotIn(
            "\\",
            str(paths.artifact_path),
        )

    def test_build_spark_command(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = (
            self.runner.build_spark_command(
                execution,
                workspace,
            )
        )

        paths = (
            self.runner.get_container_workspace(
                workspace
            )
        )

        self.assertEqual(
            command,
            [
                "/opt/spark/bin/spark-submit",

                "--master",
                SPARK_MASTER,

                "--driver-memory",
                SPARK_DRIVER_MEMORY,

                str(paths.artifact_path),

                "--input",
                str(paths.input_path),

                "--output",
                str(paths.output_root),
            ],
        )

    def test_build_execution_command(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = (
            self.runner.build_execution_command(
                execution,
                workspace,
                self.runtime,
            )
        )

        self.assertEqual(
            command[:6],
            [
                "docker",

                "exec",

                self.runtime.container_id,

                CONTAINER_PYTHON,

                "-u",

                "-c",
            ],
        )

        self.assertEqual(
            command[6],
            SUPERVISOR_CODE,
        )

        self.assertIn(
            str(workspace.execution_id),
            command,
        )

        self.assertIn(
            "/opt/spark/bin/spark-submit",
            command,
        )

    # ========================================================
    # Execution validation tests
    # ========================================================

    def test_valid_execution(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        self.runner._validate_execution(
            execution,
            workspace,
            self.runtime,
        )

    def test_wrong_execution_state(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace,
            changes=lambda data: data.update(
                status=ExecutionStatus.PREPARING
            ),
        )

        with self.assertRaises(
            DockerExecutionStateError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_cancelled_request_rejected(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace,
            changes=lambda data: data.update(
                cancel_requested=True
            ),
        )

        with self.assertRaises(
            DockerExecutionConflictError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_runtime_identity_mismatch(self):

        workspace = self.create_workspace()

        def changes(data):

            data["runtime"]["container_id"] = (
                "incorrect-container-id"
            )

        execution = self.make_job(
            workspace,
            changes=changes,
        )

        with self.assertRaises(
            DockerRuntimeMismatchError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_workspace_identity_mismatch(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace,
            changes=lambda data: data.update(
                execution_id=uuid4()
            ),
        )

        with self.assertRaises(
            DockerWorkspaceError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_missing_staged_artifact(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        workspace.artifact_path.unlink()

        with self.assertRaises(
            DockerWorkspaceError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_artifact_checksum_mismatch(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        workspace.artifact_path.write_text(
            "Modified artifact",
            encoding="utf-8",
        )

        with self.assertRaises(
            DockerWorkspaceError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_input_size_mismatch(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        workspace.input_path.write_text(
            '{"id":123456789}\n',
            encoding="utf-8",
        )

        with self.assertRaises(
            DockerWorkspaceError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_input_checksum_mismatch(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        workspace.input_path.write_bytes(
            workspace.input_path.read_bytes()
            .replace(b"1", b"2")
        )

        with self.assertRaises(
            DockerWorkspaceError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    def test_existing_output_rejected(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        workspace.output_root.mkdir()

        with self.assertRaises(
            DockerExecutionConflictError
        ):

            self.runner._validate_execution(
                execution,
                workspace,
                self.runtime,
            )

    # ========================================================
    # Actual container-side process execution
    # ========================================================

    def test_successful_process_execution(self):

        workspace = self.create_workspace()

        exit_code = self.run_test_process(
            workspace,
            "print('DOCKER_EXEC_SUCCESS')",
        )

        outcome = self.runner._read_outcome(
            workspace
        )

        self.assertEqual(exit_code, 0)

        self.assertEqual(
            outcome["outcome"],
            "COMPLETED",
        )

        self.assertEqual(
            outcome["exit_code"],
            0,
        )

        self.assertTrue(
            outcome["termination_confirmed"]
        )

        self.assertIn(
            "DOCKER_EXEC_SUCCESS",
            workspace.log_path.read_text(
                encoding="utf-8"
            ),
        )

    def test_nonzero_exit_code(self):

        workspace = self.create_workspace()

        exit_code = self.run_test_process(
            workspace,
            (
                "import sys; "
                "print('EXPECTED_FAILURE'); "
                "sys.exit(7)"
            ),
        )

        outcome = self.runner._read_outcome(
            workspace
        )

        self.assertEqual(exit_code, 7)

        self.assertEqual(
            outcome["outcome"],
            "FAILED",
        )

        self.assertEqual(
            outcome["exit_code"],
            7,
        )

        self.assertTrue(
            outcome["termination_confirmed"]
        )

    def test_stdout_and_stderr_capture(self):

        workspace = self.create_workspace()

        self.run_test_process(
            workspace,
            (
                "import sys; "
                "print('STDOUT_TEST'); "
                "print('STDERR_TEST', "
                "file=sys.stderr)"
            ),
        )

        logs = workspace.log_path.read_text(
            encoding="utf-8"
        )

        self.assertIn("STDOUT_TEST", logs)

        self.assertIn("STDERR_TEST", logs)

    def test_process_identity_recorded(self):

        workspace = self.create_workspace()

        self.run_test_process(
            workspace,
            "print('PROCESS_IDENTITY_TEST')",
        )

        process_data = json.loads(
            (
                workspace.logs_dir
                / "process.json"
            ).read_text(
                encoding="utf-8"
            )
        )

        self.assertEqual(
            process_data["execution_id"],
            str(workspace.execution_id),
        )

        self.assertGreater(
            process_data["supervisor_pid"],
            0,
        )

        self.assertGreater(
            process_data["spark_pid"],
            0,
        )

        self.assertEqual(
            process_data["spark_pid"],
            process_data["process_group_id"],
        )

    # ========================================================
    # Timeout and cancellation tests
    # ========================================================

    def test_execution_timeout(self):

        workspace = self.create_workspace()

        exit_code = self.run_test_process(
            workspace,
            (
                "import time; "
                "time.sleep(30)"
            ),
            timeout_seconds=2,
        )

        outcome = self.runner._read_outcome(
            workspace
        )

        self.assertEqual(exit_code, 124)

        self.assertEqual(
            outcome["outcome"],
            "TIMED_OUT",
        )

        self.assertTrue(
            outcome["termination_confirmed"]
        )

    def test_pre_execution_cancellation(self):

        workspace = self.create_workspace()

        self.assertTrue(
            self.runner.cancel(
                workspace.execution_id
            )
        )

        exit_code = self.run_test_process(
            workspace,
            "print('MUST_NOT_EXECUTE')",
        )

        outcome = self.runner._read_outcome(
            workspace
        )

        self.assertEqual(exit_code, 130)

        self.assertEqual(
            outcome["outcome"],
            "CANCELLED",
        )

        self.assertNotIn(
            "MUST_NOT_EXECUTE",
            workspace.log_path.read_text(
                encoding="utf-8"
            ),
        )

    def test_running_process_cancellation(self):

        workspace = self.create_workspace()

        command = self.build_test_command(
            workspace,
            (
                "import time; "
                "print('PROCESS_RUNNING'); "
                "time.sleep(30)"
            ),
            timeout_seconds=20,
        )

        with workspace.log_path.open(
            "wb"
        ) as log_file:

            process = subprocess.Popen(
                command,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                shell=False,
            )

            try:

                deadline = (
                    time.monotonic() + 10
                )

                process_path = (
                    workspace.logs_dir
                    / "process.json"
                )

                while not process_path.exists():

                    if (
                        time.monotonic()
                        >= deadline
                    ):

                        self.fail(
                            "Process identity was "
                            "not published."
                        )

                    time.sleep(0.1)

                self.assertTrue(
                    self.runner.cancel(
                        workspace.execution_id
                    )
                )

                exit_code = process.wait(
                    timeout=20
                )

                self.assertEqual(
                    exit_code,
                    130,
                )

            finally:

                if process.poll() is None:

                    self.runner.cancel(
                        workspace.execution_id
                    )

                    try:

                        process.wait(timeout=25)

                    except subprocess.TimeoutExpired:

                        process.kill()

                        process.wait()

                        self.fail(
                            "Cancellation termination "
                            "could not be confirmed."
                        )

        outcome = self.runner._read_outcome(
            workspace
        )

        self.assertEqual(
            outcome["outcome"],
            "CANCELLED",
        )

        self.assertTrue(
            outcome["termination_confirmed"]
        )

    def test_duplicate_cancellation_request(self):

        workspace = self.create_workspace()

        self.assertTrue(
            self.runner.cancel(
                workspace.execution_id
            )
        )

        self.assertFalse(
            self.runner.cancel(
                workspace.execution_id
            )
        )

    def test_cancel_after_completion(self):

        workspace = self.create_workspace()

        self.run_test_process(
            workspace,
            "print('COMPLETED')",
        )

        self.assertFalse(
            self.runner.cancel(
                workspace.execution_id
            )
        )

    def test_container_survives_cancellation(self):

        workspace = self.create_workspace()

        self.run_test_process(
            workspace,
            "import time; time.sleep(30)",
            timeout_seconds=1,
        )

        runtime = (
            self.runner.inspect_runtime()
        )

        self.assertTrue(runtime.running)

        self.assertEqual(
            runtime.container_id,
            self.runtime.container_id,
        )

    # ========================================================
    # Public execute() integration tests
    # ========================================================

    def test_execute_success(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = self.build_test_command(
            workspace,
            "print('PUBLIC_EXECUTE_SUCCESS')",
        )

        # Replace only the generated Spark command.
        # Actual Docker communication remains real.

        with patch.object(
            self.runner,
            "build_execution_command",
            return_value=command,
        ):

            result = self.runner.execute(
                execution,
                workspace,
            )

        self.assertTrue(result.succeeded)

        self.assertEqual(
            result.exit_code,
            0,
        )

        self.assertEqual(
            result.docker_exit_code,
            0,
        )

        self.assertEqual(
            result.execution_id,
            workspace.execution_id,
        )

        self.assertFalse(result.cancelled)

        self.assertFalse(result.timed_out)

        self.assertGreaterEqual(
            result.duration_seconds,
            0,
        )

        self.assertIn(
            "PUBLIC_EXECUTE_SUCCESS",
            result.log_path.read_text(
                encoding="utf-8"
            ),
        )

    def test_execute_failure(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = self.build_test_command(
            workspace,
            "import sys; sys.exit(9)",
        )

        with patch.object(
            self.runner,
            "build_execution_command",
            return_value=command,
        ):

            result = self.runner.execute(
                execution,
                workspace,
            )

        self.assertFalse(result.succeeded)

        self.assertEqual(
            result.exit_code,
            9,
        )

    def test_execute_timeout(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = self.build_test_command(
            workspace,
            "import time; time.sleep(30)",
            timeout_seconds=2,
        )

        with patch.object(
            self.runner,
            "build_execution_command",
            return_value=command,
        ):

            result = self.runner.execute(
                execution,
                workspace,
            )

        self.assertTrue(result.timed_out)

        self.assertFalse(result.succeeded)

        self.assertEqual(
            result.exit_code,
            124,
        )

    def test_execute_cancellation(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = self.build_test_command(
            workspace,
            "import time; time.sleep(30)",
            timeout_seconds=15,
        )

        cancellation_errors = []

        def request_cancellation():

            try:

                deadline = (
                    time.monotonic() + 10
                )

                process_path = (
                    workspace.logs_dir
                    / "process.json"
                )

                while not process_path.exists():

                    if (
                        time.monotonic()
                        >= deadline
                    ):

                        raise RuntimeError(
                            "Process did not start."
                        )

                    time.sleep(0.1)

                self.runner.cancel(
                    workspace.execution_id
                )

            except Exception as exc:

                cancellation_errors.append(exc)

        thread = threading.Thread(
            target=request_cancellation
        )

        thread.start()

        try:

            with patch.object(
                self.runner,
                "build_execution_command",
                return_value=command,
            ):

                result = self.runner.execute(
                    execution,
                    workspace,
                )

        finally:

            thread.join(timeout=15)

        self.assertFalse(thread.is_alive())

        self.assertEqual(
            cancellation_errors,
            [],
        )

        self.assertTrue(result.cancelled)

        self.assertFalse(result.succeeded)

        self.assertEqual(
            result.exit_code,
            130,
        )

    def test_duplicate_execution_rejected(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        command = self.build_test_command(
            workspace,
            "print('FIRST_EXECUTION')",
        )

        with patch.object(
            self.runner,
            "build_execution_command",
            return_value=command,
        ):

            self.runner.execute(
                execution,
                workspace,
            )

            with self.assertRaises(
                DockerExecutionConflictError
            ):

                self.runner.execute(
                    execution,
                    workspace,
                )

    def test_runner_concurrency_guard(self):

        workspace = self.create_workspace()

        execution = self.make_job(
            workspace
        )

        self.runner._execution_lock.acquire()

        try:

            with self.assertRaises(
                DockerExecutionConflictError
            ):

                self.runner.execute(
                    execution,
                    workspace,
                )

        finally:

            self.runner._execution_lock.release()

    def test_missing_supervisor_outcome(self):

        workspace = self.create_workspace()

        with self.assertRaises(
            DockerCommunicationError
        ):

            self.runner._read_outcome(
                workspace
            )

    def test_unconfirmed_termination_rejected(self):

        workspace = self.create_workspace()

        (
            workspace.logs_dir
            / "outcome.json"
        ).write_text(
            json.dumps(
                {
                    "execution_id": str(
                        workspace.execution_id
                    ),

                    "outcome": "CANCELLED",

                    "exit_code": 130,

                    "termination_confirmed": False,
                }
            ),
            encoding="utf-8",
        )

        with self.assertRaises(
            DockerCommunicationError
        ):

            self.runner._read_outcome(
                workspace
            )

    # ========================================================
    # Final container availability verification
    # ========================================================

    @classmethod
    def tearDownClass(cls):

        runtime = (
            cls.runner.inspect_runtime()
        )

        if (
            runtime.container_id
            != cls.runtime.container_id
        ):

            raise AssertionError(
                "Container identity changed "
                "during integration testing."
            )

        print(
            "\nVerified: persistent Spark container "
            "remains running."
        )


# ============================================================
# Entry point
# ============================================================

if __name__ == "__main__":

    unittest.main(
        verbosity=2
    )
