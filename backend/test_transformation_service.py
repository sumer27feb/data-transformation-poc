import ast
import unittest
from hashlib import sha256
from uuid import UUID, uuid4
from time import perf_counter

from app.models.transformation_artifact import (
    TransformationArtifactCreate, MappingConfigReference,
)
from app.services.transformation_service import generate_transformation
from app.services.artifact_service import (
    generate_artifact_id, get_artifact, get_artifact_code,
    list_artifact_versions, list_artifacts,
)
from app.core.config import S3_PYSPARK_ARTIFACT_PREFIX
from app.services.s3_service import S3Service

SOURCE_ID = UUID('5146e83b-145c-4792-9d77-84ee7bd7f158')
TARGET_ID = UUID('c0691f71-2286-4640-86da-f6fbd52efca9')
MAPPING_ID = UUID('376653d9-51f3-4c67-a920-d5825e56ceaa')
MAPPING_VERSION = 1


class TransformationServiceTests(unittest.TestCase):
    def test_01_complete_generation_workflow(self):
        print('\n' + '=' * 60)
        print('T5 TRANSFORMATION SERVICE TEST')
        print('=' * 60)
        request = TransformationArtifactCreate(
            mapping=MappingConfigReference(
                mapping_id=MAPPING_ID, version=MAPPING_VERSION
            )
        )
        expected_artifact_id = generate_artifact_id(SOURCE_ID, TARGET_ID, MAPPING_ID)
        print('\nGenerating PySpark artifact...')
        start = perf_counter()
        result = generate_transformation(request)
        artifact = result.artifact
        print(f'[PASS] Generation completed in {perf_counter() - start:.3f}s')
        print(f'Created: {result.created}')
        print(f'Artifact ID: {artifact.artifact_id}')
        print(f'Artifact version: {artifact.version}')

        self.assertEqual(artifact.artifact_id, expected_artifact_id)
        self.assertGreaterEqual(artifact.version, 1)
        print('[PASS] Deterministic artifact identity')

        self.assertEqual(artifact.source.source_id, SOURCE_ID)
        self.assertEqual(artifact.source.version, 1)
        self.assertEqual(artifact.target.target_id, TARGET_ID)
        self.assertEqual(artifact.target.version, 1)
        self.assertEqual(artifact.mapping.mapping_id, MAPPING_ID)
        self.assertEqual(artifact.mapping.version, MAPPING_VERSION)
        print('[PASS] Exact configuration provenance')

        self.assertEqual(artifact.node_count, 52)
        # TargetProjection.field_count includes constructed parent objects.
        # 20 assigned fields + 5 constructed objects = 25 projected fields.
        self.assertEqual(artifact.target_field_count, 25)
        self.assertEqual(artifact.validation_check_count, 25)
        self.assertEqual(artifact.spark_version, '3.5.0')
        self.assertEqual(artifact.data_type_registry_version, '1.0.0')
        self.assertEqual(artifact.transformation_registry_version, '1.0.0')
        print('[PASS] Compiler metadata verified')

        stored_artifact = get_artifact(artifact.artifact_id, version=artifact.version)
        self.assertEqual(stored_artifact, artifact)
        print('[PASS] Persisted metadata verified')

        code = get_artifact_code(artifact.artifact_id, version=artifact.version)
        self.assertTrue(code.strip())
        print('[PASS] PySpark code retrieved from S3')

        encoded_code = code.encode('utf-8')
        self.assertEqual(sha256(encoded_code).hexdigest(), artifact.checksum)
        print('[PASS] SHA-256 checksum verified')
        self.assertEqual(len(encoded_code), artifact.size_bytes)
        print('[PASS] File size verified')
        self.assertEqual(len(code.splitlines()), artifact.line_count)
        print('[PASS] Line count verified')

        syntax_tree = ast.parse(code, filename='transformation.py')
        compile(syntax_tree, filename='transformation.py', mode='exec')
        print('[PASS] Generated Python syntax is valid')

        functions = {node.name for node in syntax_tree.body if isinstance(node, ast.FunctionDef)}
        required_functions = {
            'read_source', 'execute_nodes', 'construct_target', 'transform',
            'write_target', 'run', 'main',
        }
        self.assertTrue(required_functions.issubset(functions),
                        f'Missing functions: {required_functions - functions}')
        print('[PASS] Required script functions present')

        for marker in ('accepted', 'rejected', 'summary', 'failure_stage',
                       'raw_record', 'source_file', 'errors'):
            self.assertIn(marker, code)
        print('[PASS] Record segregation structure present')

        prefix = (f"{S3_PYSPARK_ARTIFACT_PREFIX.rstrip('/')}/"
                  f'{artifact.artifact_id}/v{artifact.version}/')
        storage = S3Service()
        keys = storage.list_object_keys(prefix)
        self.assertEqual(set(keys), {f'{prefix}transformation.py', f'{prefix}metadata.json'})
        print('[PASS] S3 artifact structure verified')

        versions_before = list_artifact_versions(artifact.artifact_id)
        print('\nRegenerating identical artifact...')
        start = perf_counter()
        duplicate = generate_transformation(request)
        self.assertFalse(duplicate.created)
        self.assertEqual(duplicate.artifact, artifact)
        print(f'[PASS] Duplicate generation completed in {perf_counter() - start:.3f}s')
        print('[PASS] Existing artifact revision reused')

        versions_after = list_artifact_versions(artifact.artifact_id)
        self.assertEqual(versions_before, versions_after)
        print('[PASS] Version history unchanged')

        matching = [item for item in list_artifacts() if item.artifact_id == artifact.artifact_id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0], versions_after[0])
        print('[PASS] Artifact discoverable in listing')

        print('\n' + '=' * 60)
        print('TRANSFORMATION ARTIFACT SUMMARY')
        print('=' * 60)
        print(f'Name: {artifact.name}')
        print(f'Artifact ID: {artifact.artifact_id}')
        print(f'Artifact version: {artifact.version}')
        print(f'Compiler: {artifact.compiler_version}')
        print(f'Spark baseline: {artifact.spark_version}')
        print(f'Transformation nodes: {artifact.node_count}')
        print(f'Target fields: {artifact.target_field_count}')
        print(f'Validation checks: {artifact.validation_check_count}')
        print(f'Native obligations: {artifact.native_obligation_count}')
        print(f'Code lines: {artifact.line_count}')
        print(f'Size: {artifact.size_bytes:,} bytes')
        print(f'Checksum: {artifact.checksum}')
        print(f'Total artifact revisions: {len(versions_after)}')
        print('\nPersisted objects:')
        for key in sorted(keys):
            print(f's3://{storage.bucket}/{key}')

    def test_02_missing_mapping(self):
        request = TransformationArtifactCreate(
            mapping=MappingConfigReference(mapping_id=uuid4(), version=1)
        )
        before = {(item.artifact_id, item.version) for item in list_artifacts()}
        with self.assertRaises(Exception):
            generate_transformation(request)
        after = {(item.artifact_id, item.version) for item in list_artifacts()}
        self.assertEqual(before, after)
        print('\n[PASS] Missing mapping rejected without creating an artifact')


if __name__ == '__main__':
    unittest.main(verbosity=2)
