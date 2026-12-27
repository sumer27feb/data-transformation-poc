
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Path,
    Response,
)

from fastapi.responses import PlainTextResponse

from app.models.transformation_artifact import (
    TransformationArtifact,
)

from app.services.artifact_service import (
    list_artifacts,
    list_artifact_versions,
    get_artifact,
    get_artifact_code,
)

from app.routers.transformation_errors import (
    translate_transformation_error,
)


router = APIRouter(
    prefix="/api/artifacts",
    tags=["Transformation Artifacts"],
)


ArtifactVersion = Annotated[
    int,
    Path(
        ge=1,
        description="Immutable artifact revision",
    ),
]


# ==================================================
# LIST ARTIFACTS
# ==================================================


@router.get(
    "",
    response_model=list[TransformationArtifact],
)
def list_artifacts_endpoint() -> list[
    TransformationArtifact
]:

    try:

        return list_artifacts()

    except Exception as error:

        raise translate_transformation_error(
            error
        ) from error


# ==================================================
# LIST ARTIFACT VERSION HISTORY
# ==================================================


@router.get(
    "/{artifact_id}/versions",
    response_model=list[TransformationArtifact],
)
def list_artifact_versions_endpoint(
    artifact_id: UUID,
) -> list[TransformationArtifact]:

    try:

        return list_artifact_versions(
            artifact_id
        )

    except Exception as error:

        raise translate_transformation_error(
            error
        ) from error


# ==================================================
# GET EXACT ARTIFACT VERSION
# ==================================================


@router.get(
    "/{artifact_id}/{version}",
    response_model=TransformationArtifact,
)
def get_artifact_endpoint(
    artifact_id: UUID,
    version: ArtifactVersion,
) -> TransformationArtifact:

    try:

        return get_artifact(
            artifact_id=artifact_id,
            version=version,
        )

    except Exception as error:

        raise translate_transformation_error(
            error
        ) from error


# ==================================================
# PREVIEW GENERATED PYSPARK CODE
# ==================================================


@router.get(
    "/{artifact_id}/{version}/code",
    response_class=PlainTextResponse,
)
def get_artifact_code_endpoint(
    artifact_id: UUID,
    version: ArtifactVersion,
) -> PlainTextResponse:

    try:

        code = get_artifact_code(
            artifact_id=artifact_id,
            version=version,
        )

    except Exception as error:

        raise translate_transformation_error(
            error
        ) from error

    return PlainTextResponse(
        content=code,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


# ==================================================
# DOWNLOAD GENERATED PYSPARK FILE
# ==================================================


@router.get(
    "/{artifact_id}/{version}/download",
    response_class=Response,
    responses={
        200: {
            "description": (
                "Generated PySpark Python file"
            ),
            "content": {
                "application/octet-stream": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    },
                },
            },
        },
    },
)
def download_artifact_endpoint(
    artifact_id: UUID,
    version: ArtifactVersion,
) -> Response:

    try:

        code = get_artifact_code(
            artifact_id=artifact_id,
            version=version,
        )

    except Exception as error:

        raise translate_transformation_error(
            error
        ) from error

    filename = (
        f"transformation_"
        f"{artifact_id}_v{version}.py"
    )

    return Response(
        content=code.encode("utf-8"),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename}"'
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
