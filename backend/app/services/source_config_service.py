from datetime import datetime, timezone
from uuid import uuid4
from typing import Any

from app.services.s3_service import S3Service
from app.services.schema_inference import infer_schema
from app.core.config import S3_SOURCE_CONFIG_PREFIX

from app.models.source_config import (
    SourceConfig,
    SourceConfigCreate
)

def generate_source_schema(
    key: str,
    limit: int = 5
) -> dict[str, Any]:

    s3_service = S3Service()

    records = s3_service.preview_source(key, limit)

    schema = infer_schema(records)

    return schema

def create_source_config(
    request: SourceConfigCreate
) -> SourceConfig:

    source_id = uuid4()

    now = datetime.now(timezone.utc)

    source_config = SourceConfig(
        source_id=source_id,
        name=request.name,
        description=request.description,
        schema=request.schema_,
        version=1,
        created_at=now,
        updated_at=now
    )

    prefix = S3_SOURCE_CONFIG_PREFIX.rstrip("/")

    key = (
        f"{prefix}/"
        f"{source_id}/"
        f"v{source_config.version}.json"
    )

    s3_service = S3Service()

    s3_service.write_json(
        key=key,
        data=source_config.model_dump(
            mode="json",
            by_alias=True
        )
    )

    return source_config