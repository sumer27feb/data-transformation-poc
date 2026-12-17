"""Run from backend/: python test_schema_inference.py"""

import json

from app.services.schema_inference import infer_schema


# Hardcoded sample records: flat fields, nested objects, arrays,
# optional properties, nulls, and mixed observed types.
RECORDS = [
    {
        "patient_id": "P001",
        "age": 32,
        "active": True,
        "address": {"city": "Boston", "zip_code": "02101"},
        "allergies": ["Peanuts", "Dust"],
        "encounters": [
            {
                "encounter_id": "E001",
                "diagnoses": [{"code": "I10", "description": "Hypertension"}],
            }
        ],
    },
    {
        "patient_id": "P002",
        "age": None,
        "active": False,
        "address": {"city": "Chicago"},
        "allergies": [],
        "encounters": [
            {
                "encounter_id": "E002",
                "diagnoses": [{"code": "J45"}],
            }
        ],
        "email": "patient@example.com",
    },
    {
        "patient_id": "P003",
        "age": "unknown",
        "active": True,
        "address": {"city": "Seattle", "zip_code": "98101"},
        "allergies": ["Pollen"],
        "encounters": [],
    },
]


def main():
    print("INPUT RECORDS:")
    print(json.dumps(RECORDS, indent=2))

    single = infer_schema(RECORDS[:1])
    merged = infer_schema(RECORDS)

    print("\nSCHEMA FROM ONE RECORD:")
    print(json.dumps(single, indent=2))
    print("\nSCHEMA FROM ALL THREE RECORDS:")
    print(json.dumps(merged, indent=2))

    # Check structure without depending on property or type ordering.
    assert single["type"] == "object"
    assert single["properties"]["age"]["type"] == "integer"
    assert "email" not in single["properties"]
    assert "zip_code" in single["properties"]["address"]["required"]

    assert merged["type"] == "object"
    props = merged["properties"]
    assert props["patient_id"]["type"] == "string"
    assert props["active"]["type"] == "boolean"
    assert set(props["age"]["type"]) == {"integer", "null", "string"}
    assert props["email"]["type"] == "string"
    assert "email" not in merged["required"]
    assert "patient_id" in merged["required"]
    assert props["address"]["type"] == "object"
    assert set(props["address"]["required"]) == {"city"}
    assert props["address"]["properties"]["zip_code"]["type"] == "string"
    assert props["allergies"]["type"] == "array"
    assert props["allergies"]["items"]["type"] == "string"
    assert props["encounters"]["type"] == "array"
    encounter = props["encounters"]["items"]
    assert encounter["type"] == "object"
    diagnosis = encounter["properties"]["diagnoses"]["items"]
    assert diagnosis["type"] == "object"
    assert diagnosis["properties"]["code"]["type"] == "string"
    assert set(diagnosis["required"]) == {"code"}

    print("\nSUCCESS: All schema inference checks passed.")


if __name__ == "__main__":
    main()
