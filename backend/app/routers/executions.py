from typing import Annotated
from uuid import UUID
import hashlib

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Request,
    Response,
    Query,
    status,
)

from fastapi.responses import PlainTextResponse

from app.models.job_execution import (
    JobExecution,
    JobExecutionCreate,
    ExecutionStatus,
)

from app.execution.execution_manager import (
    ExecutionManager,
)

from app.services.s3_service import (
    S3Service,
)

from app.routers.execution_errors import (
    execution_http_error,
    translate_execution_error,
)


router = APIRouter(
    prefix="/api/executions",
    tags=["Job Executions"],
)


# ============================================================
# Execution manager dependency
# ============================================================

def get_execution_manager(
    request: Request,
) -> ExecutionManager:

    manager = getattr(
        request.app.state,
        "execution_manager",
        None,
    )

    if manager is None:

        raise execution_http_error(
            503,
            "EXECUTION_MANAGER_UNAVAILABLE",
            "Execution manager has not been initialized.",
        )

    return manager


ExecutionManagerDependency = Annotated[
    ExecutionManager,
    Depends(get_execution_manager),
]


# ============================================================
# Submit execution
# ============================================================

@router.post(
    "",
    response_model=JobExecution,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_execution_endpoint(
    request: JobExecutionCreate,
    background_tasks: BackgroundTasks,
    response: Response,
    manager: ExecutionManagerDependency,
) -> JobExecution:

    try:

        execution = manager.submit_execution(
            request,
            background_tasks,
        )

    except Exception as error:

        raise translate_execution_error(
            error
        ) from error

    response.headers["Location"] = (
        f"/api/executions/"
        f"{execution.execution_id}"
    )

    response.headers["Cache-Control"] = (
        "no-store"
    )

    return execution


# ============================================================
# List execution history
# ============================================================

@router.get(
    "",
    response_model=list[JobExecution],
)
def list_executions_endpoint(
    response: Response,
    manager: ExecutionManagerDependency,
    execution_status: Annotated[
        ExecutionStatus | None,
        Query(
            alias="status",
            description="Filter executions by status",
        ),
    ] = None,
) -> list[JobExecution]:

    try:

        executions = manager.list_executions(
            status=execution_status,
        )

    except Exception as error:

        raise translate_execution_error(
            error
        ) from error

    response.headers["Cache-Control"] = (
        "no-store"
    )

    return executions


# ============================================================
# Retrieve execution metadata
# ============================================================

@router.get(
    "/{execution_id}",
    response_model=JobExecution,
)
def get_execution_endpoint(
    execution_id: UUID,
    response: Response,
    manager: ExecutionManagerDependency,
) -> JobExecution:

    try:

        execution = manager.get_execution(
            execution_id
        )

    except Exception as error:

        raise translate_execution_error(
            error
        ) from error

    response.headers["Cache-Control"] = (
        "no-store"
    )

    return execution


# ============================================================
# Request execution cancellation
# ============================================================

@router.post(
    "/{execution_id}/cancel",
    response_model=JobExecution,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        200: {
            "model": JobExecution,
            "description": "Execution already terminal",
        },
    },
)
def cancel_execution_endpoint(
    execution_id: UUID,
    response: Response,
    manager: ExecutionManagerDependency,
) -> JobExecution:

    try:

        execution = manager.cancel_execution(
            execution_id
        )

    except Exception as error:

        raise translate_execution_error(
            error
        ) from error

    response.headers["Cache-Control"] = (
        "no-store"
    )

    response.headers["Location"] = (
        f"/api/executions/"
        f"{execution.execution_id}"
    )

    if execution.is_terminal:

        response.status_code = (
            status.HTTP_200_OK
        )

    return execution


# ============================================================
# Retrieve persisted execution logs
# ============================================================

@router.get(
    "/{execution_id}/logs",
    response_class=PlainTextResponse,
)
def get_execution_logs_endpoint(
    execution_id: UUID,
    manager: ExecutionManagerDependency,
) -> PlainTextResponse:

    try:

        execution = manager.get_execution(
            execution_id
        )

        # Logs are exposed only after execution
        # reaches a terminal state.

        if not execution.is_terminal:

            raise execution_http_error(
                409,
                "EXECUTION_LOG_NOT_READY",
                "Execution logs are not yet available.",
            )

        # Failed or cancelled executions may not
        # have generated or persisted a log file.

        if execution.log_file is None:

            raise execution_http_error(
                404,
                "EXECUTION_LOG_NOT_FOUND",
                "No persisted log exists for this execution.",
            )

        log_file = execution.log_file

        # Retrieve the exact persisted S3 object
        # referenced by execution metadata.

        s3_service = S3Service()

        content = s3_service.read_text(
            log_file.key
        )

        # Verify the downloaded log against the
        # committed execution metadata.

        content_bytes = content.encode(
            "utf-8"
        )

        if len(content_bytes) != log_file.size_bytes:

            raise execution_http_error(
                500,
                "EXECUTION_LOG_INTEGRITY_FAILED",
                "Persisted log size does not match "
                "execution metadata.",
            )

        actual_checksum = hashlib.sha256(
            content_bytes
        ).hexdigest()

        if actual_checksum != log_file.checksum:

            raise execution_http_error(
                500,
                "EXECUTION_LOG_INTEGRITY_FAILED",
                "Persisted log checksum does not match "
                "execution metadata.",
            )

    except Exception as error:

        raise translate_execution_error(
            error
        ) from error

    return PlainTextResponse(
        content=content,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ============================================================
# Retrieve committed execution results
# ============================================================

@router.get(
    "/{execution_id}/results",
)
def get_execution_results_endpoint(
    execution_id: UUID,
    response: Response,
    manager: ExecutionManagerDependency,
) -> dict:

    try:

        execution = manager.get_execution(
            execution_id
        )

        # SUCCEEDED is the commit marker for
        # fully persisted execution results.

        if execution.status != ExecutionStatus.SUCCEEDED:

            raise execution_http_error(
                409,
                "EXECUTION_RESULTS_UNAVAILABLE",
                "Results are available only for "
                "successfully completed executions.",
            )

        # Defensive validation of committed metadata.

        if (
            execution.summary is None
            or execution.outputs is None
        ):

            raise execution_http_error(
                500,
                "EXECUTION_RESULTS_INTEGRITY_FAILED",
                "Successful execution metadata does "
                "not contain committed results.",
            )

        result = {
            "execution_id": str(
                execution.execution_id
            ),
            "status": execution.status.value,
            "summary": execution.summary.model_dump(
                mode="json"
            ),
            "outputs": execution.outputs.model_dump(
                mode="json"
            ),
        }

    except Exception as error:

        raise translate_execution_error(
            error
        ) from error

    response.headers["Cache-Control"] = (
        "no-store"
    )

    return result