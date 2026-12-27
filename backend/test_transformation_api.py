
import ast
import unittest

from hashlib import sha256
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


# ==================================================
# EXISTING CONFIGURATION AND ARTIFACT REFERENCES
# ==================================================


MAPPING_ID = (
    "376653d9-51f3-4c67-a920-d5825e56ceaa"
)

SOURCE_ID = (
    "5146e83b-145c-4792-9d77-84ee7bd7f158"
)

TARGET_ID = (
    "c0691f71-2286-4640-86da-f6fbd52efca9"
)

ARTIFACT_ID = (
    "de1bee80-15e7-58b5-962c-023000841749"
)

MAPPING_VERSION = 1
ARTIFACT_VERSION = 1

EXPECTED_CHECKSUM = (
    "5f994e317998f98dc89e2fe5653c7f29c"
    "0d528c5c3c338b5868cb538ad754b5f"
)

GENERATE_URL = "/api/transformations/generate"

ARTIFACTS_URL = "/api/artifacts"

VERSIONS_URL = (
    f"{ARTIFACTS_URL}/{ARTIFACT_ID}/versions"
)

ARTIFACT_URL = (
    f"{ARTIFACTS_URL}/{ARTIFACT_ID}/"
    f"{ARTIFACT_VERSION}"
)

CODE_URL = f"{ARTIFACT_URL}/code"

DOWNLOAD_URL = f"{ARTIFACT_URL}/download"


# ==================================================
# TEST SUITE
# ==================================================


class TransformationAPITests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        cls.client = TestClient(app)

        cls.client.__enter__()

        print("\n" + "=" * 60)
        print("T7 TRANSFORMATION API TESTS")
        print("=" * 60)

    @classmethod
    def tearDownClass(cls):

        cls.client.__exit__(
            None, None, None
        )

    # --------------------------------------------------
    # Helpers
    # --------------------------------------------------

    def assert_status(
        self,
        response,
        expected,
    ):

        self.assertEqual(
            response.status_code,
            expected,
            msg=(
                f"Expected HTTP {expected}, "
                f"received HTTP {response.status_code}.\n"
                f"Response: {response.text[:2000]}"
            ),
        )

    def generation_payload(
        self,
        mapping_id=MAPPING_ID,
        version=MAPPING_VERSION,
    ):

        return {
            "mapping": {
                "mapping_id": mapping_id,
                "version": version,
            }
        }

    def assert_error_code(
        self,
        response,
        expected_code,
    ):

        detail = response.json()["detail"]

        self.assertIsInstance(
            detail,
            dict,
        )

        self.assertEqual(
            detail["code"],
            expected_code,
        )

        self.assertTrue(
            detail["message"]
        )

    # ==================================================
    # GENERATION ENDPOINT
    # ==================================================

    def test_01_generate_existing_artifact(self):

        response = self.client.post(
            GENERATE_URL,
            json=self.generation_payload(),
        )

        self.assert_status(response, 200)

        result = response.json()

        self.assertFalse(
            result["created"]
        )

        artifact = result["artifact"]

        self.assertEqual(
            artifact["artifact_id"],
            ARTIFACT_ID,
        )

        self.assertEqual(
            artifact["version"],
            ARTIFACT_VERSION,
        )

        self.assertEqual(
            artifact["checksum"],
            EXPECTED_CHECKSUM,
        )

        self.assertEqual(
            response.headers["location"],
            ARTIFACT_URL,
        )

        print(
            "[PASS] Existing artifact reused "
            "through HTTP API"
        )

    def test_02_generate_missing_mapping(self):

        response = self.client.post(
            GENERATE_URL,
            json=self.generation_payload(
                mapping_id=str(uuid4())
            ),
        )

        self.assert_status(response, 404)

        self.assert_error_code(
            response,
            "RESOURCE_NOT_FOUND",
        )

        print(
            "[PASS] Missing mapping returns HTTP 404"
        )

    def test_03_generate_missing_mapping_version(self):

        response = self.client.post(
            GENERATE_URL,
            json=self.generation_payload(
                version=999999
            ),
        )

        self.assert_status(response, 404)

        self.assert_error_code(
            response,
            "RESOURCE_NOT_FOUND",
        )

        print(
            "[PASS] Missing mapping version "
            "returns HTTP 404"
        )

    def test_04_generate_invalid_uuid(self):

        response = self.client.post(
            GENERATE_URL,
            json=self.generation_payload(
                mapping_id="invalid-uuid"
            ),
        )

        self.assert_status(response, 422)

        print(
            "[PASS] Invalid mapping UUID rejected"
        )

    def test_05_generate_invalid_version(self):

        for version in (0, -1):

            with self.subTest(version=version):

                response = self.client.post(
                    GENERATE_URL,
                    json=self.generation_payload(
                        version=version
                    ),
                )

                self.assert_status(response, 422)

        print(
            "[PASS] Invalid mapping versions rejected"
        )

    def test_06_generate_invalid_request_body(self):

        invalid_payloads = (
            {},
            {"mapping": {}},
            {"mapping": None},
            {
                "mapping": {
                    "mapping_id": MAPPING_ID,
                }
            },
            {
                **self.generation_payload(),
                "unexpected_field": True,
            },
        )

        for payload in invalid_payloads:

            with self.subTest(payload=payload):

                response = self.client.post(
                    GENERATE_URL,
                    json=payload,
                )

                self.assert_status(response, 422)

        print(
            "[PASS] Invalid request bodies rejected"
        )

    # ==================================================
    # ARTIFACT LISTING
    # ==================================================

    def test_07_list_artifacts(self):

        response = self.client.get(
            ARTIFACTS_URL
        )

        self.assert_status(response, 200)

        artifacts = response.json()

        self.assertIsInstance(
            artifacts,
            list,
        )

        matching = [
            artifact
            for artifact in artifacts
            if artifact["artifact_id"] == ARTIFACT_ID
        ]

        self.assertEqual(
            len(matching),
            1,
        )

        self.assertEqual(
            matching[0]["version"],
            ARTIFACT_VERSION,
        )

        print(
            "[PASS] Artifact listing returns "
            "latest revision"
        )

    def test_08_list_artifact_versions(self):

        response = self.client.get(
            VERSIONS_URL
        )

        self.assert_status(response, 200)

        versions = response.json()

        self.assertIsInstance(
            versions,
            list,
        )

        self.assertGreaterEqual(
            len(versions),
            1,
        )

        version_numbers = [
            item["version"]
            for item in versions
        ]

        self.assertEqual(
            version_numbers,
            sorted(
                version_numbers,
                reverse=True,
            ),
        )

        self.assertEqual(
            len(version_numbers),
            len(set(version_numbers)),
        )

        self.assertIn(
            ARTIFACT_VERSION,
            version_numbers,
        )

        for item in versions:

            self.assertEqual(
                item["artifact_id"],
                ARTIFACT_ID,
            )

        print(
            "[PASS] Artifact version history verified"
        )

    # ==================================================
    # METADATA RETRIEVAL
    # ==================================================

    def test_09_get_artifact_metadata(self):

        response = self.client.get(
            ARTIFACT_URL
        )

        self.assert_status(response, 200)

        artifact = response.json()

        self.assertEqual(
            artifact["artifact_id"],
            ARTIFACT_ID,
        )

        self.assertEqual(
            artifact["version"],
            ARTIFACT_VERSION,
        )

        self.assertIsNone(
            artifact["parent_version"]
        )

        self.assertEqual(
            artifact["source"],
            {
                "source_id": SOURCE_ID,
                "version": 1,
            },
        )

        self.assertEqual(
            artifact["target"],
            {
                "target_id": TARGET_ID,
                "version": 1,
            },
        )

        self.assertEqual(
            artifact["mapping"],
            {
                "mapping_id": MAPPING_ID,
                "version": MAPPING_VERSION,
            },
        )

        expected_metadata = {
            "compiler_version": "1.0.0",
            "spark_version": "3.5.0",
            "data_type_registry_version": "1.0.0",
            "transformation_registry_version": "1.0.0",
            "node_count": 52,
            "target_field_count": 25,
            "validation_check_count": 25,
            "native_obligation_count": 0,
            "line_count": 693,
            "size_bytes": 40433,
            "checksum": EXPECTED_CHECKSUM,
        }

        for key, expected in expected_metadata.items():

            with self.subTest(field=key):

                self.assertEqual(
                    artifact[key],
                    expected,
                )

        self.assertNotIn(
            "code",
            artifact,
        )

        print(
            "[PASS] Complete artifact metadata "
            "and provenance verified"
        )

    # ==================================================
    # CODE PREVIEW AND DOWNLOAD
    # ==================================================

    def test_10_preview_pyspark_code(self):

        response = self.client.get(
            CODE_URL
        )

        self.assert_status(response, 200)

        self.assertTrue(
            response.headers["content-type"]
            .startswith("text/plain")
        )

        self.assertEqual(
            response.headers["x-content-type-options"],
            "nosniff",
        )

        code = response.text

        self.assertTrue(
            code.strip()
        )

        self.assertEqual(
            len(code.splitlines()),
            693,
        )

        syntax_tree = ast.parse(
            code,
            filename="transformation.py",
        )

        compile(
            syntax_tree,
            filename="transformation.py",
            mode="exec",
        )

        self.assertEqual(
            sha256(response.content).hexdigest(),
            EXPECTED_CHECKSUM,
        )

        print(
            "[PASS] Raw PySpark preview "
            "and Python syntax verified"
        )

    def test_11_download_pyspark_file(self):

        response = self.client.get(
            DOWNLOAD_URL
        )

        self.assert_status(response, 200)

        self.assertEqual(
            response.headers["content-type"],
            "application/octet-stream",
        )

        expected_filename = (
            f"transformation_{ARTIFACT_ID}"
            f"_v{ARTIFACT_VERSION}.py"
        )

        self.assertEqual(
            response.headers["content-disposition"],
            f'attachment; filename="{expected_filename}"',
        )

        self.assertEqual(
            len(response.content),
            40433,
        )

        print(
            "[PASS] Python file download "
            "and response headers verified"
        )

    def test_12_download_integrity(self):

        metadata_response = self.client.get(
            ARTIFACT_URL
        )

        preview_response = self.client.get(
            CODE_URL
        )

        download_response = self.client.get(
            DOWNLOAD_URL
        )

        for response in (
            metadata_response,
            preview_response,
            download_response,
        ):

            self.assert_status(response, 200)

        metadata = metadata_response.json()

        downloaded_bytes = (
            download_response.content
        )

        self.assertEqual(
            downloaded_bytes,
            preview_response.content,
        )

        self.assertEqual(
            sha256(downloaded_bytes).hexdigest(),
            metadata["checksum"],
        )

        self.assertEqual(
            len(downloaded_bytes),
            metadata["size_bytes"],
        )

        self.assertEqual(
            len(
                downloaded_bytes
                .decode("utf-8")
                .splitlines()
            ),
            metadata["line_count"],
        )

        print(
            "[PASS] Download and preview are "
            "byte-for-byte identical"
        )

        print(
            "[PASS] SHA-256 integrity verified "
            "against persisted metadata"
        )

    # ==================================================
    # ERROR HANDLING
    # ==================================================

    def test_13_missing_artifact(self):

        missing_id = str(uuid4())

        urls = (
            f"{ARTIFACTS_URL}/{missing_id}/versions",
            f"{ARTIFACTS_URL}/{missing_id}/1",
            f"{ARTIFACTS_URL}/{missing_id}/1/code",
            f"{ARTIFACTS_URL}/{missing_id}/1/download",
        )

        for url in urls:

            with self.subTest(url=url):

                response = self.client.get(url)

                self.assert_status(response, 404)

                self.assert_error_code(
                    response,
                    "RESOURCE_NOT_FOUND",
                )

        print(
            "[PASS] Missing artifact returns "
            "HTTP 404 across retrieval endpoints"
        )

    def test_14_missing_artifact_version(self):

        base_url = (
            f"{ARTIFACTS_URL}/{ARTIFACT_ID}/999999"
        )

        for suffix in ("", "/code", "/download"):

            with self.subTest(suffix=suffix):

                response = self.client.get(
                    base_url + suffix
                )

                self.assert_status(response, 404)

                self.assert_error_code(
                    response,
                    "RESOURCE_NOT_FOUND",
                )

        print(
            "[PASS] Missing artifact revision "
            "returns HTTP 404"
        )

    def test_15_invalid_artifact_uuid(self):

        urls = (
            f"{ARTIFACTS_URL}/invalid-uuid/versions",
            f"{ARTIFACTS_URL}/invalid-uuid/1",
            f"{ARTIFACTS_URL}/invalid-uuid/1/code",
            f"{ARTIFACTS_URL}/invalid-uuid/1/download",
        )

        for url in urls:

            with self.subTest(url=url):

                response = self.client.get(url)

                self.assert_status(response, 422)

        print(
            "[PASS] Invalid artifact UUID rejected"
        )

    def test_16_invalid_artifact_version(self):

        for version in (0, -1, "invalid"):

            for suffix in ("", "/code", "/download"):

                with self.subTest(
                    version=version,
                    suffix=suffix,
                ):

                    response = self.client.get(
                        f"{ARTIFACTS_URL}/"
                        f"{ARTIFACT_ID}/"
                        f"{version}{suffix}"
                    )

                    self.assert_status(
                        response,
                        422,
                    )

        print(
            "[PASS] Invalid artifact versions rejected"
        )

    # ==================================================
    # IDEMPOTENCY
    # ==================================================

    def test_17_generation_preserves_version_history(self):

        before_response = self.client.get(
            VERSIONS_URL
        )

        self.assert_status(
            before_response,
            200,
        )

        before = before_response.json()

        response = self.client.post(
            GENERATE_URL,
            json=self.generation_payload(),
        )

        self.assert_status(response, 200)

        self.assertFalse(
            response.json()["created"]
        )

        after_response = self.client.get(
            VERSIONS_URL
        )

        self.assert_status(
            after_response,
            200,
        )

        self.assertEqual(
            before,
            after_response.json(),
        )

        print(
            "[PASS] Duplicate generation does not "
            "create another artifact revision"
        )

    # ==================================================
    # OPENAPI REGISTRATION
    # ==================================================

    def test_18_openapi_registration(self):

        response = self.client.get(
            "/openapi.json"
        )

        self.assert_status(response, 200)

        paths = response.json()["paths"]

        expected_endpoints = (
            (
                "/api/transformations/generate",
                "post",
            ),
            (
                "/api/artifacts",
                "get",
            ),
            (
                "/api/artifacts/{artifact_id}/versions",
                "get",
            ),
            (
                "/api/artifacts/{artifact_id}/{version}",
                "get",
            ),
            (
                "/api/artifacts/{artifact_id}/{version}/code",
                "get",
            ),
            (
                "/api/artifacts/{artifact_id}/{version}/download",
                "get",
            ),
        )

        for path, method in expected_endpoints:

            with self.subTest(
                path=path,
                method=method,
            ):

                self.assertIn(
                    path,
                    paths,
                )

                self.assertIn(
                    method,
                    paths[path],
                )

        print(
            "[PASS] All six endpoints registered "
            "in OpenAPI"
        )


# ==================================================
# ENTRY POINT
# ==================================================


if __name__ == "__main__":

    unittest.main(verbosity=2)
