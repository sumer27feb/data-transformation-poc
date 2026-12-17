from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from botocore.exceptions import ClientError

from app.services.source_config_service import (
    generate_source_schema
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
