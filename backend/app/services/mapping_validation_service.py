
import json

from copy import deepcopy
from pathlib import Path
from functools import lru_cache

from jsonschema import Draft202012Validator

from app.models.mapping_config import (
    MappingConfigCreate,
    SourceBinding,
    NodeBinding,
    LiteralBinding
)

from app.services.source_config_service import (
    get_source_config
)

from app.services.target_config_service import (
    get_target_config
)


REGISTRY_DIR = (
    Path(__file__).resolve().parents[1]
    / "registry"
)


class MappingValidationError(ValueError):
    pass


# --------------------------------------------------
# Registry loading
# --------------------------------------------------

@lru_cache(maxsize=1)
def load_registries():

    with open(
        REGISTRY_DIR / "data_type_registry.json",
        encoding="utf-8"
    ) as file:

        data_types = json.load(file)

    with open(
        REGISTRY_DIR / "transformation_registry.json",
        encoding="utf-8"
    ) as file:

        transformations = json.load(file)

    return data_types, transformations


# --------------------------------------------------
# Schema pointer utilities
# --------------------------------------------------

def escape_pointer(value: str) -> str:

    return value.replace("~", "~0").replace("/", "~1")


def child_pointer(
    parent: str,
    name: str
) -> str:

    return (
        f"{parent}/properties/"
        f"{escape_pointer(name)}"
    )


def resolve_field(
    schema: dict,
    pointer: str
):

    if not pointer.startswith("#/properties/"):

        raise MappingValidationError(
            f"Invalid field pointer: {pointer}"
        )

    parts = pointer[2:].split("/")

    if len(parts) % 2 != 0:

        raise MappingValidationError(
            f"Unsupported field pointer: {pointer}"
        )

    current = schema

    for index in range(0, len(parts), 2):

        if parts[index] != "properties":

            raise MappingValidationError(
                f"Unsupported field scope: {pointer}"
            )

        encoded = parts[index + 1]

        name = (
            encoded.replace("~1", "/")
            .replace("~0", "~")
        )

        if escape_pointer(name) != encoded:

            raise MappingValidationError(
                f"Invalid pointer encoding: {pointer}"
            )

        if not isinstance(current, dict):

            raise MappingValidationError(
                f"Invalid field scope: {pointer}"
            )

        properties = current.get("properties", {})

        if name not in properties:

            raise MappingValidationError(
                f"Field does not exist: {pointer}"
            )

        current = properties[name]

    return current


# --------------------------------------------------
# Parameter validation
# --------------------------------------------------

def materialize_defaults(
    schema: dict,
    value,
    definitions: dict
):

    reference = schema.get("$ref")

    if reference and reference.startswith("#/$defs/"):

        name = reference.split("/")[-1]

        schema = definitions[name]

    if isinstance(value, dict):

        for key, definition in schema.get(
            "properties", {}
        ).items():

            if (
                key not in value
                and "default" in definition
            ):

                value[key] = deepcopy(
                    definition["default"]
                )

            if key in value:

                materialize_defaults(
                    definition,
                    value[key],
                    definitions
                )

    elif isinstance(value, list):

        items = schema.get("items")

        if isinstance(items, dict):

            for item in value:

                materialize_defaults(
                    items,
                    item,
                    definitions
                )

    return value


def validate_json_value(
    value,
    schema: dict,
    registry: dict,
    context: str
):

    definitions = registry.get("$defs", {})

    materialize_defaults(
        schema,
        value,
        definitions
    )

    validation_schema = {
        **schema,
        "$defs": definitions
    }

    validator = Draft202012Validator(
        validation_schema
    )

    errors = list(
        validator.iter_errors(value)
    )

    if errors:

        raise MappingValidationError(
            f"{context}: {errors[0].message}"
        )


# --------------------------------------------------
# Required target coverage
# --------------------------------------------------

def validate_target_coverage(
    schema: dict,
    mapped_targets: set[str]
):

    missing = []

    def visit(
        current,
        pointer: str
    ):

        # A whole-object mapping covers its descendants.
        # Actual object compatibility is validated later.

        if pointer in mapped_targets:
            return

        if not isinstance(current, dict):

            missing.append(pointer)
            return

        # Do not silently accept unsupported alternatives.

        if any(
            key in current
            for key in (
                "$ref",
                "allOf",
                "anyOf",
                "oneOf",
                "if",
                "dependentRequired",
                "dependentSchemas"
            )
        ):

            raise MappingValidationError(
                "Unsupported target coverage scope: "
                f"{pointer}"
            )

        properties = current.get(
            "properties", {}
        )

        required = set(
            current.get("required", [])
        )

        for name in required:

            child = child_pointer(
                pointer,
                name
            )

            if child in mapped_targets:
                continue

            child_schema = properties.get(name)

            descendants_mapped = any(
                target.startswith(child + "/")
                for target in mapped_targets
            )

            if (
                isinstance(child_schema, dict)
                and "properties" in child_schema
                and descendants_mapped
            ):

                visit(
                    child_schema,
                    child
                )

            else:

                missing.append(child)

        # If an optional object is populated, its own
        # required properties must also be satisfied.

        for name, child_schema in properties.items():

            if name in required:
                continue

            child = child_pointer(
                pointer,
                name
            )

            descendants_mapped = any(
                target.startswith(child + "/")
                for target in mapped_targets
            )

            if descendants_mapped:

                visit(
                    child_schema,
                    child
                )

    visit(schema, "#")

    if missing:

        raise MappingValidationError(
            "Required target fields are unmapped: "
            + ", ".join(sorted(set(missing)))
        )


# --------------------------------------------------
# Transformation-specific structural constraints
# --------------------------------------------------

def validate_node_constraints(
    node,
    definition: dict
):

    for constraint in definition.get(
        "constraints", []
    ):

        rule = constraint.get("rule")

        if rule == "unique_binding_names":

            bindings = node.bindings.get(
                constraint["input"],
                []
            )

            names = [
                binding.metadata.get("field_name")
                for binding in bindings
            ]

            if len(names) != len(set(names)):

                raise MappingValidationError(
                    f"{node.id}: duplicate object field names"
                )

        elif rule == "equal_occurrences":

            counts = [
                len(node.bindings.get(port, []))
                for port in constraint["inputs"]
            ]

            if len(set(counts)) > 1:

                raise MappingValidationError(
                    f"{node.id}: input counts must match"
                )

        elif rule == "parameter_type_in":

            descriptor = node.parameters.get(
                constraint["parameter"]
            )

            if (
                not isinstance(descriptor, dict)
                or descriptor.get("type")
                not in constraint["types"]
            ):

                raise MappingValidationError(
                    f"{node.id}: invalid parameter type"
                )


# --------------------------------------------------
# Main MappingConfig validation
# --------------------------------------------------

def validate_mapping_config(
    request: MappingConfigCreate
) -> MappingConfigCreate:

    request = request.model_copy(deep=True)

    data_types, registry = load_registries()

    if (
        request.data_type_registry_version
        != data_types["metadata"]["version"]
    ):

        raise MappingValidationError(
            "Unsupported data type registry version"
        )

    if (
        request.transformation_registry_version
        != registry["metadata"]["version"]
    ):

        raise MappingValidationError(
            "Unsupported transformation registry version"
        )

    if (
        registry["metadata"]["data_type_registry_version"]
        != data_types["metadata"]["version"]
    ):

        raise MappingValidationError(
            "Registry versions are incompatible"
        )

    source = get_source_config(
        request.source.source_id,
        request.source.version
    )

    target = get_target_config(
        request.target.target_id,
        request.target.version
    )

    source_schema = source.schema_
    target_schema = target.schema_

    definitions = {
        (item["id"], item["version"]): item
        for item in registry["transformations"]
        if item["enabled"]
    }

    seen_nodes = set()
    consumed_nodes = set()
    mapped_targets = set()

    for node in request.nodes:

        if node.id in seen_nodes:

            raise MappingValidationError(
                f"Duplicate node ID: {node.id}"
            )

        definition = definitions.get(
            (node.operation, node.version)
        )

        if definition is None:

            raise MappingValidationError(
                "Unknown or disabled transformation: "
                f"{node.operation}@{node.version}"
            )

        ports = {
            port["id"]: port
            for port in definition["inputs"]
        }

        unknown_ports = (
            set(node.bindings) - set(ports)
        )

        if unknown_ports:

            raise MappingValidationError(
                f"{node.id}: unknown input ports "
                f"{sorted(unknown_ports)}"
            )

        for port_id, port in ports.items():

            bindings = node.bindings.get(
                port_id,
                []
            )

            count = len(bindings)

            minimum = port["min_occurrences"]
            maximum = port["max_occurrences"]

            if (
                count < minimum
                or (
                    maximum is not None
                    and count > maximum
                )
            ):

                raise MappingValidationError(
                    f"{node.id}: invalid input count "
                    f"for port {port_id}"
                )

            for binding in bindings:

                if isinstance(binding, SourceBinding):

                    resolve_field(
                        source_schema,
                        binding.ref
                    )

                elif isinstance(binding, NodeBinding):

                    if binding.ref not in seen_nodes:

                        raise MappingValidationError(
                            f"{node.id}: node reference "
                            "must point to an earlier node"
                        )

                    consumed_nodes.add(binding.ref)

                elif isinstance(binding, LiteralBinding):

                    if not port.get(
                        "allow_literal", False
                    ):

                        raise MappingValidationError(
                            f"{node.id}: literals are not "
                            f"allowed for port {port_id}"
                        )

                metadata_schema = port.get(
                    "binding_metadata"
                )

                if metadata_schema is not None:

                    validate_json_value(
                        binding.metadata,
                        metadata_schema,
                        registry,
                        f"{node.id}.{port_id}.metadata"
                    )

                elif binding.metadata:

                    raise MappingValidationError(
                        f"{node.id}: unexpected binding metadata"
                    )

        validate_json_value(
            node.parameters,
            definition["parameters"],
            registry,
            f"{node.id}.parameters"
        )

        behavior = definition["behavior"]

        if node.null_policy not in behavior[
            "supported_null_policies"
        ]:

            raise MappingValidationError(
                f"{node.id}: unsupported null policy"
            )

        if node.error_policy not in behavior[
            "supported_error_policies"
        ]:

            raise MappingValidationError(
                f"{node.id}: unsupported error policy"
            )

        validate_node_constraints(
            node,
            definition
        )

        if node.target is not None:

            resolve_field(
                target_schema,
                node.target
            )

            for existing in mapped_targets:

                if (
                    existing == node.target
                    or existing.startswith(
                        node.target + "/"
                    )
                    or node.target.startswith(
                        existing + "/"
                    )
                ):

                    raise MappingValidationError(
                        "Conflicting target assignments: "
                        f"{existing}, {node.target}"
                    )

            mapped_targets.add(node.target)

        seen_nodes.add(node.id)

    if not mapped_targets:

        raise MappingValidationError(
            "At least one target mapping is required"
        )

    for node in request.nodes:

        if (
            node.target is None
            and node.id not in consumed_nodes
        ):

            raise MappingValidationError(
                f"Unused intermediate node: {node.id}"
            )

    validate_target_coverage(
        target_schema,
        mapped_targets
    )

    return request
