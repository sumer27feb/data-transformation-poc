
from typing import Any

from genson import SchemaBuilder


def infer_schema(
    records: list[dict[str, Any]]
) -> dict[str, Any]:

    if not records:
        raise ValueError(
            "At least one JSON record is required"
        )

    builder = SchemaBuilder(
        schema_uri="https://json-schema.org/draft/2020-12/schema"
    )

    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Expected a JSON object")

        builder.add_object(record)

    return builder.to_schema()
