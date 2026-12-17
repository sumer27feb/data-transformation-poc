from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from botocore.exceptions import ClientError, BotoCoreError

from app.models.source_config import (
    SourceConfig,
    SourceConfigCreate
)

from app.services.source_config_service import (
    generate_source_schema,
    create_source_config
)


router = APIRouter(
    prefix="/api/source-configs",
    tags=["Source Configurations"]
)


class SchemaInferenceRequest(BaseModel):
    key: str
    limit: int = Field(default=5, ge=1, le=100)


@router.post("/infer")
def infer_source_schema(request: SchemaInferenceRequest):
    try:
        schema = generate_source_schema(
            key=request.key,
            limit=request.limit
        )

        return {"schema": schema}

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except ClientError as e:
        code = e.response["Error"]["Code"]

        if code == "NoSuchKey":
            raise HTTPException(404, "Source file not found")

        if code == "AccessDenied":
            raise HTTPException(403, "Source access denied")

        raise HTTPException(502, "S3 request failed")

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

    except ValueError as e:

        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

    except ClientError as e:

        code = e.response["Error"]["Code"]

        if code == "AccessDenied":
            raise HTTPException(
                status_code=403,
                detail="SourceConfig write access denied"
            )

        if code in (
            "PreconditionFailed",
            "ConditionalRequestConflict"
        ):
            raise HTTPException(
                status_code=409,
                detail="Storage conflict. Retry creation."
            )

        raise HTTPException(
            status_code=502,
            detail="Failed to persist SourceConfig"
        )

    except BotoCoreError:

        raise HTTPException(
            status_code=502,
            detail="Unable to communicate with S3"
        )
