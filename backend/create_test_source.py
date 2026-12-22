
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError


API_URL = "http://127.0.0.1:8000/api/source-configs"


source_config = {
    "name": "Complex Healthcare Source - Compiler Test",
    "description": (
        "Nested healthcare source configuration for "
        "end-to-end PySpark compiler integration testing."
    ),
    "schema": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "patient_id": {
                "type": "string"
            },
            "identity": {
                "type": "object",
                "properties": {
                    "first_name": {
                        "type": "string"
                    },
                    "middle_name": {
                        "type": ["string", "null"]
                    },
                    "last_name": {
                        "type": "string"
                    },
                    "dob": {
                        "type": "string"
                    },
                    "gender_code": {
                        "type": "string"
                    }
                },
                "required": [
                    "first_name",
                    "last_name",
                    "dob",
                    "gender_code"
                ],
                "additionalProperties": False
            },
            "contact": {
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
                    "postal_code": {
                        "type": "string"
                    }
                },
                "required": [
                    "city",
                    "state",
                    "postal_code"
                ],
                "additionalProperties": False
            },
            "clinical": {
                "type": "object",
                "properties": {
                    "weight_kg": {
                        "type": "number"
                    },
                    "height_cm": {
                        "type": "number"
                    },
                    "diagnoses": {
                        "type": "array",
                        "items": {
                            "type": "string"
                        }
                    }
                },
                "required": [
                    "weight_kg",
                    "height_cm",
                    "diagnoses"
                ],
                "additionalProperties": False
            },
            "insurance": {
                "type": "object",
                "properties": {
                    "provider": {
                        "type": "string"
                    },
                    "policy_number": {
                        "type": "string"
                    }
                },
                "required": [
                    "provider",
                    "policy_number"
                ],
                "additionalProperties": False
            },
            "tags": {
                "type": "array",
                "items": {
                    "type": "string"
                }
            },
            "status_code": {
                "type": "string"
            },
            "registration_date": {
                "type": "string"
            }
        },
        "required": [
            "patient_id",
            "identity",
            "address",
            "clinical",
            "tags",
            "status_code",
            "registration_date"
        ],
        "additionalProperties": False
    }
}


request = Request(
    API_URL,
    data=json.dumps(source_config).encode("utf-8"),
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

        source_id = result["source_id"]
        version = result["version"]

        print("\nSourceConfig created successfully.")
        print("Source ID:", source_id)
        print("Version:", version)

        print(
            "S3 Key:",
            f"metadata/source_configs/{source_id}/v{version}.json"
        )

except HTTPError as error:
    print("HTTP Status:", error.code)
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
