
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError


API_URL = "http://127.0.0.1:8000/api/target-configs"


target_config = {
    "name": "Complex Healthcare Target - Compiler Test",
    "description": (
        "Standardized patient schema for testing chained "
        "transformations, nested objects, arrays, shared "
        "dependencies and runtime validation."
    ),
    "schema": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "resourceType": {
                "type": "string"
            },
            "id": {
                "type": "string",
                "minLength": 1
            },
            "active": {
                "type": "boolean"
            },
            "name": {
                "type": "object",
                "properties": {
                    "fullName": {
                        "type": "string",
                        "minLength": 1
                    },
                    "given": {
                        "type": "array",
                        "items": {
                            "type": ["string", "null"]
                        }
                    },
                    "family": {
                        "type": "string",
                        "minLength": 1
                    }
                },
                "required": [
                    "fullName",
                    "given",
                    "family"
                ],
                "additionalProperties": False
            },
            "birthDate": {
                "type": "string",
                "format": "date"
            },
            "gender": {
                "type": "string"
            },
            "telecom": {
                "type": "object",
                "properties": {
                    "email": {
                        "type": ["string", "null"]
                    },
                    "phone": {
                        "type": ["string", "null"]
                    }
                },
                "additionalProperties": False
            },
            "address": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string"
                    },
                    "state": {
                        "type": "string"
                    },
                    "postalCode": {
                        "type": "string"
                    }
                },
                "required": [
                    "city",
                    "state",
                    "postalCode"
                ],
                "additionalProperties": False
            },
            "clinical": {
                "type": "object",
                "properties": {
                    "bmi": {
                        "type": ["number", "null"]
                    },
                    "bmiCategory": {
                        "type": "string"
                    },
                    "diagnoses": {
                        "type": "array",
                        "items": {
                            "type": "string"
                        }
                    }
                },
                "required": [
                    "bmi",
                    "bmiCategory",
                    "diagnoses"
                ],
                "additionalProperties": False
            },
            "identifiers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "system": {
                            "type": "string"
                        },
                        "value": {
                            "type": "string",
                            "minLength": 1
                        }
                    },
                    "required": [
                        "system",
                        "value"
                    ],
                    "additionalProperties": False
                }
            },
            "tags": {
                "type": "array",
                "items": {
                    "type": "string"
                }
            },
            "meta": {
                "type": "object",
                "properties": {
                    "registeredAt": {
                        "type": "string",
                        "format": "date-time"
                    },
                    "transformedAt": {
                        "type": "string",
                        "format": "date-time"
                    }
                },
                "required": [
                    "registeredAt",
                    "transformedAt"
                ],
                "additionalProperties": False
            }
        },
        "required": [
            "resourceType",
            "id",
            "active",
            "name",
            "birthDate",
            "gender",
            "address",
            "clinical",
            "identifiers",
            "tags",
            "meta"
        ],
        "additionalProperties": False
    }
}


request = Request(
    API_URL,
    data=json.dumps(target_config).encode("utf-8"),
    headers={
        "Content-Type": "application/json"
    },
    method="POST"
)


try:
    with urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))

        print("HTTP Status:", response.status)
        print(json.dumps(result, indent=2))

        target_id = result["target_id"]
        version = result["version"]

        print("\nTargetConfig created successfully.")
        print("Target ID:", target_id)
        print("Version:", version)

        print(
            "S3 Key:",
            f"metadata/target_configs/{target_id}/v{version}.json"
        )

except HTTPError as error:
    print("HTTP Status:", error.code)
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
