
import json
from pathlib import Path

from app.compiler.configuration_resolver import (
    resolve_compilation_context
)

from app.compiler.script_generator import (
    generate_script
)


MAPPING_ID = "376653d9-51f3-4c67-a920-d5825e56ceaa"
MAPPING_VERSION = 1


# Resolve persisted configuration versions
context = resolve_compilation_context(
    MAPPING_ID,
    MAPPING_VERSION
)


# Generate standalone PySpark script
generated = generate_script(context)


# Create local artifact directory
artifact_dir = Path("artifacts")
artifact_dir.mkdir(parents=True, exist_ok=True)


# Persist generated script
artifact_path = artifact_dir / "complex_healthcare_transformation.py"

generated.write(
    artifact_path,
    overwrite=False
)


# Print artifact metadata
print("\nPySpark artifact generated successfully.")

print(
    json.dumps(
        generated.to_dict(include_code=False),
        indent=2,
        default=str
    )
)

print("\nArtifact location:")
print(artifact_path.resolve())
