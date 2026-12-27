
import unittest

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from app.core.config import (
    S3_PYSPARK_ARTIFACT_PREFIX
)

from app.models.mapping_config import MappingConfig

from app.compiler.script_generator import (
    GeneratedScript
)

from app.services.s3_service import S3Service

from app.services import artifact_service as service


# --------------------------------------------------
# Isolated S3 test prefix
# --------------------------------------------------

TEST_PREFIX = (
    f"{S3_PYSPARK_ARTIFACT_PREFIX.rstrip('/')}/"
    f"_tests/t4/{uuid4()}/"
)

SOURCE_ID = uuid4()
TARGET_ID = uuid4()
MAPPING_ID = uuid4()

BASE_CODE = (
    "from pyspark.sql import functions as F\n"
    "\n"
    "def transform(df):\n"
    "    return df.withColumn('active', F.lit(True))\n"
)


# --------------------------------------------------
# Test configuration factory
# --------------------------------------------------

def make_mapping(
    *,
    source_id=SOURCE_ID,
    target_id=TARGET_ID,
    mapping_id=MAPPING_ID,
    source_version=1,
    target_version=1,
    mapping_version=1
):

    now = datetime.now(timezone.utc)

    return MappingConfig.model_validate({

        "mapping_id": mapping_id,

        "version": mapping_version,

        "parent_version": (
            mapping_version - 1
            if mapping_version > 1
            else None
        ),

        "name": "Artifact Persistence Test",

        "description": "Synthetic T4 test mapping",

        "source": {
            "source_id": source_id,
            "version": source_version
        },

        "target": {
            "target_id": target_id,
            "version": target_version
        },

        "data_type_registry_version": "1.0.0",

        "transformation_registry_version": "1.0.0",

        "nodes": [

            {
                "id": "test-node-1",
                "operation": "basic.direct",
                "version": 1,

                "bindings": {
                    "value": [
                        {
                            "kind": "source",
                            "ref": "#/properties/active"
                        }
                    ]
                },

                "parameters": {},
                "null_policy": "native",
                "error_policy": "fail",
                "target": "#/properties/active"
            }
        ],

        "created_at": now,

        "updated_at": now
    })


# --------------------------------------------------
# Generated script factory
# --------------------------------------------------

def make_script(
    mapping,
    *,
    code=BASE_CODE,
    compiler_version="1.0.0"
):

    return GeneratedScript(

        code=code,

        mapping_id=str(mapping.mapping_id),

        mapping_version=mapping.version,

        compiler_version=compiler_version,

        spark_version="3.5.0",

        node_count=len(mapping.nodes),

        target_field_count=1,

        validation_check_count=0,

        native_obligation_count=0,

        source_schema_json=(
            '{"type":"struct","fields":[]}'
        ),

        node_columns={
            "test-node-1": "__mapping_node_0"
        },

        spark_settings={
            "spark.sql.ansi.enabled": "true"
        }
    )


# --------------------------------------------------
# Integration tests
# --------------------------------------------------

class ArtifactServiceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        cls.prefix_patch = patch.object(
            service,
            "S3_PYSPARK_ARTIFACT_PREFIX",
            TEST_PREFIX
        )

        cls.prefix_patch.start()

        cls.addClassCleanup(
            cls.prefix_patch.stop
        )

        print("\n" + "=" * 60)
        print("T4 ARTIFACT SERVICE TESTS")
        print("=" * 60)

        print(f"\nTest prefix: {TEST_PREFIX}\n")

    # --------------------------------------------------
    # Deterministic identity
    # --------------------------------------------------

    def test_01_deterministic_identity(self):

        first = service.generate_artifact_id(
            SOURCE_ID,
            TARGET_ID,
            MAPPING_ID
        )

        second = service.generate_artifact_id(
            SOURCE_ID,
            TARGET_ID,
            MAPPING_ID
        )

        self.assertEqual(first, second)

        changed = service.generate_artifact_id(
            uuid4(),
            TARGET_ID,
            MAPPING_ID
        )

        self.assertNotEqual(first, changed)

    # --------------------------------------------------
    # Complete version lifecycle
    # --------------------------------------------------

    def test_02_version_lifecycle(self):

        mapping_v1 = make_mapping()

        script_v1 = make_script(mapping_v1)

        # Initial generation

        result_v1 = service.save_artifact(
            mapping_v1,
            script_v1
        )

        self.assertTrue(result_v1.created)

        artifact_id = result_v1.artifact.artifact_id

        self.assertEqual(
            result_v1.artifact.version,
            1
        )

        self.assertIsNone(
            result_v1.artifact.parent_version
        )

        # Duplicate generation

        duplicate = service.save_artifact(
            mapping_v1,
            script_v1
        )

        self.assertFalse(duplicate.created)

        self.assertEqual(
            duplicate.artifact,
            result_v1.artifact
        )

        # MappingConfig version change

        mapping_v2 = make_mapping(
            mapping_version=2
        )

        script_v2 = make_script(mapping_v2)

        result_v2 = service.save_artifact(
            mapping_v2,
            script_v2
        )

        self.assertTrue(result_v2.created)

        self.assertEqual(
            result_v2.artifact.artifact_id,
            artifact_id
        )

        self.assertEqual(
            result_v2.artifact.version,
            2
        )

        self.assertEqual(
            result_v2.artifact.parent_version,
            1
        )

        # SourceConfig version change

        mapping_v3 = make_mapping(
            mapping_version=3,
            source_version=2
        )

        script_v3 = make_script(mapping_v3)

        result_v3 = service.save_artifact(
            mapping_v3,
            script_v3
        )

        self.assertTrue(result_v3.created)

        self.assertEqual(
            result_v3.artifact.artifact_id,
            artifact_id
        )

        self.assertEqual(
            result_v3.artifact.version,
            3
        )

        self.assertEqual(
            result_v3.artifact.source.version,
            2
        )

        # Compiler upgrade

        upgraded_script = make_script(
            mapping_v3,
            compiler_version="1.1.0"
        )

        result_v4 = service.save_artifact(
            mapping_v3,
            upgraded_script
        )

        self.assertTrue(result_v4.created)

        self.assertEqual(
            result_v4.artifact.version,
            4
        )

        self.assertEqual(
            result_v4.artifact.compiler_version,
            "1.1.0"
        )

        # Historical duplicate generation

        historical = service.save_artifact(
            mapping_v1,
            script_v1
        )

        self.assertFalse(historical.created)

        self.assertEqual(
            historical.artifact.version,
            1
        )

        # Changed generated code

        changed_code = (
            BASE_CODE
            + "\n# Updated generated code\n"
        )

        changed_script = make_script(
            mapping_v3,
            code=changed_code,
            compiler_version="1.1.0"
        )

        result_v5 = service.save_artifact(
            mapping_v3,
            changed_script
        )

        self.assertTrue(result_v5.created)

        self.assertEqual(
            result_v5.artifact.version,
            5
        )

        self.assertNotEqual(
            result_v5.artifact.checksum,
            result_v4.artifact.checksum
        )

        # Latest revision

        latest = service.get_artifact(
            artifact_id
        )

        self.assertEqual(latest.version, 5)

        # Historical revision

        first = service.get_artifact(
            artifact_id,
            version=1
        )

        self.assertEqual(
            first,
            result_v1.artifact
        )

        # Retrieve original code

        self.assertEqual(

            service.get_artifact_code(
                artifact_id,
                version=1
            ),

            BASE_CODE
        )

        # Retrieve latest code

        self.assertEqual(

            service.get_artifact_code(
                artifact_id
            ),

            changed_code
        )

        # Version history

        versions = service.list_artifact_versions(
            artifact_id
        )

        self.assertEqual(

            [item.version for item in versions],

            [5, 4, 3, 2, 1]
        )

        # Latest artifact listing

        artifacts = service.list_artifacts()

        matching = [

            item

            for item in artifacts

            if item.artifact_id == artifact_id
        ]

        self.assertEqual(len(matching), 1)

        self.assertEqual(
            matching[0].version,
            5
        )

    # --------------------------------------------------
    # Different configuration identity
    # --------------------------------------------------

    def test_03_different_identity(self):

        mapping_a = make_mapping(
            mapping_id=uuid4()
        )

        mapping_b = make_mapping(
            mapping_id=mapping_a.mapping_id,
            target_id=uuid4()
        )

        result_a = service.save_artifact(
            mapping_a,
            make_script(mapping_a)
        )

        result_b = service.save_artifact(
            mapping_b,
            make_script(mapping_b)
        )

        self.assertNotEqual(
            result_a.artifact.artifact_id,
            result_b.artifact.artifact_id
        )

        self.assertEqual(
            result_a.artifact.version,
            1
        )

        self.assertEqual(
            result_b.artifact.version,
            1
        )

    # --------------------------------------------------
    # Target version change
    # --------------------------------------------------

    def test_04_target_version_change(self):

        mapping_id = uuid4()

        mapping_a = make_mapping(
            mapping_id=mapping_id
        )

        mapping_b = make_mapping(
            mapping_id=mapping_id,
            mapping_version=2,
            target_version=2
        )

        result_a = service.save_artifact(
            mapping_a,
            make_script(mapping_a)
        )

        result_b = service.save_artifact(
            mapping_b,
            make_script(mapping_b)
        )

        self.assertEqual(
            result_a.artifact.artifact_id,
            result_b.artifact.artifact_id
        )

        self.assertEqual(
            result_b.artifact.version,
            2
        )

        self.assertEqual(
            result_b.artifact.target.version,
            2
        )

    # --------------------------------------------------
    # Missing artifact
    # --------------------------------------------------

    def test_05_missing_artifact(self):

        missing_id = uuid4()

        with self.assertRaises(
            service.ArtifactNotFound
        ):

            service.get_artifact(missing_id)

        with self.assertRaises(
            service.ArtifactNotFound
        ):

            service.get_artifact_code(missing_id)

        with self.assertRaises(
            service.ArtifactNotFound
        ):

            service.list_artifact_versions(
                missing_id
            )

    # --------------------------------------------------
    # Invalid generated script provenance
    # --------------------------------------------------

    def test_06_invalid_provenance(self):

        mapping_a = make_mapping(
            mapping_id=uuid4()
        )

        mapping_b = make_mapping(
            mapping_id=uuid4()
        )

        with self.assertRaises(ValueError):

            service.save_artifact(
                mapping_a,
                make_script(mapping_b)
            )

    # --------------------------------------------------
    # Checksum integrity
    # --------------------------------------------------

    def test_07_checksum_integrity(self):

        mapping = make_mapping(
            mapping_id=uuid4()
        )

        script = make_script(mapping)

        result = service.save_artifact(
            mapping,
            script
        )

        # Simulate corrupted code retrieval without
        # modifying the actual immutable S3 object.

        with patch.object(
            S3Service,
            "read_text",
            return_value="# Corrupted content"
        ):

            with self.assertRaisesRegex(
                service.ArtifactStorageError,
                "checksum mismatch"
            ):

                service.get_artifact_code(
                    result.artifact.artifact_id,
                    version=1
                )

    # --------------------------------------------------
    # Incomplete revision
    # --------------------------------------------------

    def test_08_incomplete_revision(self):

        mapping = make_mapping(
            mapping_id=uuid4()
        )

        script = make_script(mapping)

        artifact_id = service.generate_artifact_id(
            mapping.source.source_id,
            mapping.target.target_id,
            mapping.mapping_id
        )

        storage = S3Service()

        # Simulate code written successfully,
        # but metadata persistence never completed.

        storage.write_text(

            key=(
                f"{TEST_PREFIX}"
                f"{artifact_id}/v1/transformation.py"
            ),

            content=script.code
        )

        # Incomplete revision must not be listed.

        artifacts = service.list_artifacts()

        self.assertNotIn(

            artifact_id,

            [item.artifact_id for item in artifacts]
        )

        with self.assertRaises(
            service.ArtifactNotFound
        ):

            service.get_artifact(artifact_id)

        # Further revision creation must be blocked.

        with self.assertRaisesRegex(
            service.ArtifactConflict,
            "incomplete revisions"
        ):

            service.save_artifact(
                mapping,
                script
            )

    # --------------------------------------------------
    # Concurrent revision writes
    # --------------------------------------------------

    def test_09_concurrent_writes(self):

        mapping = make_mapping(
            mapping_id=uuid4()
        )

        script = make_script(mapping)

        barrier = Barrier(2)

        original_write = service._write_artifact

        def synchronized_write(
            storage,
            artifact,
            code
        ):

            # Force both requests to allocate the
            # same revision before writing to S3.

            barrier.wait(timeout=60)

            return original_write(
                storage,
                artifact,
                code
            )

        def worker():

            try:

                result = service.save_artifact(
                    mapping,
                    script
                )

                return (
                    "created",
                    result.artifact
                )

            except service.ArtifactConflict:

                return ("conflict", None)

        with patch.object(
            service,
            "_write_artifact",
            side_effect=synchronized_write
        ):

            with ThreadPoolExecutor(
                max_workers=2
            ) as executor:

                futures = [

                    executor.submit(worker)

                    for _ in range(2)
                ]

                results = [

                    future.result(timeout=120)

                    for future in futures
                ]

        statuses = sorted(

            status

            for status, _ in results
        )

        self.assertEqual(

            statuses,

            ["conflict", "created"]
        )

        artifact_id = service.generate_artifact_id(
            mapping.source.source_id,
            mapping.target.target_id,
            mapping.mapping_id
        )

        versions = service.list_artifact_versions(
            artifact_id
        )

        self.assertEqual(len(versions), 1)

        self.assertEqual(
            versions[0].version,
            1
        )

        self.assertEqual(

            service.get_artifact_code(
                artifact_id,
                version=1
            ),

            script.code
        )

        # Retry after the successful request completes.

        retry = service.save_artifact(
            mapping,
            script
        )

        self.assertFalse(retry.created)

        self.assertEqual(
            retry.artifact.version,
            1
        )


# --------------------------------------------------
# Entry point
# --------------------------------------------------

if __name__ == "__main__":

    unittest.main(verbosity=2)
