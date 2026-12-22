from __future__ import annotations

import json

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.type_system import (
    TypeSystem,
)

from app.compiler.schema_resolver import (
    pointer_to_path,
)

from app.compiler.target_builder import (
    TargetProjection,
    build_target,
)

from app.compiler.expression_renderer import (
    ExpressionRenderer,
    quote_identifier,
)

from app.compiler.runtime_validation_renderer import (
    RenderedValidationPlan,
    render_runtime_validation,
)


# ==================================================
# CONSTANTS
# ==================================================


SCRIPT_GENERATION_STAGE = "script_generation"

TEMP_COLUMN_PREFIX = "__mapping_node_"

DEFAULT_SPARK_SETTINGS = MappingProxyType({
    "spark.sql.ansi.enabled": "true",
    "spark.sql.caseSensitive": "true",
    "spark.sql.session.timeZone": "UTC",
    "spark.sql.legacy.timeParserPolicy": "CORRECTED",
    "spark.sql.mapKeyDedupPolicy": "EXCEPTION",
    "spark.sql.variable.substitute": "false",
    "spark.sql.timestampType": "TIMESTAMP_LTZ",
    "spark.sql.jsonGenerator.ignoreNullFields": "false",
})


# ==================================================
# ERROR HANDLING
# ==================================================


def script_error(
    message: str,
    *,
    node_id: str | None = None,
    field_pointer: str | None = None,
) -> CompilationError:

    return CompilationError(
        message,
        stage=SCRIPT_GENERATION_STAGE,
        node_id=node_id,
        field_pointer=field_pointer,
    )


# ==================================================
# SOURCE SCHEMA GENERATION
# ==================================================


def make_nullable_spark_type(
    data_type: str | dict[str, Any],
) -> str | dict[str, Any]:
    """
    Convert a Spark JSON type definition into a
    physically nullable input schema.

    JSON records can contain missing values even
    when the declared schema marks them required.

    Runtime checks must not rely on Spark assuming
    those values are guaranteed to be non-null.
    """

    if isinstance(data_type, str):
        return data_type

    result = dict(data_type)

    kind = result.get("type")

    if kind == "struct":

        result["fields"] = [
            {
                "name": item["name"],

                "type": make_nullable_spark_type(
                    item["type"]
                ),

                "nullable": True,

                "metadata": dict(
                    item.get("metadata", {})
                ),
            }
            for item in result["fields"]
        ]

    elif kind == "array":

        result["containsNull"] = True

        result["elementType"] = (
            make_nullable_spark_type(
                result["elementType"]
            )
        )

    elif kind == "map":

        result["valueContainsNull"] = True

        result["valueType"] = (
            make_nullable_spark_type(
                result["valueType"]
            )
        )

    return result


class SourceSchemaBuilder:
    """
    Build the physical Spark input schema from
    the source fields used by the compiled plan.

    Supports:

    - Primitive fields
    - Nested object fields
    - Whole object bindings
    - Arrays
    - Maps
    - Escaped field names
    - Overlapping parent/child source bindings

    Temporal source values remain strings until
    explicitly parsed by transformation nodes.
    """

    def __init__(
        self,
        context: CompilationContext,
    ) -> None:

        self.context = context

        self.types = TypeSystem(
            context.data_type_registry
        )

    def build(
        self,
        projection: TargetProjection,
    ) -> dict[str, Any]:

        resolved_types = {}

        for pointer, logical_type in (
            projection.compiled_plan.source_types.items()
        ):

            path = pointer_to_path(pointer)

            if not path:

                raise script_error(
                    "The source root cannot be read "
                    "as a transformation field.",
                    field_pointer=pointer,
                )

            resolved_types[path] = logical_type

        # A mapping can consist entirely of literal
        # values or zero-input transformations.
        #
        # A placeholder input column allows Spark
        # to preserve the input record count.

        if not resolved_types:

            source_properties = (
                self.context.source_schema.get(
                    "properties",
                    {},
                )
            )

            placeholder = "__mapping_input_placeholder"

            while placeholder in source_properties:
                placeholder += "_"

            return {
                "type": "struct",
                "fields": [
                    {
                        "name": placeholder,
                        "type": "string",
                        "nullable": True,
                        "metadata": {},
                    }
                ],
            }

        return self._build_struct(
            prefix=(),
            resolved_types=resolved_types,
        )

    def _build_struct(
        self,
        *,
        prefix: tuple[str, ...],
        resolved_types: Mapping[
            tuple[str, ...],
            Any,
        ],
    ) -> dict[str, Any]:

        child_names = {}

        prefix_length = len(prefix)

        for path in resolved_types:

            if (
                len(path) > prefix_length
                and path[:prefix_length] == prefix
            ):

                child_names[
                    path[prefix_length]
                ] = None

        fields = []

        for name in child_names:

            child_path = prefix + (name,)

            if child_path in resolved_types:

                # A whole-field binding takes
                # precedence over individual child
                # field bindings.

                spark_type = (
                    self.types.to_spark_json(
                        resolved_types[child_path],
                        raw_json=True,
                    )
                )

                spark_type = make_nullable_spark_type(
                    spark_type
                )

            else:

                spark_type = self._build_struct(
                    prefix=child_path,
                    resolved_types=resolved_types,
                )

            fields.append({
                "name": name,
                "type": spark_type,
                "nullable": True,
                "metadata": {},
            })

        return {
            "type": "struct",
            "fields": fields,
        }


# ==================================================
# TEMPORARY COLUMN ALLOCATION
# ==================================================


def allocate_node_columns(
    projection: TargetProjection,
    source_schema: Mapping[str, Any],
) -> dict[str, str]:
    """
    Allocate deterministic Spark column names
    for transformation node outputs.

    Temporary columns must never overwrite
    source or target fields.
    """

    occupied = {
        item["name"]
        for item in source_schema["fields"]
    }

    occupied.update(
        item.name
        for item in projection.root.fields
    )

    columns = {}

    counter = 1

    for node in projection.compiled_plan.nodes:

        while True:

            name = (
                f"{TEMP_COLUMN_PREFIX}"
                f"{counter:04d}"
            )

            counter += 1

            if name not in occupied:
                break

        columns[node.node_id] = name

        occupied.add(name)

    return columns


# ==================================================
# SPARK SETTINGS
# ==================================================


def resolve_spark_settings(
    validation: RenderedValidationPlan,
) -> dict[str, str]:

    settings = dict(
        DEFAULT_SPARK_SETTINGS
    )

    for key, value in (
        validation.get_required_spark_settings().items()
    ):

        if (
            key in settings
            and settings[key] != value
        ):

            raise script_error(
                "A runtime validation requirement "
                "conflicts with a compiler Spark "
                f"setting: '{key}'."
            )

        settings[key] = value

    validation.validate_spark_settings(
        settings
    )

    return settings


# ==================================================
# GENERATED SCRIPT ARTIFACT
# ==================================================


@dataclass(frozen=True)
class GeneratedScript:
    """
    Result of a successful script generation.

    The generated Python code is independent of
    the compiler application.
    """

    code: str

    mapping_id: str

    mapping_version: int

    compiler_version: str

    spark_version: str

    node_count: int

    target_field_count: int

    validation_check_count: int

    native_obligation_count: int

    source_schema_json: str

    node_columns: Mapping[str, str]

    spark_settings: Mapping[str, str]

    def __post_init__(self) -> None:

        object.__setattr__(
            self,
            "node_columns",
            MappingProxyType(
                dict(self.node_columns)
            ),
        )

        object.__setattr__(
            self,
            "spark_settings",
            MappingProxyType(
                dict(self.spark_settings)
            ),
        )

    @property
    def source_code(self) -> str:

        return self.code

    @property
    def checksum(self) -> str:

        return sha256(
            self.code.encode("utf-8")
        ).hexdigest()

    @property
    def line_count(self) -> int:

        return len(
            self.code.splitlines()
        )

    @property
    def source_schema(self) -> dict[str, Any]:

        return json.loads(
            self.source_schema_json
        )

    def write(
        self,
        path: str | Path,
        *,
        overwrite: bool = False,
    ) -> Path:
        """
        Explicitly write the generated script
        to a local filesystem path.

        Generation itself performs no I/O.
        """

        destination = Path(path)

        if destination.suffix.lower() != ".py":

            raise ValueError(
                "Generated script path must "
                "have a .py extension."
            )

        mode = "w" if overwrite else "x"

        with destination.open(
            mode,
            encoding="utf-8",
            newline="\n",
        ) as file:

            file.write(self.code)

        return destination

    def to_dict(
        self,
        *,
        include_code: bool = False,
    ) -> dict[str, Any]:

        result = {
            "mapping_id": self.mapping_id,

            "mapping_version": self.mapping_version,

            "compiler_version": self.compiler_version,

            "spark_version": self.spark_version,

            "node_count": self.node_count,

            "target_field_count": (
                self.target_field_count
            ),

            "validation_check_count": (
                self.validation_check_count
            ),

            "native_obligation_count": (
                self.native_obligation_count
            ),

            "source_schema": self.source_schema,

            "node_columns": dict(
                self.node_columns
            ),

            "spark_settings": dict(
                self.spark_settings
            ),

            "line_count": self.line_count,

            "checksum": self.checksum,
        }

        if include_code:

            result["code"] = self.code

        return result


# ==================================================
# SCRIPT GENERATOR
# ==================================================


class ScriptGenerator:
    """
    Assemble a standalone PySpark script from the
    complete transformation compilation pipeline.

    Responsibilities:

    1. Build the final target projection.
    2. Resolve the physical JSON input schema.
    3. Allocate intermediate Spark columns.
    4. Render transformation expressions.
    5. Render target construction.
    6. Integrate runtime validation.
    7. Generate JSON input/output functions.
    8. Generate the executable entry point.
    9. Verify generated Python syntax.
    """

    def __init__(
        self,
        context: CompilationContext,
    ) -> None:

        self.context = context

    def generate(self) -> GeneratedScript:

        projection = build_target(
            self.context
        )

        validation = render_runtime_validation(
            projection
        )

        validation.validate_segregation_ready(projection.compiled_plan)

        source_schema = SourceSchemaBuilder(
            self.context
        ).build(projection)

        node_columns = allocate_node_columns(
            projection,
            source_schema,
        )

        spark_settings = resolve_spark_settings(
            validation
        )

        renderer = ExpressionRenderer(
            node_columns
        )

        source_schema_json = json.dumps(
            source_schema,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
        )

        occupied = {f["name"] for f in source_schema["fields"]}
        occupied.update(f.name for f in projection.root.fields)
        occupied.update(node_columns.values())
        self.internal_columns = {}
        for key in ("raw", "file", "parsed", "errors"):
            name = "__mapping_" + key
            while name in occupied:
                name += "_"
            occupied.add(name)
            self.internal_columns[key] = name

        sections = [

            self._render_header(),

            self._render_constants(
                source_schema_json,
                spark_settings,
                source_schema,
            ),

            self._render_spark_utilities(),

            self._render_source_reader(),

            self._render_transformations(
                projection,
                renderer,
                node_columns,
            ),

            self._render_target_projection(
                projection,
                renderer,
                validation,
            ),

            self._render_transform_function(),

            self._render_target_writer(),

            self._render_job_runner(),

            self._render_entry_point(),
        ]

        code = "\n\n\n".join(
            sections
        ) + "\n"

        self._validate_generated_code(
            code
        )

        mapping = self.context.mapping_config

        return GeneratedScript(
            code=code,

            mapping_id=str(
                mapping.mapping_id
            ),

            mapping_version=mapping.version,

            compiler_version=(
                self.context.compiler_version
            ),

            spark_version=(
                self.context.spark_version
            ),

            node_count=(
                projection.compiled_plan.node_count
            ),

            target_field_count=(
                projection.field_count
            ),

            validation_check_count=(
                validation.check_count
            ),

            native_obligation_count=(
                validation.native_obligation_count
            ),

            source_schema_json=source_schema_json,

            node_columns=node_columns,

            spark_settings=spark_settings,
        )

    # ==============================================
    # SCRIPT HEADER
    # ==============================================

    def _render_header(self) -> str:

        return "\n".join([
            '"""',
            "Automatically generated PySpark "
            "transformation script.",

            "",

            "Generated by the Data Transformation "
            "Compiler.",

            "This script is independent of the "
            "compiler backend.",

            '"""',

            "",

            "import argparse",
            "import json",

            "",

            "from pyspark.sql import "
            "DataFrame, SparkSession",

            "from pyspark.sql import functions as F",

            "from pyspark.sql.types import StructType",
        ])

    # ==============================================
    # CONSTANTS
    # ==============================================

    def _render_constants(
        self,
        source_schema_json: str,
        spark_settings: Mapping[str, str],
        source_schema: Mapping[str, Any],
    ) -> str:

        mapping = self.context.mapping_config

        occupied = {
            item["name"]
            for item in source_schema["fields"]
        }

        corrupt_column = "__mapping_corrupt_record"

        while corrupt_column in occupied:
            corrupt_column += "_"

        lines = [
            "# " + "=" * 50,
            "# GENERATED CONFIGURATION",
            "# " + "=" * 50,

            "",

            f"MAPPING_ID = "
            f"{str(mapping.mapping_id)!r}",

            f"MAPPING_VERSION = "
            f"{mapping.version!r}",

            f"SOURCE_ID = "
            f"{str(mapping.source.source_id)!r}",

            f"SOURCE_VERSION = "
            f"{mapping.source.version!r}",

            f"TARGET_ID = "
            f"{str(mapping.target.target_id)!r}",

            f"TARGET_VERSION = "
            f"{mapping.target.version!r}",

            f"COMPILER_VERSION = "
            f"{self.context.compiler_version!r}",

            f"SPARK_BASELINE_VERSION = "
            f"{self.context.spark_version!r}",

            f"DATA_TYPE_REGISTRY_VERSION = "
            f"{mapping.data_type_registry_version!r}",

            f"TRANSFORMATION_REGISTRY_VERSION = "
            f"{mapping.transformation_registry_version!r}",

            "",

            f"SOURCE_SCHEMA_JSON = "
            f"{source_schema_json!r}",

            "",

            f"CORRUPT_RECORD_COLUMN = "
            f"{corrupt_column!r}",

            "",

            f"RAW_COLUMN = {self.internal_columns['raw']!r}",
            f"FILE_COLUMN = {self.internal_columns['file']!r}",
            f"PARSED_COLUMN = {self.internal_columns['parsed']!r}",
            f"ERROR_COLUMN = {self.internal_columns['errors']!r}",
            "ERROR_TYPE = 'array<struct<code:string,message:string,stage:string,node_id:string,operation:string,field_pointer:string>>'",
            "REQUIRED_SPARK_SETTINGS = {",
        ]

        for key, value in sorted(
            spark_settings.items()
        ):

            lines.append(
                f"    {key!r}: {value!r},"
            )

        lines.append("}")

        return "\n".join(lines)

    # ==============================================
    # SPARK SESSION UTILITIES
    # ==============================================

    def _render_spark_utilities(self) -> str:

        return '''# ==================================================
# SPARK SESSION
# ==================================================


def validate_spark_version(
    spark: SparkSession,
) -> None:

    expected = SPARK_BASELINE_VERSION.split(".")[:2]

    actual = spark.version.split(".")[:2]

    if actual != expected:

        raise RuntimeError(
            f"Unsupported Spark version: {spark.version}. "
            f"Expected {'.'.join(expected)}.x."
        )


def validate_spark_settings(
    spark: SparkSession,
) -> None:

    for key, expected in REQUIRED_SPARK_SETTINGS.items():

        actual = spark.conf.get(key, "")

        if actual != expected:

            raise RuntimeError(
                f"Spark setting {key!r} must be "
                f"{expected!r}, received {actual!r}."
            )


def create_spark_session() -> SparkSession:

    builder = SparkSession.builder.appName(
        f"DataTransformation-{MAPPING_ID}-v{MAPPING_VERSION}"
    )

    for key, value in REQUIRED_SPARK_SETTINGS.items():

        builder = builder.config(
            key,
            value,
        )

    spark = builder.getOrCreate()

    try:

        validate_spark_version(spark)

        validate_spark_settings(spark)

    except Exception:

        spark.stop()

        raise

    return spark'''

    # ==============================================
    # INPUT READER
    # ==============================================

    def _render_source_reader(self) -> str:

        return '''# SOURCE NDJSON READER

def empty_errors():
    return F.array().cast(ERROR_TYPE)


def source_error(code, message):
    return F.array(F.struct(
        F.lit(code).alias("code"),
        F.lit(message).alias("message"),
        F.lit("SOURCE").alias("stage"),
        F.lit(None).cast("string").alias("node_id"),
        F.lit(None).cast("string").alias("operation"),
        F.lit(None).cast("string").alias("field_pointer"),
    ))


def get_source_schema() -> StructType:
    return StructType.fromJson(json.loads(SOURCE_SCHEMA_JSON))


def read_source(spark, input_path, *, multiline=False):
    if multiline:
        raise ValueError("Record segregation supports NDJSON only.")
    schema = get_source_schema()
    schema.add(CORRUPT_RECORD_COLUMN, "string", True)
    df = spark.read.text(input_path).select(
        F.col("value").alias(RAW_COLUMN),
        F.input_file_name().alias(FILE_COLUMN),
    )
    df = df.withColumn(PARSED_COLUMN, F.from_json(F.col(RAW_COLUMN), schema, {
        "mode": "PERMISSIVE",
        "columnNameOfCorruptRecord": CORRUPT_RECORD_COLUMN,
        "allowNonNumericNumbers": "false",
        "allowSingleQuotes": "false",
    }))
    parsed = F.col(PARSED_COLUMN)
    invalid = (parsed.isNull() | parsed.getField(CORRUPT_RECORD_COLUMN).isNotNull()
               | ~F.trim(F.col(RAW_COLUMN)).startswith("{"))
    df = df.withColumn(ERROR_COLUMN, F.when(invalid,
        source_error("INVALID_SOURCE_JSON", "Invalid JSON object or incompatible parsed value")
    ).otherwise(empty_errors()))
    return df.select(F.col(RAW_COLUMN), F.col(FILE_COLUMN), F.col(ERROR_COLUMN),
        *[parsed.getField(f.name).alias(f.name) for f in get_source_schema().fields])'''

    # ==============================================
    # TRANSFORMATION RENDERING
    # ==============================================

    def _render_transformations(
        self,
        projection: TargetProjection,
        renderer: ExpressionRenderer,
        node_columns: Mapping[str, str],
    ) -> str:

        lines = [
            "# " + "=" * 50,
            "# TRANSFORMATION NODE EXECUTION",
            "# " + "=" * 50,

            "",

            "",

            "def execute_nodes(",

            "    source_df: DataFrame,",

            ") -> DataFrame:",

            "",

            "    df = source_df",
        ]

        available_nodes = set()

        for node in projection.compiled_plan.nodes:

            missing_dependencies = (
                set(node.dependencies)
                .difference(available_nodes)
            )

            if missing_dependencies:

                raise script_error(
                    "Transformation execution order "
                    "contains unresolved dependencies.",
                    node_id=node.node_id,
                )

            temporary_name = node_columns[
                node.node_id
            ]

            from app.compiler import expressions as ir
            if any(isinstance(item, ir.FailureExpression)
                   for item in ir.walk_expression(node.expression, unique=True)):
                raise script_error("Legacy throwing handler must be converted before segregation.", node_id=node.node_id)
            expression = renderer.render(node.expression)
            if node.failures:
                details = ", ".join(renderer.render_failure_detail(f) for f in node.failures)
                lines.append(f"    df = df.withColumn(ERROR_COLUMN, F.when(F.size(F.col(ERROR_COLUMN)) == 0, F.filter(F.array({details}), lambda e: e.isNotNull())).otherwise(F.col(ERROR_COLUMN)))")
            expression = f"F.when(F.size(F.col(ERROR_COLUMN)) == 0, {expression})"

            lines.extend([
                "",

                f"    # Node {node.execution_index}: "
                f"{node.operation!r}",

                "    df = df.withColumn(",

                f"        {temporary_name!r},",

                f"        {expression},",

                "    )",
            ])

            available_nodes.add(
                node.node_id
            )

        lines.extend([
            "",

            "    return df",
        ])

        return "\n".join(lines)

    # ==============================================
    # TARGET PROJECTION
    # ==============================================

    def _render_target_projection(
        self,
        projection: TargetProjection,
        renderer: ExpressionRenderer,
        validation: RenderedValidationPlan,
    ) -> str:

        expressions = renderer.render_many(
            projection.projection
        )

        if not expressions:

            raise script_error(
                "Target projection contains no fields."
            )

        lines = [
            "# " + "=" * 50,
            "# TARGET JSON CONSTRUCTION",
            "# " + "=" * 50,

            "",

            "",

            "def construct_target(",

            "    transformed_df: DataFrame,",

            ") -> DataFrame:",

            "",

            "    target_df = transformed_df.select(",
            "        F.col(RAW_COLUMN), F.col(FILE_COLUMN), F.col(ERROR_COLUMN),",
        ]

        for expression in expressions:

            lines.append(
                f"        {expression},"
            )

        lines.extend([
            "    )",

            "",

            "    # Collect target runtime constraint failures.",
        ])

        details = validation.render_failure_details_expression(
            node_operations={n.node_id: n.operation for n in projection.compiled_plan.nodes}
        )
        lines.append(f"    target_df = target_df.withColumn(ERROR_COLUMN, F.when(F.size(F.col(ERROR_COLUMN)) == 0, {details}).otherwise(F.col(ERROR_COLUMN)))")
        lines.extend([
            "",

            "    return target_df",
        ])

        return "\n".join(lines)

    # ==============================================
    # REUSABLE TRANSFORMATION FUNCTION
    # ==============================================

    def _render_transform_function(self) -> str:

        return '''# ==================================================
# REUSABLE DATAFRAME TRANSFORMATION
# ==================================================


def transform(
    source_df: DataFrame,
) -> DataFrame:
    """
    Return the lazy transformed DataFrame.

    The caller must execute a Spark action to
    evaluate transformations and validation.

    For standalone file processing, use run().
    """

    spark = source_df.sparkSession

    validate_spark_version(spark)

    validate_spark_settings(spark)

    for name in (RAW_COLUMN, FILE_COLUMN, ERROR_COLUMN):
        if name not in source_df.columns:
            raise ValueError("transform requires the output of read_source")
    return construct_target(execute_nodes(source_df))'''

    # ==============================================
    # TARGET WRITER
    # ==============================================

    def _render_target_writer(self) -> str:

        return '''# ==================================================
# TARGET JSON WRITER
# ==================================================


def write_target(
    target_df: DataFrame,
    output_path: str,
) -> None:

    (
        target_df.write

        .mode(
            "errorifexists"
        )

        .option(
            "ignoreNullFields",
            "false",
        )

        .option(
            "dateFormat",
            "yyyy-MM-dd",
        )

        .option(
            "timestampFormat",
            "yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXX",
        )

        .option(
            "timeZone",
            "UTC",
        )

        .json(
            output_path
        )
    )'''

    # ==============================================
    # STANDALONE JOB EXECUTION
    # ==============================================

    def _render_job_runner(self) -> str:

        return '''# TRANSFORMATION JOB

def run(spark, input_path, output_path, *, multiline=False):
    validate_spark_version(spark)
    validate_spark_settings(spark)
    if multiline:
        raise ValueError("Record segregation supports NDJSON only.")
    root = output_path.rstrip("/")
    if not root:
        raise ValueError("Output directory is required")
    path = spark._jvm.org.apache.hadoop.fs.Path(root)
    fs = path.getFileSystem(spark._jsc.hadoopConfiguration())
    if fs.exists(path):
        raise FileExistsError(root)
    classified = transform(read_source(spark, input_path)).persist()
    try:
        total = classified.count()
        accepted = classified.filter(F.size(F.col(ERROR_COLUMN)) == 0)
        rejected = classified.filter(F.size(F.col(ERROR_COLUMN)) > 0)
        accepted_count = accepted.count()
        rejected_count = rejected.count()
        if total != accepted_count + rejected_count:
            raise RuntimeError("Record count reconciliation failed")
        write_target(accepted.drop(RAW_COLUMN, FILE_COLUMN, ERROR_COLUMN), root + "/accepted")
        write_target(rejected.select(
            F.col(FILE_COLUMN).alias("source_file"),
            F.col(RAW_COLUMN).alias("raw_record"),
            F.col(ERROR_COLUMN).getItem(0).getField("stage").alias("failure_stage"),
            F.col(ERROR_COLUMN).alias("errors"),
        ), root + "/rejected")
        summary = spark.createDataFrame([(total, accepted_count, rejected_count)],
            "input_count long, accepted_count long, rejected_count long")
        write_target(summary, root + "/summary")
    finally:
        classified.unpersist()'''

    # ==============================================
    # COMMAND-LINE ENTRY POINT
    # ==============================================

    def _render_entry_point(self) -> str:

        return '''# ==================================================
# COMMAND-LINE ENTRY POINT
# ==================================================


def parse_arguments():

    parser = argparse.ArgumentParser(
        description=(
            "Execute a generated JSON transformation."
        )
    )

    parser.add_argument(
        "--input",
        dest="input_path",
        required=True,
        help="Input JSON file or directory.",
    )

    parser.add_argument(
        "--output",
        dest="output_path",
        required=True,
        help="Output JSON directory.",
    )

    parser.add_argument(
        "--multiline",
        action="store_true",
        help="Unsupported in record segregation mode.",
    )

    return parser.parse_args()


def main() -> None:

    args = parse_arguments()

    spark = create_spark_session()

    try:

        run(
            spark,
            input_path=args.input_path,
            output_path=args.output_path,
            multiline=args.multiline,
        )

    finally:

        spark.stop()


if __name__ == "__main__":

    main()'''

    # ==============================================
    # GENERATED SOURCE VALIDATION
    # ==============================================

    def _validate_generated_code(
        self,
        code: str,
    ) -> None:

        try:

            compile(
                code,
                "<generated_transformation>",
                "exec",
            )

        except SyntaxError as error:

            raise script_error(
                "Generated Python script contains "
                "a syntax error at line "
                f"{error.lineno}: {error.msg}"
            ) from error


# ==================================================
# PUBLIC CONVENIENCE FUNCTION
# ==================================================


def generate_script(
    context: CompilationContext,
) -> GeneratedScript:

    generator = ScriptGenerator(
        context
    )

    return generator.generate()