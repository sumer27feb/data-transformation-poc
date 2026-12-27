
import logging

from fastapi import HTTPException, status

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)

from app.compiler.context import CompilationError

from app.services.artifact_service import (
    ArtifactNotFound,
    ArtifactConflict,
    ArtifactStorageError,
)

from app.services.mapping_config_service import (
    MappingConfigNotFound,
    MappingConfigStorageError,
)

from app.services.source_config_service import (
    SourceConfigNotFound,
    SourceConfigStorageError,
)

from app.services.target_config_service import (
    TargetConfigNotFound,
    TargetConfigStorageError,
)


logger = logging.getLogger(__name__)


# ==================================================
# EXCEPTION CHAIN
# ==================================================


def get_exception_chain(
    error: Exception,
) -> tuple[BaseException, ...]:

    chain = []
    visited = set()

    current = error

    while current is not None:

        identity = id(current)

        if identity in visited:
            break

        visited.add(identity)
        chain.append(current)

        current = current.__cause__

    return tuple(chain)


# ==================================================
# HTTP ERROR CONSTRUCTION
# ==================================================


def build_http_error(
    status_code: int,
    code: str,
    message: str,
    **details,
) -> HTTPException:

    return HTTPException(
        status_code=status_code,
        detail={
            "code": code,
            "message": message,
            **details,
        },
    )


# ==================================================
# EXCEPTION TRANSLATION
# ==================================================


def translate_transformation_error(
    error: Exception,
) -> HTTPException:

    chain = get_exception_chain(error)

    # --------------------------------------------------
    # Missing configurations or artifacts
    # --------------------------------------------------

    for cause in chain:

        if isinstance(
            cause,
            (
                ArtifactNotFound,
                MappingConfigNotFound,
                SourceConfigNotFound,
                TargetConfigNotFound,
            ),
        ):

            return build_http_error(
                status.HTTP_404_NOT_FOUND,
                "RESOURCE_NOT_FOUND",
                str(error),
            )

    # --------------------------------------------------
    # Artifact revision conflict
    # --------------------------------------------------

    if isinstance(error, ArtifactConflict):

        return build_http_error(
            status.HTTP_409_CONFLICT,
            "ARTIFACT_CONFLICT",
            str(error),
        )

    # --------------------------------------------------
    # Storage and integrity failures
    # --------------------------------------------------

    for cause in chain:

        if isinstance(
            cause,
            (
                ArtifactStorageError,
                MappingConfigStorageError,
                SourceConfigStorageError,
                TargetConfigStorageError,
            ),
        ):

            logger.exception(
                "Transformation storage failure"
            )

            return build_http_error(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "STORAGE_ERROR",
                "Unable to read or persist "
                "the transformation artifact "
                "or its configuration.",
            )

    # --------------------------------------------------
    # AWS service failures
    # --------------------------------------------------

    for cause in chain:

        if isinstance(cause, ClientError):

            aws_code = str(
                cause.response.get(
                    "Error", {}
                ).get(
                    "Code", "Unknown"
                )
            )

            if aws_code in {
                "NoSuchKey",
                "NotFound",
                "404",
            } and isinstance(
                error, CompilationError
            ):

                return build_http_error(
                    status.HTTP_404_NOT_FOUND,
                    "RESOURCE_NOT_FOUND",
                    str(error),
                )

            logger.exception(
                "AWS service failure: %s",
                aws_code,
            )

            return build_http_error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "AWS_SERVICE_ERROR",
                "The storage service could not "
                "complete the request.",
            )

        if isinstance(cause, BotoCoreError):

            logger.exception(
                "AWS communication failure"
            )

            return build_http_error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "AWS_COMMUNICATION_ERROR",
                "Unable to communicate with "
                "the storage service.",
            )

    # --------------------------------------------------
    # Compiler configuration failures
    # --------------------------------------------------

    if isinstance(error, CompilationError):

        stage = getattr(error, "stage", None)

        if stage == "configuration_resolution":

            logger.exception(
                "Compiler configuration resolution failed"
            )

            return build_http_error(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "CONFIGURATION_RESOLUTION_ERROR",
                "Unable to resolve the compiler "
                "configuration.",
            )

        # ----------------------------------------------
        # Compilation and semantic validation failures
        # ----------------------------------------------

        return build_http_error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "COMPILATION_ERROR",
            str(error),
            stage=stage,
            node_id=getattr(
                error, "node_id", None
            ),
            operation=getattr(
                error, "operation", None
            ),
            field_pointer=getattr(
                error, "field_pointer", None
            ),
        )

    # --------------------------------------------------
    # Unexpected internal failure
    # --------------------------------------------------

    logger.exception(
        "Unexpected transformation API failure"
    )

    return build_http_error(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "INTERNAL_ERROR",
        "An unexpected transformation error occurred.",
    )
