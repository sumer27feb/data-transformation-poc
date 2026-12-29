
import os
import re

from pathlib import Path, PurePosixPath
from dotenv import load_dotenv


# ============================================================
# Application paths and environment
# ============================================================

BASE_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = BASE_DIR / ".env"

load_dotenv(ENV_PATH, override=True)


# ============================================================
# AWS configuration
# ============================================================

AWS_PROFILE = os.getenv("AWS_PROFILE")
AWS_REGION = os.getenv("AWS_REGION")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME")


# ============================================================
# S3 storage prefixes
# ============================================================

S3_RAW_PREFIX = os.getenv(
    "S3_RAW_PREFIX",
    "raw/"
)

S3_SOURCE_CONFIG_PREFIX = os.getenv(
    "S3_SOURCE_CONFIG_PREFIX",
    "metadata/source_configs/"
)

S3_TARGET_CONFIG_PREFIX = os.getenv(
    "S3_TARGET_CONFIG_PREFIX",
    "metadata/target_configs/"
)

S3_MAPPING_CONFIG_PREFIX = os.getenv(
    "S3_MAPPING_CONFIG_PREFIX",
    "metadata/mapping_configs/"
)

S3_PYSPARK_ARTIFACT_PREFIX = os.getenv(
    "S3_PYSPARK_ARTIFACT_PREFIX",
    "artifacts/pyspark/"
)

S3_JOB_EXECUTION_PREFIX = os.getenv(
    "S3_JOB_EXECUTION_PREFIX",
    "metadata/job_executions/"
)

S3_PROCESSED_PREFIX = os.getenv(
    "S3_PROCESSED_PREFIX",
    "processed/"
)

S3_TEMP_PREFIX = os.getenv(
    "S3_TEMP_PREFIX",
    "temp/"
)


# ============================================================
# Configuration validation helpers
# ============================================================

def _get_positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default))

    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(
            f"{name} must be a positive integer. "
            f"Received: {raw_value!r}"
        ) from exc

    if value <= 0:
        raise ValueError(
            f"{name} must be greater than zero. "
            f"Received: {value}"
        )

    return value


def _get_non_empty_string(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()

    if not value:
        raise ValueError(f"{name} must not be empty.")

    return value


def _get_container_name(name: str, default: str) -> str:
    value = _get_non_empty_string(name, default)

    if not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9_.-]*",
        value,
    ):
        raise ValueError(
            f"{name} must be a valid Docker container name. "
            f"Received: {value!r}"
        )

    return value


def _get_container_path(
    name: str,
    default: str,
) -> PurePosixPath:

    value = _get_non_empty_string(name, default)

    path = PurePosixPath(value)

    if (
        not path.is_absolute()
        or path.anchor != "/"
        or path == PurePosixPath("/")
        or ".." in path.parts
        or "\\" in value
        or any(ord(character) < 32 for character in value)
    ):
        raise ValueError(
            f"{name} must be an absolute Linux directory "
            f"path other than the filesystem root. "
            f"Received: {value!r}"
        )

    return path


# ============================================================
# Local execution workspace
# ============================================================

_workspace_path = Path(
    _get_non_empty_string(
        "EXECUTION_WORKSPACE_DIR",
        "execution_workspace"
    )
).expanduser()

if not _workspace_path.is_absolute():
    _workspace_path = BASE_DIR / _workspace_path

EXECUTION_WORKSPACE_DIR = _workspace_path.resolve()


# ============================================================
# Externally managed Apache Spark Docker runtime
# ============================================================

SPARK_DOCKER_IMAGE = _get_non_empty_string(
    "SPARK_DOCKER_IMAGE",
    "apache/spark:3.5.0-python3"
)

SPARK_CONTAINER_NAME = _get_container_name(
    "SPARK_CONTAINER_NAME",
    "spark-runtime"
)

SPARK_CONTAINER_WORKSPACE_DIR = _get_container_path(
    "SPARK_CONTAINER_WORKSPACE_DIR",
    "/workspaces"
)

SPARK_MASTER = _get_non_empty_string(
    "SPARK_MASTER",
    "local[2]"
)

SPARK_DOCKER_CPUS = _get_positive_int(
    "SPARK_DOCKER_CPUS",
    2
)

SPARK_DOCKER_MEMORY = _get_non_empty_string(
    "SPARK_DOCKER_MEMORY",
    "3g"
)

SPARK_DRIVER_MEMORY = _get_non_empty_string(
    "SPARK_DRIVER_MEMORY",
    "1g"
)

SPARK_EXECUTION_TIMEOUT_SECONDS = _get_positive_int(
    "SPARK_EXECUTION_TIMEOUT_SECONDS",
    600
)
