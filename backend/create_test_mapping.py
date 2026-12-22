
import json
from uuid import UUID, uuid4
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from app.models.mapping_config import MappingConfig
from app.compiler.context import CompilationContext
from app.compiler.script_generator import generate_script
from app.services.source_config_service import get_source_config
from app.services.target_config_service import get_target_config
from app.services.mapping_validation_service import load_registries
from datetime import datetime, timezone


API_URL = "http://127.0.0.1:8000/api/mapping-configs"

SOURCE_ID = "5146e83b-145c-4792-9d77-84ee7bd7f158"
TARGET_ID = "c0691f71-2286-4640-86da-f6fbd52efca9"

SOURCE_VERSION = 1
TARGET_VERSION = 1


# ==================================================
# REGISTRY
# ==================================================

data_types, transformations = load_registries()

operations = {
    operation["id"]: operation
    for operation in transformations["transformations"]
}

nodes = []


# ==================================================
# MAPPING CONSTRUCTION HELPERS
# ==================================================

def pointer(path):
    return "#" + "".join(
        "/properties/" + part.replace("~", "~0").replace("/", "~1")
        for part in path.split(".")
    )


def src(path):
    return {
        "kind": "source",
        "ref": pointer(path)
    }


def lit(value):
    return {
        "kind": "literal",
        "value": value
    }


def field(binding, name):
    return {
        **binding,
        "metadata": {
            "field_name": name
        }
    }


def add(operation, bindings=None, parameters=None, target=None,
        error_policy=None):

    definition = operations[operation]
    behavior = definition["behavior"]

    normalized = {}

    for port, value in (bindings or {}).items():
        normalized[port] = (
            value if isinstance(value, list) else [value]
        )

    node_id = str(uuid4())

    node = {
        "id": node_id,
        "operation": operation,
        "version": definition["version"],
        "bindings": normalized,
        "parameters": parameters or {},
        "null_policy": behavior["default_null_policy"],
        "error_policy": (
            error_policy or behavior["default_error_policy"]
        ),
        "target": pointer(target) if target else None
    }

    nodes.append(node)

    return {
        "kind": "node",
        "ref": node_id
    }


def unary(operation, value, target=None, parameters=None):
    return add(
        operation,
        {"value": value},
        parameters=parameters,
        target=target
    )


def binary(operation, left, right, target=None):
    return add(
        operation,
        {
            "left": left,
            "right": right
        },
        target=target
    )


def choose(condition, true_value, false_value, target=None):
    return add(
        "logical.if_else",
        {
            "condition": condition,
            "true_value": true_value,
            "false_value": false_value
        },
        target=target
    )


# ==================================================
# 1. RESOURCE TYPE
# ==================================================

add(
    "basic.constant",
    parameters={
        "value": "Patient",
        "value_type": {
            "type": "string"
        }
    },
    target="resourceType"
)


# ==================================================
# 2. PATIENT IDENTIFIER
# ==================================================

patient_id_trimmed = unary(
    "string.trim",
    src("patient_id")
)

patient_id = unary(
    "string.upper",
    patient_id_trimmed,
    target="id"
)


# ==================================================
# 3. ACTIVE STATUS
# ==================================================

status = unary(
    "string.upper",
    src("status_code")
)

binary(
    "logical.eq",
    status,
    lit("ACTIVE"),
    target="active"
)


# ==================================================
# 4. PATIENT NAME
# ==================================================

first_trimmed = unary(
    "string.trim",
    src("identity.first_name")
)

first_name = unary(
    "string.title",
    first_trimmed
)

middle_trimmed = unary(
    "string.trim",
    src("identity.middle_name")
)

middle_name = unary(
    "string.title",
    middle_trimmed
)

last_trimmed = unary(
    "string.trim",
    src("identity.last_name")
)

last_name = unary(
    "string.title",
    last_trimmed,
    target="name.family"
)

add(
    "string.concat",
    {
        "values": [
            first_name,
            middle_name,
            last_name
        ]
    },
    parameters={
        "delimiter": " "
    },
    target="name.fullName"
)

given_names = add(
    "array.construct",
    {
        "values": [
            first_name,
            middle_name
        ]
    }
)

unary(
    "array.distinct",
    given_names,
    target="name.given"
)


# ==================================================
# 5. DATE OF BIRTH
# ==================================================

unary(
    "datetime.parse_date",
    src("identity.dob"),
    parameters={
        "format": "dd/MM/yyyy"
    },
    target="birthDate"
)


# ==================================================
# 6. GENDER NORMALIZATION
# ==================================================

gender_code = unary(
    "string.upper",
    src("identity.gender_code")
)

unary(
    "logical.value_map",
    gender_code,
    parameters={
        "entries": [
            {"key": "M", "value": "male"},
            {"key": "F", "value": "female"},
            {"key": "O", "value": "other"}
        ],
        "output_type": {
            "type": "string"
        },
        "fallback": "unknown"
    },
    target="gender"
)


# ==================================================
# 7. CONTACT INFORMATION
# ==================================================

email_trimmed = unary(
    "string.trim",
    src("contact.email")
)

unary(
    "string.lower",
    email_trimmed,
    target="telecom.email"
)

phone_cleaned = unary(
    "string.regex_replace",
    src("contact.phone"),
    parameters={
        "pattern": r"[^0-9]",
        "replacement": ""
    }
)

phone_empty = binary(
    "logical.eq",
    phone_cleaned,
    lit("")
)

choose(
    phone_empty,
    lit(None),
    phone_cleaned,
    target="telecom.phone"
)


# ==================================================
# 8. ADDRESS NORMALIZATION
# ==================================================

city_trimmed = unary(
    "string.trim",
    src("address.city")
)

unary(
    "string.title",
    city_trimmed,
    target="address.city"
)

state_trimmed = unary(
    "string.trim",
    src("address.state")
)

unary(
    "string.upper",
    state_trimmed,
    target="address.state"
)

postal_trimmed = unary(
    "string.trim",
    src("address.postal_code")
)

unary(
    "string.lpad",
    postal_trimmed,
    parameters={
        "length": 6,
        "pad": "0"
    },
    target="address.postalCode"
)


# ==================================================
# 9. BMI CALCULATION
# ==================================================

height_m = binary(
    "numeric.divide",
    src("clinical.height_cm"),
    lit(100.0)
)

height_squared = binary(
    "numeric.power",
    height_m,
    lit(2.0)
)

raw_bmi = binary(
    "numeric.divide",
    src("clinical.weight_kg"),
    height_squared
)

bmi = unary(
    "numeric.round",
    raw_bmi,
    parameters={
        "scale": 2
    },
    target="clinical.bmi"
)


# ==================================================
# 10. BMI CLASSIFICATION
# ==================================================

bmi_missing = unary(
    "logical.is_null",
    bmi
)

underweight = binary(
    "logical.lt",
    bmi,
    lit(18.5)
)

normal_weight = binary(
    "logical.lt",
    bmi,
    lit(25.0)
)

overweight = binary(
    "logical.lt",
    bmi,
    lit(30.0)
)

category_high = choose(
    overweight,
    lit("overweight"),
    lit("obese")
)

category_normal = choose(
    normal_weight,
    lit("normal"),
    category_high
)

category_low = choose(
    underweight,
    lit("underweight"),
    category_normal
)

choose(
    bmi_missing,
    lit("unknown"),
    category_low,
    target="clinical.bmiCategory"
)


# ==================================================
# 11. DIAGNOSIS ARRAY
# ==================================================

unique_diagnoses = unary(
    "array.distinct",
    src("clinical.diagnoses")
)

unary(
    "array.sort",
    unique_diagnoses,
    target="clinical.diagnoses"
)


# ==================================================
# 12. STRUCTURAL TRANSFORMATIONS
# ==================================================

patient_identifier = add(
    "structural.object",
    {
        "fields": [
            field(lit("patient"), "system"),
            field(patient_id, "value")
        ]
    }
)

policy_number = add(
    "basic.default",
    {
        "value": src("insurance.policy_number"),
        "fallback": lit("UNAVAILABLE")
    }
)

policy_trimmed = unary(
    "string.trim",
    policy_number
)

insurance_identifier = add(
    "structural.object",
    {
        "fields": [
            field(lit("insurance"), "system"),
            field(policy_trimmed, "value")
        ]
    }
)

add(
    "array.construct",
    {
        "values": [
            patient_identifier,
            insurance_identifier
        ]
    },
    target="identifiers"
)


# ==================================================
# 13. TAG ARRAY
# ==================================================

merged_tags = add(
    "array.merge",
    {
        "values": [
            src("tags"),
            lit(["healthcare", "normalized"])
        ]
    }
)

unique_tags = unary(
    "array.distinct",
    merged_tags
)

unary(
    "array.sort",
    unique_tags,
    target="tags"
)


# ==================================================
# 14. TIMESTAMP TRANSFORMATIONS
# ==================================================

unary(
    "datetime.parse_timestamp",
    src("registration_date"),
    parameters={
        "format": "yyyy-MM-dd HH:mm:ss"
    },
    target="meta.registeredAt"
)

add(
    "datetime.current_timestamp",
    target="meta.transformedAt"
)


# ==================================================
# BUILD MAPPING CONFIG
# ==================================================

mapping_config = {
    "name": "Complex Healthcare Mapping - Compiler Test",
    "description": (
        "End-to-end compiler integration test covering "
        "nested targets, transformation chains, shared "
        "dependencies, numeric operations, arrays, "
        "structural transformations and temporal values."
    ),
    "source": {
        "source_id": SOURCE_ID,
        "version": SOURCE_VERSION
    },
    "target": {
        "target_id": TARGET_ID,
        "version": TARGET_VERSION
    },
    "data_type_registry_version": "1.0.0",
    "transformation_registry_version": "1.0.0",
    "nodes": nodes
}


# ==================================================
# SAVE LOCAL REQUEST PAYLOAD
# ==================================================

payload_path = Path("complex_mapping_request.json")

payload_path.write_text(
    json.dumps(mapping_config, indent=2),
    encoding="utf-8"
)

print("Transformation nodes:", len(nodes))

print(
    "Mapped target fields:",
    sum(node["target"] is not None for node in nodes)
)

print(
    "Unique operations:",
    len({node["operation"] for node in nodes})
)

print("Local request payload:", payload_path.resolve())


# ==================================================
# COMPILER PREFLIGHT
# ==================================================

print("\nRunning compiler preflight...")

source_config = get_source_config(
    UUID(SOURCE_ID),
    SOURCE_VERSION
)

target_config = get_target_config(
    UUID(TARGET_ID),
    TARGET_VERSION
)

now = datetime.now(timezone.utc)

draft_mapping = MappingConfig.model_validate({
    **mapping_config,
    "mapping_id": str(uuid4()),
    "version": 1,
    "parent_version": None,
    "change_note": "",
    "created_at": now,
    "updated_at": now
})

context = CompilationContext(
    source_config=source_config,
    target_config=target_config,
    mapping_config=draft_mapping,
    data_type_registry=data_types,
    transformation_registry=transformations
)

try:
    generated = generate_script(context)

    print("Compiler preflight passed.")
    print("Generated script lines:", generated.line_count)
    print("Validation checks:", generated.validation_check_count)

except Exception as error:
    print("\nCompiler preflight failed.")

    if hasattr(error, "to_dict"):
        print(json.dumps(error.to_dict(), indent=2, default=str))
    else:
        print(str(error))

    print("\nMappingConfig was NOT submitted to S3.")
    raise


# ==================================================
# PERSIST MAPPING THROUGH API
# ==================================================

request = Request(
    API_URL,
    data=json.dumps(mapping_config).encode("utf-8"),
    headers={
        "Content-Type": "application/json"
    },
    method="POST"
)

try:
    with urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))

        print("\nHTTP Status:", response.status)

        mapping_id = result["mapping_id"]
        version = result["version"]

        print("MappingConfig created successfully.")
        print("Mapping ID:", mapping_id)
        print("Version:", version)

        print(
            "S3 Key:",
            f"metadata/mapping_configs/{mapping_id}/v{version}.json"
        )

        Path("complex_mapping_response.json").write_text(
            json.dumps(result, indent=2),
            encoding="utf-8"
        )

except HTTPError as error:
    print("HTTP Status:", error.code)
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
