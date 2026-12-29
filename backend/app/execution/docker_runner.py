
import hashlib
import json
import re
import subprocess
import threading
import time

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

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
    ExecutionStatus,
    JobExecution,
)

from app.execution.workspace_manager import (
    ExecutionWorkspace,
)


# ============================================================
# Runtime constants
# ============================================================

DOCKER_COMMAND_TIMEOUT_SECONDS = 15

TERMINATION_GRACE_SECONDS = 10

SUPERVISOR_EXIT_GRACE_SECONDS = 30

SPARK_SUBMIT_PATH = "/opt/spark/bin/spark-submit"

CONTAINER_PYTHON = "python3"


# ============================================================
# Docker runner exceptions
# ============================================================

class DockerRunnerError(Exception):
    pass


class DockerUnavailableError(DockerRunnerError):
    pass


class DockerContainerUnavailableError(DockerRunnerError):
    pass


class DockerRuntimeMismatchError(DockerRunnerError):
    pass


class DockerWorkspaceError(DockerRunnerError):
    pass


class DockerExecutionConflictError(DockerRunnerError):
    pass


class DockerCommunicationError(DockerRunnerError):
    pass


class DockerExecutionStateError(DockerRunnerError):
    pass


# ============================================================
# Runtime inspection result
# ============================================================

@dataclass(frozen=True)
class DockerRuntimeInfo:

    container_id: str

    container_name: str

    docker_image: str

    image_id: str

    running: bool

    memory_bytes: int

    nano_cpus: int

    workspace_source: str

    workspace_destination: str

    workspace_writable: bool


# ============================================================
# Container workspace paths
# ============================================================

@dataclass(frozen=True)
class ContainerWorkspace:

    root: PurePosixPath

    @property
    def artifact_path(self) -> PurePosixPath:

        return (
            self.root
            / "artifact"
            / "transformation.py"
        )

    @property
    def input_path(self) -> PurePosixPath:

        return (
            self.root
            / "input"
            / "source.ndjson"
        )

    @property
    def output_root(self) -> PurePosixPath:

        return (
            self.root
            / "results"
            / "output"
        )

    @property
    def results_dir(self) -> PurePosixPath:

        return self.root / "results"

    @property
    def logs_dir(self) -> PurePosixPath:

        return self.root / "logs"

    @property
    def cancellation_path(self) -> PurePosixPath:

        return self.logs_dir / "cancel.request"

    @property
    def process_path(self) -> PurePosixPath:

        return self.logs_dir / "process.json"

    @property
    def outcome_path(self) -> PurePosixPath:

        return self.logs_dir / "outcome.json"


# ============================================================
# Execution result
# ============================================================

@dataclass(frozen=True)
class DockerExecutionResult:

    execution_id: UUID

    container_id: str

    container_name: str

    exit_code: int

    docker_exit_code: int

    started_at: datetime

    finished_at: datetime

    duration_seconds: float

    log_path: Path

    timed_out: bool = False

    cancelled: bool = False

    @property
    def succeeded(self) -> bool:

        return (
            self.exit_code == 0
            and self.docker_exit_code == 0
            and not self.timed_out
            and not self.cancelled
        )


# ============================================================
# Container-side execution supervisor
# ============================================================

# This code runs inside the existing Spark container.
#
# It is intentionally compatible with Python 3.8.
#
# Responsibilities:
# - Launch Spark in a separate Linux process session.
# - Track the process identity.
# - Enforce execution timeout.
# - Observe cancellation requests.
# - Terminate the execution-specific process group.
# - Persist the execution outcome.
#
# The container itself is never stopped.

SUPERVISOR_CODE = r"""
import json
import os
import signal
import subprocess
import sys
import time

from pathlib import Path


(
    execution_id,
    timeout_value,
    grace_value,
    process_file,
    cancellation_file,
    outcome_file,
) = sys.argv[1:7]

spark_command = sys.argv[7:]

timeout_seconds = int(timeout_value)
grace_seconds = int(grace_value)

process_path = Path(process_file)
cancellation_path = Path(cancellation_file)
outcome_path = Path(outcome_file)


def write_json_atomic(path, data):

    temporary = path.with_name(
        path.name + ".tmp"
    )

    with temporary.open(
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(data, file)

        file.flush()

        os.fsync(file.fileno())

    os.replace(
        str(temporary),
        str(path),
    )


def group_members(group_id):

    members = []

    for entry in Path("/proc").iterdir():

        if not entry.name.isdigit():
            continue

        try:

            raw = (
                entry / "stat"
            ).read_text()

            fields = raw[
                raw.rfind(")") + 2:
            ].split()

            state = fields[0]

            process_group = int(fields[2])

            session_id = int(fields[3])

            if (
                process_group == group_id
                and session_id == group_id
                and state != "Z"
            ):

                members.append(
                    int(entry.name)
                )

        except (
            FileNotFoundError,
            ProcessLookupError,
        ):

            continue

    return members


def terminate_group(process):

    group_id = process.pid

    if group_members(group_id):

        try:

            os.killpg(
                group_id,
                signal.SIGTERM,
            )

        except ProcessLookupError:

            pass

    deadline = (
        time.monotonic()
        + grace_seconds
    )

    while time.monotonic() < deadline:

        process.poll()

        if not group_members(group_id):

            process.wait()

            return

        time.sleep(0.2)

    if group_members(group_id):

        try:

            os.killpg(
                group_id,
                signal.SIGKILL,
            )

        except ProcessLookupError:

            pass

    deadline = time.monotonic() + 5

    while time.monotonic() < deadline:

        process.poll()

        if not group_members(group_id):

            process.wait()

            return

        time.sleep(0.2)

    raise RuntimeError(
        "Unable to confirm process-group termination."
    )


def main():

    started = time.monotonic()

    process = None

    outcome = "FAILED"

    exit_code = 1

    error = None

    termination_confirmed = False

    try:

        if cancellation_path.exists():

            outcome = "CANCELLED"

            exit_code = 130

            termination_confirmed = True

        else:

            process = subprocess.Popen(
                spark_command,
                start_new_session=True,
            )

            write_json_atomic(
                process_path,
                {
                    "execution_id": execution_id,
                    "supervisor_pid": os.getpid(),
                    "spark_pid": process.pid,
                    "process_group_id": process.pid,
                },
            )

            print(
                "[runner] Spark execution started",
                flush=True,
            )

            while True:

                result = process.poll()

                if result is not None:

                    exit_code = result

                    outcome = (
                        "COMPLETED"
                        if result == 0
                        else "FAILED"
                    )

                    # Remove any remaining descendants
                    # belonging to this execution.

                    terminate_group(process)

                    termination_confirmed = True

                    break

                if cancellation_path.exists():

                    print(
                        "[runner] Cancellation requested",
                        flush=True,
                    )

                    terminate_group(process)

                    termination_confirmed = True

                    outcome = "CANCELLED"

                    exit_code = 130

                    break

                if (
                    time.monotonic() - started
                    >= timeout_seconds
                ):

                    print(
                        "[runner] Execution timed out",
                        flush=True,
                    )

                    terminate_group(process)

                    termination_confirmed = True

                    outcome = "TIMED_OUT"

                    exit_code = 124

                    break

                time.sleep(0.2)

    except Exception as exc:

        error = str(exc)

        outcome = "SUPERVISOR_ERROR"

        exit_code = 125

        print(
            "[runner] Supervisor error: " + error,
            file=sys.stderr,
            flush=True,
        )

        if process is not None:

            try:

                terminate_group(process)

                termination_confirmed = True

            except Exception as termination_error:

                error += (
                    "; termination error: "
                    + str(termination_error)
                )

        else:

            termination_confirmed = True

    write_json_atomic(
        outcome_path,
        {
            "execution_id": execution_id,
            "outcome": outcome,
            "exit_code": exit_code,
            "duration_seconds": (
                time.monotonic() - started
            ),
            "termination_confirmed": (
                termination_confirmed
            ),
            "error": error,
        },
    )

    print(
        "[runner] Outcome: " + outcome,
        flush=True,
    )

    # Linux process return codes must be nonnegative.

    if exit_code < 0:

        return 128 + abs(exit_code)

    return exit_code


sys.exit(main())
"""


# ============================================================
# Container-side workspace verification
# ============================================================

WORKSPACE_PROBE_CODE = r"""
import sys

from pathlib import Path


probe_path = Path(sys.argv[1])

expected_content = sys.argv[2]

if probe_path.read_text(
    encoding="utf-8"
) != expected_content:

    raise RuntimeError(
        "Workspace probe content mismatch."
    )

probe_path.write_text(
    expected_content + ":verified",
    encoding="utf-8",
)

print("WORKSPACE_OK")
"""


# ============================================================
# Docker runner
# ============================================================

class DockerRunner:

    def __init__(self):

        self.container_name = (
            SPARK_CONTAINER_NAME
        )

        self.container_workspace_root = (
            SPARK_CONTAINER_WORKSPACE_DIR
        )

        self.workspace_root = (
            EXECUTION_WORKSPACE_DIR
        )

        self.expected_image = (
            SPARK_DOCKER_IMAGE
        )

        self._execution_lock = (
            threading.Lock()
        )

    # --------------------------------------------------------
    # Execute bounded Docker CLI command
    # --------------------------------------------------------

    @staticmethod
    def _run_command(
        arguments: list[str],
        *,
        timeout: int = (
            DOCKER_COMMAND_TIMEOUT_SECONDS
        ),
    ) -> subprocess.CompletedProcess:

        try:

            return subprocess.run(
                ["docker", *arguments],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                shell=False,
            )

        except FileNotFoundError as exc:

            raise DockerUnavailableError(
                "Docker CLI is not available."
            ) from exc

        except subprocess.TimeoutExpired as exc:

            raise DockerCommunicationError(
                "Docker command timed out."
            ) from exc

        except OSError as exc:

            raise DockerCommunicationError(
                "Unable to communicate with Docker."
            ) from exc

    # --------------------------------------------------------
    # Convert configured memory limit to bytes
    # --------------------------------------------------------

    @staticmethod
    def _memory_to_bytes(value: str) -> int:

        match = re.fullmatch(
            r"([0-9]+)([bkmg]?)",
            value.lower(),
        )

        if match is None:

            raise DockerRuntimeMismatchError(
                f"Unsupported memory configuration: "
                f"{value!r}"
            )

        amount = int(match.group(1))

        unit = match.group(2)

        multiplier = {
            "": 1,
            "b": 1,
            "k": 1024,
            "m": 1024 ** 2,
            "g": 1024 ** 3,
        }[unit]

        if amount <= 0:

            raise DockerRuntimeMismatchError(
                "Memory allocation must be positive."
            )

        return amount * multiplier

    # --------------------------------------------------------
    # Verify Docker daemon availability
    # --------------------------------------------------------

    def check_docker_available(self) -> None:

        result = self._run_command(
            [
                "version",
                "--format",
                "{{.Server.Version}}",
            ]
        )

        if (
            result.returncode != 0
            or not result.stdout.strip()
        ):

            raise DockerUnavailableError(
                "Docker daemon is unavailable. "
                f"{result.stderr.strip()}"
            )

    # --------------------------------------------------------
    # Inspect externally managed container
    # --------------------------------------------------------

    def inspect_runtime(
        self,
    ) -> DockerRuntimeInfo:

        self.check_docker_available()

        result = self._run_command(
            [
                "inspect",
                "--type",
                "container",
                self.container_name,
            ]
        )

        if result.returncode != 0:

            raise DockerContainerUnavailableError(
                f"Unable to inspect container "
                f"{self.container_name!r}. "
                f"{result.stderr.strip()}"
            )

        try:

            data = json.loads(
                result.stdout
            )[0]

            state = data["State"]

            config = data["Config"]

            host_config = data["HostConfig"]

            mounts = data["Mounts"]

        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ) as exc:

            raise DockerCommunicationError(
                "Docker returned invalid "
                "container inspection data."
            ) from exc

        if (
            not state.get("Running")
            or state.get("Paused")
            or state.get("Restarting")
        ):

            raise DockerContainerUnavailableError(
                f"Container {self.container_name!r} "
                "is not available for execution."
            )

        if (
            config["Image"]
            != self.expected_image
        ):

            raise DockerRuntimeMismatchError(
                "Running container does not use "
                "the configured Spark image."
            )

        memory_bytes = host_config["Memory"]

        nano_cpus = host_config["NanoCpus"]

        if memory_bytes != self._memory_to_bytes(
            SPARK_DOCKER_MEMORY
        ):

            raise DockerRuntimeMismatchError(
                "Container memory allocation does "
                "not match the runtime configuration."
            )

        if nano_cpus != (
            SPARK_DOCKER_CPUS * 1_000_000_000
        ):

            raise DockerRuntimeMismatchError(
                "Container CPU allocation does "
                "not match the runtime configuration."
            )

        expected_destination = str(
            self.container_workspace_root
        )

        matching_mounts = [

            mount

            for mount in mounts

            if mount.get("Destination")
            == expected_destination
        ]

        if len(matching_mounts) != 1:

            raise DockerWorkspaceError(
                "Configured workspace mount "
                "was not found."
            )

        mount = matching_mounts[0]

        if mount.get("Type") != "bind":

            raise DockerWorkspaceError(
                "Execution workspace must use "
                "a bind mount."
            )

        if not mount.get("RW"):

            raise DockerWorkspaceError(
                "Execution workspace mount "
                "must be writable."
            )

        return DockerRuntimeInfo(
            container_id=data["Id"],
            container_name=self.container_name,
            docker_image=config["Image"],
            image_id=data["Image"],
            running=True,
            memory_bytes=memory_bytes,
            nano_cpus=nano_cpus,
            workspace_source=mount["Source"],
            workspace_destination=(
                expected_destination
            ),
            workspace_writable=True,
        )

    # --------------------------------------------------------
    # Verify shared host/container workspace
    # --------------------------------------------------------

    def verify_workspace_mount(
        self,
        runtime: DockerRuntimeInfo | None = None,
    ) -> None:

        if runtime is None:

            runtime = self.inspect_runtime()

        if not self.workspace_root.is_dir():

            raise DockerWorkspaceError(
                "Host execution workspace "
                "does not exist."
            )

        token = uuid4().hex

        filename = (
            f".docker_probe_{token}"
        )

        host_path = (
            self.workspace_root
            / filename
        )

        container_path = (
            self.container_workspace_root
            / filename
        )

        created = False

        try:

            with host_path.open(
                "x",
                encoding="utf-8",
            ) as file:

                created = True

                file.write(token)

            result = self._run_command(
                [
                    "exec",
                    runtime.container_id,
                    CONTAINER_PYTHON,
                    "-c",
                    WORKSPACE_PROBE_CODE,
                    str(container_path),
                    token,
                ]
            )

            if result.returncode != 0:

                raise DockerWorkspaceError(
                    "Container could not access "
                    "the shared workspace. "
                    f"{result.stderr.strip()}"
                )

            actual = host_path.read_text(
                encoding="utf-8"
            )

            if actual != token + ":verified":

                raise DockerWorkspaceError(
                    "Container workspace changes "
                    "are not visible on the host."
                )

        except OSError as exc:

            raise DockerWorkspaceError(
                "Workspace verification failed."
            ) from exc

        finally:

            if created:

                host_path.unlink(
                    missing_ok=True
                )

    # --------------------------------------------------------
    # Validate local workspace identity
    # --------------------------------------------------------

    def _validate_workspace_identity(
        self,
        workspace: ExecutionWorkspace,
    ) -> None:

        expected = (
            self.workspace_root
            / str(workspace.execution_id)
        )

        if (
            workspace.root != expected
            or workspace.root.resolve() != expected
            or not workspace.root.is_dir()
        ):

            raise DockerWorkspaceError(
                "Execution workspace does not "
                "match the configured host workspace."
            )

        if workspace.root.is_symlink():

            raise DockerWorkspaceError(
                "Execution workspace cannot "
                "be a symbolic link."
            )

    # --------------------------------------------------------
    # Convert Windows workspace to Linux workspace
    # --------------------------------------------------------

    def get_container_workspace(
        self,
        workspace: ExecutionWorkspace,
    ) -> ContainerWorkspace:

        self._validate_workspace_identity(
            workspace
        )

        return ContainerWorkspace(
            root=(
                self.container_workspace_root
                / str(workspace.execution_id)
            )
        )

    # --------------------------------------------------------
    # Calculate staged file checksum
    # --------------------------------------------------------

    @staticmethod
    def _checksum(path: Path) -> str:

        digest = hashlib.sha256()

        with path.open("rb") as file:

            while chunk := file.read(
                1024 * 1024
            ):

                digest.update(chunk)

        return digest.hexdigest()

    # --------------------------------------------------------
    # Validate execution request
    # --------------------------------------------------------

    def _validate_execution(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
        runtime: DockerRuntimeInfo,
    ) -> None:

        if execution.status != (
            ExecutionStatus.RUNNING
        ):

            raise DockerExecutionStateError(
                "Execution must be in RUNNING state."
            )

        if execution.cancel_requested:

            raise DockerExecutionConflictError(
                "Execution already has a pending "
                "cancellation request."
            )

        if (
            execution.execution_id
            != workspace.execution_id
        ):

            raise DockerWorkspaceError(
                "Execution and workspace "
                "identities do not match."
            )

        self._validate_workspace_identity(
            workspace
        )

        expected_runtime = execution.runtime

        if (
            expected_runtime.container_name
            != runtime.container_name

            or expected_runtime.container_id
            != runtime.container_id

            or expected_runtime.docker_image
            != runtime.docker_image

            or expected_runtime.docker_cpus
            != SPARK_DOCKER_CPUS

            or expected_runtime.docker_memory
            != SPARK_DOCKER_MEMORY

            or expected_runtime.spark_master
            != SPARK_MASTER

            or expected_runtime.driver_memory
            != SPARK_DRIVER_MEMORY

            or expected_runtime.timeout_seconds
            != SPARK_EXECUTION_TIMEOUT_SECONDS
        ):

            raise DockerRuntimeMismatchError(
                "Execution runtime metadata does "
                "not match the available runtime."
            )

        for directory in (
            workspace.artifact_dir,
            workspace.input_dir,
            workspace.results_dir,
            workspace.logs_dir,
        ):

            if (
                not directory.is_dir()
                or directory.is_symlink()
                or directory.resolve() != directory
            ):

                raise DockerWorkspaceError(
                    f"Invalid workspace directory: "
                    f"{directory.name}"
                )

        for path in (
            workspace.artifact_path,
            workspace.input_path,
        ):

            if (
                not path.is_file()
                or path.is_symlink()
                or path.resolve() != path
            ):

                raise DockerWorkspaceError(
                    f"Required staged file is "
                    f"unavailable: {path.name}"
                )

        if (
            workspace.output_root.exists()
            or workspace.output_root.is_symlink()
        ):

            raise DockerExecutionConflictError(
                "Spark output root already exists."
            )

        if execution.input.checksum is None:

            raise DockerExecutionStateError(
                "Execution input checksum "
                "has not been recorded."
            )

        if (
            workspace.input_path.stat().st_size
            != execution.input.size_bytes
        ):

            raise DockerWorkspaceError(
                "Staged input size has changed."
            )

        if (
            self._checksum(
                workspace.artifact_path
            )
            != execution.artifact_checksum
        ):

            raise DockerWorkspaceError(
                "Staged artifact checksum "
                "verification failed."
            )

        if (
            self._checksum(
                workspace.input_path
            )
            != execution.input.checksum
        ):

            raise DockerWorkspaceError(
                "Staged input checksum "
                "verification failed."
            )

    # --------------------------------------------------------
    # Build Spark submission arguments
    # --------------------------------------------------------

    def build_spark_command(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> list[str]:

        container_workspace = (
            self.get_container_workspace(
                workspace
            )
        )

        return [
            SPARK_SUBMIT_PATH,

            "--master",
            execution.runtime.spark_master,

            "--driver-memory",
            execution.runtime.driver_memory,

            str(
                container_workspace.artifact_path
            ),

            "--input",
            str(
                container_workspace.input_path
            ),

            "--output",
            str(
                container_workspace.output_root
            ),
        ]

    # --------------------------------------------------------
    # Build supervised Docker execution command
    # --------------------------------------------------------

    def build_execution_command(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
        runtime: DockerRuntimeInfo,
    ) -> list[str]:

        container_workspace = (
            self.get_container_workspace(
                workspace
            )
        )

        spark_command = (
            self.build_spark_command(
                execution,
                workspace,
            )
        )

        return [
            "docker",

            "exec",

            runtime.container_id,

            CONTAINER_PYTHON,

            "-u",

            "-c",

            SUPERVISOR_CODE,

            str(execution.execution_id),

            str(
                execution.runtime.timeout_seconds
            ),

            str(
                TERMINATION_GRACE_SECONDS
            ),

            str(
                container_workspace.process_path
            ),

            str(
                container_workspace.cancellation_path
            ),

            str(
                container_workspace.outcome_path
            ),

            *spark_command,
        ]

    # --------------------------------------------------------
    # Request execution cancellation
    # --------------------------------------------------------

    def cancel(
        self,
        execution_id: UUID | str,
    ) -> bool:

        execution_id = UUID(
            str(execution_id)
        )

        workspace = ExecutionWorkspace(
            execution_id=execution_id,
            root=(
                self.workspace_root
                / str(execution_id)
            ),
        )

        self._validate_workspace_identity(
            workspace
        )

        if (
            not workspace.logs_dir.is_dir()
            or workspace.logs_dir.is_symlink()
            or workspace.logs_dir.resolve()
            != workspace.logs_dir
        ):

            raise DockerWorkspaceError(
                "Execution logs directory is invalid."
            )

        outcome_path = (
            workspace.logs_dir
            / "outcome.json"
        )

        if outcome_path.exists():

            return False

        cancellation_path = (
            workspace.logs_dir
            / "cancel.request"
        )

        try:

            with cancellation_path.open(
                "x",
                encoding="utf-8",
            ) as file:

                file.write(
                    str(execution_id)
                )

            return True

        except FileExistsError:

            return False

        except OSError as exc:

            raise DockerCommunicationError(
                "Unable to publish "
                "execution cancellation request."
            ) from exc

    # --------------------------------------------------------
    # Read supervisor outcome
    # --------------------------------------------------------

    @staticmethod
    def _read_outcome(
        workspace: ExecutionWorkspace,
    ) -> dict:

        outcome_path = (
            workspace.logs_dir
            / "outcome.json"
        )

        try:

            data = json.loads(
                outcome_path.read_text(
                    encoding="utf-8"
                )
            )

        except (
            OSError,
            ValueError,
        ) as exc:

            raise DockerCommunicationError(
                "Execution supervisor did not "
                "produce a readable outcome. "
                "Process termination is unconfirmed."
            ) from exc

        if not isinstance(data, dict):

            raise DockerCommunicationError(
                "Invalid supervisor outcome."
            )

        if data.get("execution_id") != str(
            workspace.execution_id
        ):

            raise DockerCommunicationError(
                "Supervisor outcome identity mismatch."
            )

        if data.get("outcome") not in {
            "COMPLETED",
            "FAILED",
            "CANCELLED",
            "TIMED_OUT",
            "SUPERVISOR_ERROR",
        }:

            raise DockerCommunicationError(
                "Unknown supervisor outcome."
            )

        if data.get(
            "termination_confirmed"
        ) is not True:

            raise DockerCommunicationError(
                "Spark process termination "
                "could not be confirmed."
            )

        if type(data.get("exit_code")) is not int:

            raise DockerCommunicationError(
                "Invalid execution exit code."
            )

        return data

    # --------------------------------------------------------
    # Execute staged transformation
    # --------------------------------------------------------

    def execute(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> DockerExecutionResult:

        acquired = self._execution_lock.acquire(
            blocking=False
        )

        if not acquired:

            raise DockerExecutionConflictError(
                "This runner already has "
                "an active execution."
            )

        try:

            return self._execute(
                execution,
                workspace,
            )

        finally:

            self._execution_lock.release()

    # --------------------------------------------------------
    # Internal execution implementation
    # --------------------------------------------------------

    def _execute(
        self,
        execution: JobExecution,
        workspace: ExecutionWorkspace,
    ) -> DockerExecutionResult:

        runtime = self.inspect_runtime()

        self._validate_execution(
            execution,
            workspace,
            runtime,
        )

        self.verify_workspace_mount(
            runtime
        )

        for filename in (
            "process.json",
            "outcome.json",
            "process.json.tmp",
            "outcome.json.tmp",
        ):

            if (
                workspace.logs_dir / filename
            ).exists():

                raise DockerExecutionConflictError(
                    "Execution already contains "
                    "supervisor state."
                )

        command = self.build_execution_command(
            execution,
            workspace,
            runtime,
        )

        started_at = datetime.now(
            timezone.utc
        )

        started_monotonic = time.monotonic()

        process = None

        try:

            # Exclusive creation prevents an existing
            # execution log from being overwritten.

            with workspace.log_path.open(
                "xb"
            ) as log_file:

                header = (
                    "[runner] Execution: "
                    f"{execution.execution_id}\n"

                    "[runner] Container: "
                    f"{runtime.container_id}\n"

                    "[runner] Started at: "
                    f"{started_at.isoformat()}\n"
                )

                log_file.write(
                    header.encode("utf-8")
                )

                log_file.flush()

                process = subprocess.Popen(
                    command,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    shell=False,
                )

                host_timeout = (
                    execution.runtime.timeout_seconds
                    + TERMINATION_GRACE_SECONDS
                    + SUPERVISOR_EXIT_GRACE_SECONDS
                )

                try:

                    docker_exit_code = process.wait(
                        timeout=host_timeout
                    )

                except subprocess.TimeoutExpired:

                    # The in-container supervisor owns
                    # the normal timeout mechanism.
                    #
                    # This is a secondary host-side
                    # communication watchdog.

                    self.cancel(
                        execution.execution_id
                    )

                    try:

                        docker_exit_code = (
                            process.wait(
                                timeout=(
                                    SUPERVISOR_EXIT_GRACE_SECONDS
                                )
                            )
                        )

                    except subprocess.TimeoutExpired as exc:

                        process.kill()

                        process.wait()

                        raise DockerCommunicationError(
                            "Docker execution did not "
                            "respond to the watchdog. "
                            "Container-side termination "
                            "is unconfirmed."
                        ) from exc

        except FileExistsError as exc:

            raise DockerExecutionConflictError(
                "Execution log already exists."
            ) from exc

        except FileNotFoundError as exc:

            raise DockerUnavailableError(
                "Docker CLI or execution "
                "workspace is unavailable."
            ) from exc

        except OSError as exc:

            raise DockerCommunicationError(
                "Unable to launch or monitor "
                "Docker execution."
            ) from exc

        finally:

            if (
                process is not None
                and process.poll() is None
            ):

                # This only terminates the host CLI.
                # It must never be treated as proof
                # that Spark has stopped.

                process.kill()

                process.wait()

        outcome = self._read_outcome(
            workspace
        )

        finished_at = datetime.now(
            timezone.utc
        )

        duration_seconds = (
            time.monotonic()
            - started_monotonic
        )

        if outcome["outcome"] == (
            "SUPERVISOR_ERROR"
        ):

            raise DockerCommunicationError(
                "Execution supervisor failed: "
                f"{outcome.get('error')}"
            )

        exit_code = outcome["exit_code"]

        expected_docker_exit = (
            exit_code
            if exit_code >= 0
            else 128 + abs(exit_code)
        )

        if (
            docker_exit_code
            != expected_docker_exit
        ):

            raise DockerCommunicationError(
                "Docker exit code does not match "
                "the supervisor outcome."
            )

        return DockerExecutionResult(
            execution_id=(
                execution.execution_id
            ),
            container_id=(
                runtime.container_id
            ),
            container_name=(
                runtime.container_name
            ),
            exit_code=exit_code,
            docker_exit_code=(
                docker_exit_code
            ),
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=duration_seconds,
            log_path=workspace.log_path,
            timed_out=(
                outcome["outcome"]
                == "TIMED_OUT"
            ),
            cancelled=(
                outcome["outcome"]
                == "CANCELLED"
            ),
        )
