
from fastapi import APIRouter, Query, HTTPException
from botocore.exceptions import ClientError

from app.services.s3_service import S3Service


router = APIRouter(
    prefix="/api/sources",
    tags=["Sources"]
)


@router.get("")
def list_sources():
    s3_service = S3Service()

    files = s3_service.list_source_files()

    return {
        "count": len(files),
        "files": files
    }


@router.get("/preview")
def preview_source(
    key: str,
    limit: int = Query(default=5, ge=1, le=100)
):
    try:
        service = S3Service()
        records = service.preview_source(key, limit)

        return {
            "key": key,
            "count": len(records),
            "records": records
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except ClientError as e:
        code = e.response["Error"]["Code"]

        if code == "NoSuchKey":
            raise HTTPException(404, "Source file not found")

        if code == "AccessDenied":
            raise HTTPException(403, "Source access denied")

        raise HTTPException(502, "S3 request failed")
