
from app.models.transformation_artifact import (
    TransformationArtifactCreate,
    TransformationArtifactResult
)

from app.compiler.configuration_resolver import (
    resolve_compilation_context
)

from app.compiler.script_generator import (
    generate_script
)

from app.services.artifact_service import (
    save_artifact
)


def generate_transformation(
    request: TransformationArtifactCreate
) -> TransformationArtifactResult:
    """
    Generate and persist a versioned PySpark artifact
    from an existing MappingConfig revision.

    The workflow consists of:

    1. Resolving the exact MappingConfig revision.
    2. Resolving its SourceConfig and TargetConfig
       references.
    3. Loading the required registry versions.
    4. Compiling the configuration into PySpark code.
    5. Persisting or reusing an immutable artifact
       revision.

    No Spark compute is started by this service.

    Compilation and persistence exceptions propagate
    to the caller for appropriate handling.
    """

    # --------------------------------------------------
    # Resolve compilation context
    # --------------------------------------------------

    context = resolve_compilation_context(
        mapping_id=request.mapping.mapping_id,
        version=request.mapping.version
    )

    # --------------------------------------------------
    # Generate standalone PySpark script
    # --------------------------------------------------

    generated_script = generate_script(
        context
    )

    # --------------------------------------------------
    # Persist or reuse artifact revision
    # --------------------------------------------------

    result = save_artifact(
        mapping=context.mapping_config,
        generated_script=generated_script
    )

    return result
