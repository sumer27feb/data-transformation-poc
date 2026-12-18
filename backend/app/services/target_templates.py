"""Editable starter contracts; not certified industry-standard profiles."""

from app.models.target_config import TargetTemplate

DRAFT = "https://json-schema.org/draft/2020-12/schema"


def list_templates() -> list[TargetTemplate]:
    return [
        TargetTemplate(
            template_id="empty-object",
            name="Blank object",
            description="Start with an empty JSON object and define the output fields.",
            schema={"$schema": DRAFT, "type": "object", "properties": {}},
        ),
        TargetTemplate(
            template_id="patient-summary",
            name="Patient summary",
            description="Illustrative healthcare output contract; not a FHIR profile.",
            schema={
                "$schema": DRAFT,
                "type": "object",
                "properties": {
                    "patientId": {"type": "string", "minLength": 1},
                    "name": {"type": "object", "properties": {
                        "given": {"type": "string"},
                        "family": {"type": "string"}
                    }, "required": ["family"]},
                    "birthDate": {"type": ["string", "null"], "format": "date"},
                    "active": {"type": "boolean", "default": True},
                    "identifiers": {"type": "array", "items": {
                        "type": "object", "properties": {
                            "system": {"type": "string"},
                            "value": {"type": "string", "minLength": 1}
                        }, "required": ["value"]
                    }}
                },
                "required": ["patientId", "name"],
                "additionalProperties": False,
            },
        ),
        TargetTemplate(
            template_id="event-envelope",
            name="Event envelope",
            description="A generic event record with identifiers and payload.",
            schema={
                "$schema": DRAFT, "type": "object",
                "properties": {
                    "eventId": {"type": "string", "format": "uuid"},
                    "eventType": {"type": "string", "minLength": 1},
                    "occurredAt": {"type": "string", "format": "date-time"},
                    "payload": {"type": "object", "properties": {}},
                },
                "required": ["eventId", "eventType", "occurredAt", "payload"],
                "additionalProperties": False,
            },
        ),
    ]
