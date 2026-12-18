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

from app.models.target_config import (
    TargetConfig,
    TargetConfigCreate,
    TargetConfigVersionCreate,
    TargetConfigSummary, TargetSchemaDraft, TargetTemplate
)

from app.services.target_templates import list_templates
from app.services.target_config_service import (
    create_target_config,
    list_target_configs,
    get_target_config,
    list_target_config_versions,
    create_target_config_version,
    TargetConfigNotFound,
    TargetConfigConflict,
    TargetConfigStorageError
)


router = APIRouter(
    prefix="/api/target-configs",
    tags=["Target Configurations"]
)


# --------------------------------------------------
# API request and response models
# --------------------------------------------------

class TargetConfigListResponse(BaseModel):

    count: int

    configs: list[TargetConfigSummary]


class TargetConfigVersionsResponse(BaseModel):

    target_id: UUID

    latest_version: int

    count: int

    versions: list[TargetConfigSummary]


# --------------------------------------------------
# Centralized error handling
# --------------------------------------------------

SERVICE_ERRORS = (
    TargetConfigNotFound,
    TargetConfigConflict,
    TargetConfigStorageError,
    ClientError,
    BotoCoreError,
    ValueError
)


def _handle_error(e: Exception) -> HTTPException:

    if isinstance(e, TargetConfigNotFound):

        return HTTPException(
            status_code=404,
            detail=str(e)
        )

    if isinstance(e, TargetConfigConflict):

        return HTTPException(
            status_code=409,
            detail=str(e)
        )

    if isinstance(e, TargetConfigStorageError):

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


# Validate an imported schema or a manually edited draft without persisting it.
@router.post("/validate", response_model=TargetSchemaDraft)
def validate_target_schema(request: TargetSchemaDraft):
    return request


@router.get("/templates", response_model=list[TargetTemplate])
def get_templates():
    return list_templates()


@router.get("/templates/{template_id}", response_model=TargetTemplate)
def get_template(template_id: str):
    for template in list_templates():
        if template.template_id == template_id:
            return template
    raise HTTPException(status_code=404, detail="Target template not found")


# --------------------------------------------------
# Create TargetConfig
# --------------------------------------------------

@router.post(
    "",
    response_model=TargetConfig,
    status_code=status.HTTP_201_CREATED
)
def save_target_config(
    request: TargetConfigCreate
):

    try:

        return create_target_config(request)

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# List saved TargetConfigs
# --------------------------------------------------

@router.get(
    "",
    response_model=TargetConfigListResponse
)
def get_saved_target_configs():

    try:

        configs = list_target_configs()

        return TargetConfigListResponse(
            count=len(configs),
            configs=configs
        )

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# Retrieve TargetConfig
# --------------------------------------------------

@router.get(
    "/{target_id}",
    response_model=TargetConfig
)
def load_target_config(
    target_id: UUID,
    version: int | None = Query(
        default=None,
        ge=1
    )
):

    try:

        return get_target_config(
            target_id=target_id,
            version=version
        )

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e


# --------------------------------------------------
# List version history
# --------------------------------------------------

@router.get(
    "/{target_id}/versions",
    response_model=TargetConfigVersionsResponse
)
def get_target_config_history(
    target_id: UUID
):

    try:

        versions = list_target_config_versions(
            target_id
        )

        return TargetConfigVersionsResponse(
            target_id=target_id,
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
    "/{target_id}/versions",
    response_model=TargetConfig,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": TargetConfig,
            "description": "No configuration changes"
        }
    }
)
def save_target_config_version(
    target_id: UUID,
    request: TargetConfigVersionCreate,
    response: Response
):

    try:

        config, created = create_target_config_version(
            target_id=target_id,
            request=request
        )

        if not created:
            response.status_code = status.HTTP_200_OK

        return config

    except SERVICE_ERRORS as e:
        raise _handle_error(e) from e
