
from typing import Any

from app.services.s3_service import S3Service
from app.services.schema_inference import infer_schema


def generate_source_schema(
    key: str,
    limit: int = 5
) -> dict[str, Any]:

    s3_service = S3Service()

    records = s3_service.preview_source(key, limit)

    schema = infer_schema(records)

    return schema
