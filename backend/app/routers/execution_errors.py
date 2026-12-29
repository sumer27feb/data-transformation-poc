import logging

from fastapi import HTTPException
from botocore.exceptions import (
    ClientError,
    BotoCoreError,
)

from app.execution.execution_manager import (
    ExecutionBusyError,
    ExecutionRuntimeBlockedError,
    ExecutionManagerStateError,
    ExecutionSubmissionError,
    ExecutionCancellationError,
    ExecutionCancellationSignalError,
)

from app.services.execution_repository import (
    ExecutionNotFoundError,
    ExecutionConflictError,
    ExecutionStorageError,
    ExecutionStateError,
)

from app.services.artifact_service import (
    ArtifactNotFound,
    ArtifactConflict,
    ArtifactStorageError,
)

from app.execution.workspace_manager import (
    WorkspaceNotFoundError,
    WorkspaceIntegrityError,
    WorkspaceStorageError,
    WorkspaceConflictError,
    WorkspaceError,
)


logger = logging.getLogger(__name__)


def execution_http_error(
    status_code: int,
    code: str,
    message: str,
) -> HTTPException:

    return HTTPException(
        status_code=status_code,
        detail={
            "code": code,
            "message": message,
        },
    )


def translate_execution_error(
    error: Exception,
) -> HTTPException:

    if isinstance(error, HTTPException):

        return error

    # ==================================================
    # Execution manager errors
    # ==================================================

    if isinstance(error, ExecutionBusyError):

        return execution_http_error(
            409,
            "EXECUTION_BUSY",
            str(error),
        )

    if isinstance(error, ExecutionRuntimeBlockedError):

        return execution_http_error(
            503,
            "EXECUTION_RUNTIME_BLOCKED",
            str(error),
        )

    if isinstance(error, ExecutionCancellationSignalError):

        return execution_http_error(
            503,
            "CANCELLATION_SIGNAL_FAILED",
            str(error),
        )

    if isinstance(error, ExecutionCancellationError):

        return execution_http_error(
            409,
            "CANCELLATION_NOT_ALLOWED",
            str(error),
        )

    if isinstance(error, ExecutionManagerStateError):

        return execution_http_error(
            409,
            "EXECUTION_MANAGER_STATE_INVALID",
            str(error),
        )

    if isinstance(error, ExecutionSubmissionError):

        return execution_http_error(
            422,
            "EXECUTION_SUBMISSION_INVALID",
            str(error),
        )

    # ==================================================
    # Execution repository errors
    # ==================================================

    if isinstance(error, ExecutionNotFoundError):

        return execution_http_error(
            404,
            "EXECUTION_NOT_FOUND",
            str(error),
        )

    if isinstance(error, ExecutionConflictError):

        return execution_http_error(
            409,
            "EXECUTION_METADATA_CONFLICT",
            str(error),
        )

    if isinstance(error, ExecutionStateError):

        return execution_http_error(
            409,
            "EXECUTION_STATE_INVALID",
            str(error),
        )

    if isinstance(error, ExecutionStorageError):

        logger.error(
            "Execution storage failure: %s",
            error,
        )

        return execution_http_error(
            503,
            "EXECUTION_STORAGE_UNAVAILABLE",
            "Execution metadata storage is unavailable.",
        )

    # ==================================================
    # Artifact errors
    # ==================================================

    if isinstance(error, ArtifactNotFound):

        return execution_http_error(
            404,
            "ARTIFACT_NOT_FOUND",
            str(error),
        )

    if isinstance(error, ArtifactConflict):

        return execution_http_error(
            409,
            "ARTIFACT_CONFLICT",
            str(error),
        )

    if isinstance(error, ArtifactStorageError):

        logger.error(
            "Artifact storage failure: %s",
            error,
        )

        return execution_http_error(
            503,
            "ARTIFACT_STORAGE_UNAVAILABLE",
            "Artifact storage is unavailable.",
        )

    # ==================================================
    # Workspace and input errors
    # ==================================================

    if isinstance(error, WorkspaceNotFoundError):

        return execution_http_error(
            404,
            "WORKSPACE_RESOURCE_NOT_FOUND",
            str(error),
        )

    if isinstance(error, WorkspaceConflictError):

        return execution_http_error(
            409,
            "WORKSPACE_CONFLICT",
            str(error),
        )

    if isinstance(error, WorkspaceIntegrityError):

        return execution_http_error(
            422,
            "WORKSPACE_INTEGRITY_FAILED",
            str(error),
        )

    if isinstance(error, WorkspaceStorageError):

        logger.error(
            "Workspace storage failure: %s",
            error,
        )

        return execution_http_error(
            503,
            "WORKSPACE_STORAGE_UNAVAILABLE",
            "Workspace storage is unavailable.",
        )

    if isinstance(error, WorkspaceError):

        logger.error(
            "Workspace failure: %s",
            error,
        )

        return execution_http_error(
            500,
            "WORKSPACE_ERROR",
            "A workspace operation failed.",
        )

    # ==================================================
    # AWS errors
    # ==================================================

    if isinstance(error, ClientError):

        aws_code = error.response.get(
            "Error",
            {},
        ).get(
            "Code",
            "",
        )

        if aws_code in {
            "NoSuchKey",
            "NoSuchVersion",
            "NotFound",
            "404",
        }:

            return execution_http_error(
                404,
                "STORAGE_RESOURCE_NOT_FOUND",
                "The requested storage resource does not exist.",
            )

        if aws_code in {
            "PreconditionFailed",
            "ConditionalRequestConflict",
            "409",
            "412",
        }:

            return execution_http_error(
                409,
                "STORAGE_CONFLICT",
                "The storage resource has changed.",
            )

        logger.error(
            "AWS request failed: %s",
            error,
        )

        return execution_http_error(
            503,
            "AWS_STORAGE_ERROR",
            "An AWS storage operation failed.",
        )

    if isinstance(error, BotoCoreError):

        logger.error(
            "AWS communication failed: %s",
            error,
        )

        return execution_http_error(
            503,
            "AWS_COMMUNICATION_ERROR",
            "Unable to communicate with AWS.",
        )

    # ==================================================
    # Unexpected internal errors
    # ==================================================

    logger.error(
        "Unexpected execution API error: %s",
        error,
        exc_info=(
            type(error),
            error,
            error.__traceback__,
        ),
    )

    return execution_http_error(
        500,
        "INTERNAL_EXECUTION_ERROR",
        "An unexpected execution error occurred.",
    )