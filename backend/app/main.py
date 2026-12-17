from fastapi import FastAPI, Query, HTTPException
from botocore.exceptions import ClientError
from app.services.s3_service import S3Service

app = FastAPI(
    title="Data Transformation POC",
    version="0.1.0"
)


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.get("/api/sources")
def list_sources():
    s3_service = S3Service()

    files = s3_service.list_source_files()

    return {
        "count": len(files),
        "files": files
    }


@app.get("/api/sources/preview")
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

#.venv\Scripts\activate.bat
#python -m uvicorn app.main:app --reload