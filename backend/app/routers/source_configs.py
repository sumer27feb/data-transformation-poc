from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Response,
    status
)

from pydantic import BaseModel, Field

from botocore.exceptions import (
    ClientError,
    BotoCoreError
)

from app.models.source_config import (
    SourceConfig,
    SourceConfigCreate,
    SourceConfigVersionCreate,
    SourceConfigSummary
)

from app.services.source_config_service import (
    generate_source_schema,
    create_source_config,
    list_source_configs,
    get_source_config,
    list_source_config_versions,
    create_source_config_version,
    SourceConfigNotFound,
    SourceConfigConflict,
    SourceConfigStorageError
)


router = APIRouter(
    prefix="/api/source-configs",
    tags=["Source Configurations"]
)


# --------------------------------------------------
# API request and response models
# --------------------------------------------------

class SchemaInferenceRequest(BaseModel):

    key: str

    limit: int = Field(
        default=5,
        ge=1,
        le=100
    )


class SourceConfigListResponse(BaseModel):

    count: int

    configs: list[SourceConfigSummary]


class SourceConfigVersionsResponse(BaseModel):

    source_id: UUID

    latest_version: int

    count: int

    versions: list[SourceConfigSummary]


# --------------------------------------------------
# Centralized error handling
# --------------------------------------------------

SERVICE_ERRORS = (
    SourceConfigNotFound,
    SourceConfigConflict,
    SourceConfigStorageError,
    ClientError,
    BotoCoreError,
    ValueError
)


def _handle_error(e: Exception) -> HTTPException:

    if isinstance(e, SourceConfigNotFound):

        return HTTPException(
            status_code=404,
            detail=str(e)
        )

    if isinstance(e, SourceConfigConflict):

        return HTTPException(
            status_code=409,
            detail=str(e)
        )

    if isinstance(e, SourceConfigStorageError):

        return HTTPException(
            status_code=502,
            detail=str(e)
        )

    if isinstance(e, ClientError):

        code = e.response["Error"]["Code"]

        if code in ("NoSuchKey", "404", "NotFound"):

            return HTTPException(
                status_code=404,
                detail="Requested object not found"
            )

        if code in ("AccessDenied", "403"):

            return HTTPException(
                status_code=403,
                detail="S3 access denied"
            )

        if code in (
            "PreconditionFailed",
            "ConditionalRequestConflict",
            "412",
            "409"
        ):

            return HTTPException(
                status_code=409,
                detail=(
                    "Storage conflict. "
                    "Reload the latest configuration "
                    "before retrying."
                )
            )

        return HTTPException(
            status_code=502,
            detail="S3 request failed"
        )

    if isinstance(e, BotoCoreError):

        return HTTPException(
            status_code=502,
            detail="Unable to communicate with S3"
        )

    if isinstance(e, ValueError):

        return HTTPException(
            status_code=400,
            detail=str(e)
        )

    return HTTPException(
        status_code=500,
        detail="Internal server error"
    )


# --------------------------------------------------
# Infer source schema
# --------------------------------------------------

@router.post("/infer")
def infer_source_schema(
    request: SchemaInferenceRequest
):

    try:

        schema = generate_source_schema(
            key=request.key,
            limit=request.limit
        )

        return {"schema": schema}

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# Create SourceConfig
# --------------------------------------------------

@router.post(
    "",
    response_model=SourceConfig,
    status_code=status.HTTP_201_CREATED
)
def save_source_config(
    request: SourceConfigCreate
):

    try:

        return create_source_config(request)

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# List saved SourceConfigs
# --------------------------------------------------

@router.get(
    "",
    response_model=SourceConfigListResponse
)
def get_saved_source_configs():

    try:

        configs = list_source_configs()

        return SourceConfigListResponse(
            count=len(configs),
            configs=configs
        )

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# Retrieve SourceConfig
# --------------------------------------------------

@router.get(
    "/{source_id}",
    response_model=SourceConfig
)
def load_source_config(
    source_id: UUID,
    version: int | None = Query(
        default=None,
        ge=1
    )
):

    try:

        return get_source_config(
            source_id=source_id,
            version=version
        )

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# List version history
# --------------------------------------------------

@router.get(
    "/{source_id}/versions",
    response_model=SourceConfigVersionsResponse
)
def get_source_config_history(
    source_id: UUID
):

    try:

        versions = list_source_config_versions(
            source_id
        )

        return SourceConfigVersionsResponse(
            source_id=source_id,
            latest_version=versions[0].version,
            count=len(versions),
            versions=versions
        )

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# Create new version
# --------------------------------------------------

@router.post(
    "/{source_id}/versions",
    response_model=SourceConfig,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": SourceConfig,
            "description": "No configuration changes"
        }
    }
)
def save_source_config_version(
    source_id: UUID,
    request: SourceConfigVersionCreate,
    response: Response
):

    try:

        config, created = create_source_config_version(
            source_id=source_id,
            request=request
        )

        if not created:
            response.status_code = status.HTTP_200_OK

        return config

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e