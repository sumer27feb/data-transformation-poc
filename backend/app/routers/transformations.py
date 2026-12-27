
from fastapi import (
    APIRouter,
    Response,
    status,
)

from app.models.transformation_artifact import (
    TransformationArtifactCreate,
    TransformationArtifactResult,
)

from app.services.transformation_service import (
    generate_transformation,
)

from app.routers.transformation_errors import (
    translate_transformation_error,
)


router = APIRouter(
    prefix="/api/transformations",
    tags=["Transformations"],
)


# ==================================================
# GENERATE TRANSFORMATION ARTIFACT
# ==================================================


@router.post(
    "/generate",
    response_model=TransformationArtifactResult,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": TransformationArtifactResult,
            "description": (
                "Existing artifact revision reused"
            ),
        },
        404: {
            "description": (
                "Referenced configuration not found"
            ),
        },
        409: {
            "description": "Artifact version conflict",
        },
        422: {
            "description": (
                "Request or compilation validation failed"
            ),
        },
        500: {
            "description": "Internal or storage error",
        },
        503: {
            "description": "Storage service unavailable",
        },
    },
)
def generate_transformation_endpoint(
    request: TransformationArtifactCreate,
    response: Response,
) -> TransformationArtifactResult:

    try:

        result = generate_transformation(request)

    except Exception as error:

        raise translate_transformation_error(
            error
        ) from error

    if result.created:

        response.status_code = (
            status.HTTP_201_CREATED
        )

    else:

        response.status_code = (
            status.HTTP_200_OK
        )

    response.headers["Location"] = (
        f"/api/artifacts/"
        f"{result.artifact.artifact_id}/"
        f"{result.artifact.version}"
    )

    return result
