
from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Response,
    status
)

from pydantic import BaseModel

from botocore.exceptions import (
    ClientError,
    BotoCoreError
)

from app.models.mapping_config import (
    MappingConfig,
    MappingConfigCreate,
    MappingConfigVersionCreate,
    MappingConfigSummary
)

from app.services.mapping_config_service import (
    create_mapping_config,
    list_mapping_configs,
    get_mapping_config,
    list_mapping_config_versions,
    create_mapping_config_version,
    MappingConfigNotFound,
    MappingConfigConflict,
    MappingConfigStorageError
)

from app.services.mapping_validation_service import (
    MappingValidationError
)

from app.services.source_config_service import (
    SourceConfigNotFound,
    SourceConfigStorageError
)

from app.services.target_config_service import (
    TargetConfigNotFound,
    TargetConfigStorageError
)


router = APIRouter(
    prefix="/api/mapping-configs",
    tags=["Mapping Configurations"]
)


# --------------------------------------------------
# API response models
# --------------------------------------------------

class MappingConfigListResponse(BaseModel):

    count: int

    configs: list[MappingConfigSummary]


class MappingConfigVersionsResponse(BaseModel):

    mapping_id: UUID

    latest_version: int

    count: int

    versions: list[MappingConfigSummary]


# --------------------------------------------------
# Centralized error handling
# --------------------------------------------------

SERVICE_ERRORS = (
    MappingConfigNotFound,
    MappingConfigConflict,
    MappingConfigStorageError,
    MappingValidationError,
    SourceConfigNotFound,
    SourceConfigStorageError,
    TargetConfigNotFound,
    TargetConfigStorageError,
    ClientError,
    BotoCoreError,
    ValueError
)


def _handle_error(e: Exception) -> HTTPException:

    if isinstance(
        e,
        (
            MappingConfigNotFound,
            SourceConfigNotFound,
            TargetConfigNotFound
        )
    ):

        return HTTPException(
            status_code=404,
            detail=str(e)
        )

    if isinstance(e, MappingConfigConflict):

        return HTTPException(
            status_code=409,
            detail=str(e)
        )

    if isinstance(
        e,
        (
            MappingConfigStorageError,
            SourceConfigStorageError,
            TargetConfigStorageError
        )
    ):

        return HTTPException(
            status_code=502,
            detail=str(e)
        )

    if isinstance(e, MappingValidationError):

        return HTTPException(
            status_code=422,
            detail=str(e)
        )

    if isinstance(e, ClientError):

        code = e.response["Error"]["Code"]

        if code in (
            "NoSuchKey",
            "404",
            "NotFound"
        ):

            return HTTPException(
                status_code=404,
                detail="Requested object not found"
            )

        if code in (
            "AccessDenied",
            "403"
        ):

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
# Create MappingConfig
# --------------------------------------------------

@router.post(
    "",
    response_model=MappingConfig,
    status_code=status.HTTP_201_CREATED
)
def save_mapping_config(
    request: MappingConfigCreate
):

    try:

        return create_mapping_config(
            request
        )

    except SERVICE_ERRORS as e:

        raise _handle_error(e) from e


# --------------------------------------------------
# List saved MappingConfigs
# --------------------------------------------------

@router.get(
    "",
    response_model=MappingConfigListResponse
)
def get_saved_mapping_configs():

    try:

        configs = list_mapping_configs()

        return MappingConfigListResponse(
            count=len(configs),
            configs=configs
        )

    except SERVICE_ERRORS as e:

        raise _handle_error(e) from e


# --------------------------------------------------
# Retrieve MappingConfig
# --------------------------------------------------

@router.get(
    "/{mapping_id}",
    response_model=MappingConfig
)
def load_mapping_config(
    mapping_id: UUID,
    version: int | None = Query(
        default=None,
        ge=1
    )
):

    try:

        return get_mapping_config(
            mapping_id=mapping_id,
            version=version
        )

    except SERVICE_ERRORS as e:

        raise _handle_error(e) from e


# --------------------------------------------------
# List version history
# --------------------------------------------------

@router.get(
    "/{mapping_id}/versions",
    response_model=MappingConfigVersionsResponse
)
def get_mapping_config_history(
    mapping_id: UUID
):

    try:

        versions = list_mapping_config_versions(
            mapping_id
        )

        return MappingConfigVersionsResponse(
            mapping_id=mapping_id,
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
    "/{mapping_id}/versions",
    response_model=MappingConfig,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": MappingConfig,
            "description": "No configuration changes"
        }
    }
)
def save_mapping_config_version(
    mapping_id: UUID,
    request: MappingConfigVersionCreate,
    response: Response
):

    try:

        config, created = create_mapping_config_version(
            mapping_id=mapping_id,
            request=request
        )

        if not created:

            response.status_code = status.HTTP_200_OK

        return config

    except SERVICE_ERRORS as e:

        raise _handle_error(e) from e
