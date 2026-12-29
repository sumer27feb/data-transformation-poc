
import hashlib
import tempfile
import unittest

from pathlib import Path
from uuid import UUID, uuid4

from botocore.exceptions import ClientError

from app.models.job_execution import (
    ExecutionStatus,
    JobExecution,
)

from app.services.s3_service import S3Service

from app.services.artifact_service import (
    get_artifact,
    get_artifact_code,
)

from app.execution.workspace_manager import (
    WorkspaceManager,
    WorkspaceConflictError,
    WorkspaceIntegrityError,
    WorkspaceNotFoundError,
    WorkspaceStorageError,
    WorkspaceCleanupError,
)

from test_job_execution import make_execution


# ============================================================
# Integration test configuration
# ============================================================

ARTIFACT_ID = UUID(
    "de1bee80-15e7-58b5-962c-023000841749"
)

ARTIFACT_VERSION = 1

ARTIFACT_CHECKSUM = (
    "5f994e317998f98dc89e2fe5653c7f29c0"
    "d528c5c3c338b5868cb538ad754b5f"
)


# ============================================================
# Test helpers
# ============================================================

def calculate_checksum(path: Path) -> str:

    digest = hashlib.sha256()

    with path.open("rb") as file:

        while chunk := file.read(1024 * 1024):

            digest.update(chunk)

    return digest.hexdigest()


# ============================================================
# Workspace integration tests
# ============================================================

class WorkspaceManagerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        cls.s3 = S3Service()

        cls.artifact = get_artifact(
            artifact_id=ARTIFACT_ID,
            version=ARTIFACT_VERSION,
        )

        if cls.artifact.checksum != ARTIFACT_CHECKSUM:

            raise RuntimeError(
                "Unexpected artifact checksum. "
                "Verify the test artifact revision."
            )

        cls.temp_directory = tempfile.TemporaryDirectory(
            prefix="workspace_tests_"
        )

        cls.addClassCleanup(
            cls.temp_directory.cleanup
        )

        cls.workspace_root = (
            Path(cls.temp_directory.name)
            / "execution_workspace"
        )

        cls.manager = WorkspaceManager(
            s3_service=cls.s3,
            workspace_root=cls.workspace_root,
        )

        # Discover an existing NDJSON source.
        # Prefer the complex healthcare test dataset.

        sources = cls.s3.list_source_files()

        candidates = sorted(
            item["key"]
            for item in sources
            if item["key"].lower().endswith(".ndjson")
            and item["size_bytes"] > 0
        )

        if not candidates:

            raise RuntimeError(
                "No nonempty NDJSON source files "
                "were found in S3."
            )

        preferred = [

            key

            for key in candidates

            if key.rsplit("/", 1)[-1]
            == "complex_healthcare_raw_test.ndjson"
        ]

        if not preferred:

            preferred = [

                key

                for key in candidates

                if "complex" in key.lower()
            ]

        cls.input_key = (
            preferred[0]
            if preferred
            else candidates[0]
        )

        cls.input_metadata = (
            cls.manager.inspect_input(
                cls.input_key
            )
        )

        cls.artifact_key = (
            f"{cls.manager.artifact_prefix}"
            f"{ARTIFACT_ID}/"
            f"v{ARTIFACT_VERSION}/"
            "transformation.py"
        )

        cls.artifact_object = cls.s3.head_object(
            cls.artifact_key
        )

        print("\nWorkspace integration test configuration")

        print(f"Bucket: {cls.s3.bucket}")

        print(f"Artifact: {ARTIFACT_ID}")

        print(f"Artifact version: {ARTIFACT_VERSION}")

        print(f"Artifact size: {cls.artifact.size_bytes}")

        print(f"Input key: {cls.input_key}")

        print(
            f"Input size: "
            f"{cls.input_metadata.size_bytes}"
        )

        print(f"Workspace root: {cls.workspace_root}")

        print()

    # --------------------------------------------------------
    # Fixture construction
    # --------------------------------------------------------

    def make_job(
        self,
        status=ExecutionStatus.PREPARING,
        changes=None,
    ):

        data = make_execution(status)

        data["artifact"] = {
            "artifact_id": ARTIFACT_ID,
            "version": ARTIFACT_VERSION,
        }

        data["artifact_checksum"] = (
            self.artifact.checksum
        )

        data["source"] = (
            self.artifact.source.model_dump()
        )

        data["target"] = (
            self.artifact.target.model_dump()
        )

        data["mapping"] = (
            self.artifact.mapping.model_dump()
        )

        data["input"] = (
            self.input_metadata.model_dump()
        )

        data["runtime"]["spark_version"] = (
            self.artifact.spark_version
        )

        if changes is not None:

            changes(data)

        execution = JobExecution.model_validate(
            data
        )

        self.addCleanup(
            self.manager.cleanup_workspace,
            execution.execution_id,
        )

        return execution

    def create_workspace(self):

        execution_id = uuid4()

        workspace = self.manager.create_workspace(
            execution_id
        )

        self.addCleanup(
            self.manager.cleanup_workspace,
            execution_id,
        )

        return workspace

    # ========================================================
    # S3 metadata tests
    # ========================================================

    def test_head_object_metadata(self):

        metadata = self.s3.head_object(
            self.input_key
        )

        self.assertEqual(
            metadata["bucket"],
            self.s3.bucket,
        )

        self.assertEqual(
            metadata["key"],
            self.input_key,
        )

        self.assertGreater(
            metadata["size_bytes"],
            0,
        )

        self.assertTrue(metadata["etag"])

        self.assertIsNotNone(
            metadata["last_modified"].tzinfo
        )

    def test_inspect_input(self):

        source = self.manager.inspect_input(
            self.input_key
        )

        self.assertEqual(
            source,
            self.input_metadata,
        )

        self.assertIsNone(source.checksum)

    def test_missing_input(self):

        missing_key = (
            f"{self.manager.raw_prefix}"
            f"missing_{uuid4()}.ndjson"
        )

        with self.assertRaises(
            WorkspaceNotFoundError
        ):

            self.manager.inspect_input(
                missing_key
            )

    # ========================================================
    # S3 streaming download tests
    # ========================================================

    def test_streaming_download(self):

        workspace = self.create_workspace()

        result = self.s3.download_object(
            key=self.input_key,
            destination=workspace.input_path,
            expected_etag=self.input_metadata.etag,
            expected_size_bytes=(
                self.input_metadata.size_bytes
            ),
            version_id=(
                self.input_metadata.version_id
            ),
            chunk_size=17,
        )

        self.assertTrue(
            workspace.input_path.is_file()
        )

        self.assertEqual(
            result["size_bytes"],
            self.input_metadata.size_bytes,
        )

        self.assertEqual(
            result["checksum"],
            calculate_checksum(
                workspace.input_path
            ),
        )

        self.assertEqual(
            result["etag"],
            self.input_metadata.etag,
        )

        self.assertEqual(
            list(workspace.input_dir.iterdir()),
            [workspace.input_path],
        )

    def test_download_stale_etag(self):

        workspace = self.create_workspace()

        with self.assertRaises(ClientError) as error:

            self.s3.download_object(
                key=self.input_key,
                destination=workspace.input_path,
                expected_etag='"invalid-etag"',
                expected_size_bytes=(
                    self.input_metadata.size_bytes
                ),
                version_id=(
                    self.input_metadata.version_id
                ),
            )

        self.assertEqual(
            error.exception.response[
                "ResponseMetadata"
            ]["HTTPStatusCode"],
            412,
        )

        self.assertFalse(
            workspace.input_path.exists()
        )

        self.assertEqual(
            list(workspace.input_dir.iterdir()),
            [],
        )

    def test_download_size_mismatch(self):

        workspace = self.create_workspace()

        with self.assertRaises(ValueError):

            self.s3.download_object(
                key=self.input_key,
                destination=workspace.input_path,
                expected_etag=self.input_metadata.etag,
                expected_size_bytes=(
                    self.input_metadata.size_bytes + 1
                ),
                version_id=(
                    self.input_metadata.version_id
                ),
            )

        self.assertEqual(
            list(workspace.input_dir.iterdir()),
            [],
        )

    def test_download_checksum_mismatch(self):

        workspace = self.create_workspace()

        with self.assertRaises(ValueError):

            self.s3.download_object(
                key=self.artifact_key,
                destination=workspace.artifact_path,
                expected_etag=(
                    self.artifact_object["etag"]
                ),
                expected_size_bytes=(
                    self.artifact.size_bytes
                ),
                version_id=(
                    self.artifact_object["version_id"]
                ),
                expected_checksum="0" * 64,
            )

        self.assertFalse(
            workspace.artifact_path.exists()
        )

        self.assertEqual(
            list(workspace.artifact_dir.iterdir()),
            [],
        )

    def test_download_existing_destination(self):

        workspace = self.create_workspace()

        workspace.input_path.write_bytes(
            b"existing content"
        )

        with self.assertRaises(FileExistsError):

            self.s3.download_object(
                key=self.input_key,
                destination=workspace.input_path,
                expected_etag=self.input_metadata.etag,
                expected_size_bytes=(
                    self.input_metadata.size_bytes
                ),
            )

        self.assertEqual(
            workspace.input_path.read_bytes(),
            b"existing content",
        )

    def test_invalid_download_parameters(self):

        workspace = self.create_workspace()

        valid_parameters = {
            "key": self.input_key,
            "destination": workspace.input_path,
            "expected_etag": self.input_metadata.etag,
            "expected_size_bytes": (
                self.input_metadata.size_bytes
            ),
        }

        invalid_parameters = [

            {"key": ""},

            {"key": "raw/"},

            {"expected_etag": "*"},

            {"expected_etag": ""},

            {"expected_size_bytes": -1},

            {"expected_size_bytes": True},

            {"chunk_size": 0},

            {"chunk_size": -1},

            {"expected_checksum": "invalid"},

            {"expected_checksum": "A" * 64},
        ]

        for changes in invalid_parameters:

            with self.subTest(changes=changes):

                parameters = {
                    **valid_parameters,
                    **changes,
                }

                with self.assertRaises(ValueError):

                    self.s3.download_object(
                        **parameters
                    )

        self.assertEqual(
            list(workspace.input_dir.iterdir()),
            [],
        )

    # ========================================================
    # Workspace lifecycle tests
    # ========================================================

    def test_workspace_creation(self):

        workspace = self.create_workspace()

        self.assertTrue(workspace.root.is_dir())

        expected_directories = {
            "artifact",
            "input",
            "results",
            "consolidated",
            "logs",
        }

        actual_directories = {

            path.name

            for path in workspace.root.iterdir()

            if path.is_dir()
        }

        self.assertEqual(
            actual_directories,
            expected_directories,
        )

        self.assertFalse(
            workspace.output_root.exists()
        )

        self.assertFalse(
            workspace.artifact_path.exists()
        )

        self.assertFalse(
            workspace.input_path.exists()
        )

    def test_workspace_retrieval(self):

        workspace = self.create_workspace()

        retrieved = self.manager.get_workspace(
            str(workspace.execution_id)
        )

        self.assertEqual(
            workspace,
            retrieved,
        )

    def test_duplicate_workspace_rejected(self):

        workspace = self.create_workspace()

        with self.assertRaises(
            WorkspaceConflictError
        ):

            self.manager.create_workspace(
                workspace.execution_id
            )

    def test_missing_workspace(self):

        with self.assertRaises(
            WorkspaceNotFoundError
        ):

            self.manager.get_workspace(
                uuid4()
            )

    def test_missing_workspace_subdirectory(self):

        workspace = self.create_workspace()

        workspace.input_dir.rmdir()

        with self.assertRaises(
            WorkspaceNotFoundError
        ):

            self.manager.get_workspace(
                workspace.execution_id
            )

    def test_workspace_isolation(self):

        first = self.create_workspace()

        second = self.create_workspace()

        self.assertNotEqual(
            first.root,
            second.root,
        )

        first.input_path.write_bytes(
            b"first execution"
        )

        second.input_path.write_bytes(
            b"second execution"
        )

        self.manager.cleanup_workspace(
            first.execution_id
        )

        self.assertFalse(first.root.exists())

        self.assertEqual(
            second.input_path.read_bytes(),
            b"second execution",
        )

    def test_workspace_exists(self):

        execution_id = uuid4()

        self.assertFalse(
            self.manager.workspace_exists(
                execution_id
            )
        )

        workspace = self.create_workspace()

        self.assertTrue(
            self.manager.workspace_exists(
                workspace.execution_id
            )
        )

    def test_invalid_execution_id(self):

        invalid_ids = [
            "../outside",
            "../../outside",
            "invalid",
            "",
        ]

        for execution_id in invalid_ids:

            with self.subTest(
                execution_id=execution_id
            ):

                with self.assertRaises(ValueError):

                    self.manager.create_workspace(
                        execution_id
                    )

    # ========================================================
    # Input validation tests
    # ========================================================

    def test_invalid_input_keys(self):

        prefix = self.manager.raw_prefix

        invalid_keys = [
            "",
            prefix,
            prefix + "file.csv",
            prefix + "file.json",
            prefix + "file.parquet",
            prefix + "../file.ndjson",
            prefix + "./file.ndjson",
            prefix + "folder//file.ndjson",
            prefix + "folder\\file.ndjson",
            "metadata/file.ndjson",
            "processed/file.ndjson",
        ]

        for key in invalid_keys:

            with self.subTest(key=key):

                with self.assertRaises(
                    WorkspaceIntegrityError
                ):

                    self.manager.inspect_input(
                        key
                    )

    # ========================================================
    # Artifact staging tests
    # ========================================================

    def test_stage_artifact(self):

        execution = self.make_job()

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        result = self.manager.stage_artifact(
            execution,
            workspace,
        )

        self.assertTrue(
            workspace.artifact_path.is_file()
        )

        self.assertEqual(
            result["checksum"],
            self.artifact.checksum,
        )

        self.assertEqual(
            result["size_bytes"],
            self.artifact.size_bytes,
        )

        self.assertEqual(
            calculate_checksum(
                workspace.artifact_path
            ),
            self.artifact.checksum,
        )

        self.assertEqual(
            len(
                workspace.artifact_path
                .read_text(encoding="utf-8")
                .splitlines()
            ),
            self.artifact.line_count,
        )

    def test_artifact_matches_existing_service(self):

        execution = self.make_job()

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        self.manager.stage_artifact(
            execution,
            workspace,
        )

        existing_code = get_artifact_code(
            artifact_id=ARTIFACT_ID,
            version=ARTIFACT_VERSION,
        )

        self.assertEqual(
            workspace.artifact_path.read_bytes(),
            existing_code.encode("utf-8"),
        )

    def test_artifact_checksum_provenance_mismatch(self):

        execution = self.make_job(
            changes=lambda data: data.update(
                artifact_checksum="0" * 64
            )
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

        self.assertFalse(
            workspace.artifact_path.exists()
        )

    def test_artifact_source_provenance_mismatch(self):

        def changes(data):

            data["source"]["source_id"] = uuid4()

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    def test_artifact_target_provenance_mismatch(self):

        def changes(data):

            data["target"]["target_id"] = uuid4()

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    def test_artifact_mapping_provenance_mismatch(self):

        def changes(data):

            data["mapping"]["mapping_id"] = uuid4()

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    def test_artifact_spark_version_mismatch(self):

        def changes(data):

            data["runtime"]["spark_version"] = "9.9.9"

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    def test_missing_artifact_revision(self):

        def changes(data):

            data["artifact"]["artifact_id"] = uuid4()

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceNotFoundError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    def test_duplicate_artifact_staging(self):

        execution = self.make_job()

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        self.manager.stage_artifact(
            execution,
            workspace,
        )

        with self.assertRaises(
            WorkspaceConflictError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    # ========================================================
    # Input staging tests
    # ========================================================

    def test_stage_input(self):

        execution = self.make_job()

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        result = self.manager.stage_input(
            execution,
            workspace,
        )

        self.assertTrue(
            workspace.input_path.is_file()
        )

        self.assertEqual(
            workspace.input_path.stat().st_size,
            execution.input.size_bytes,
        )

        self.assertEqual(
            result["checksum"],
            calculate_checksum(
                workspace.input_path
            ),
        )

        # Staging must not mutate the execution model.

        self.assertIsNone(
            execution.input.checksum
        )

    def test_input_bucket_mismatch(self):

        def changes(data):

            data["input"]["bucket"] = (
                "incorrect-bucket"
            )

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_input(
                execution,
                workspace,
            )

    def test_input_etag_mismatch(self):

        def changes(data):

            data["input"]["etag"] = '"invalid-etag"'

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_input(
                execution,
                workspace,
            )

        self.assertFalse(
            workspace.input_path.exists()
        )

    def test_input_size_mismatch(self):

        def changes(data):

            data["input"]["size_bytes"] += 1

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_input(
                execution,
                workspace,
            )

    def test_input_checksum_mismatch(self):

        def changes(data):

            data["input"]["checksum"] = "0" * 64

        execution = self.make_job(
            changes=changes
        )

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_input(
                execution,
                workspace,
            )

        self.assertEqual(
            list(workspace.input_dir.iterdir()),
            [],
        )

    def test_duplicate_input_staging(self):

        execution = self.make_job()

        workspace = self.manager.create_workspace(
            execution.execution_id
        )

        self.manager.stage_input(
            execution,
            workspace,
        )

        with self.assertRaises(
            WorkspaceConflictError
        ):

            self.manager.stage_input(
                execution,
                workspace,
            )

    # ========================================================
    # Complete staging tests
    # ========================================================

    def test_prepare_complete_execution(self):

        execution = self.make_job()

        staged = self.manager.prepare_execution(
            execution
        )

        workspace = staged.workspace

        self.assertEqual(
            workspace.execution_id,
            execution.execution_id,
        )

        self.assertTrue(
            workspace.artifact_path.is_file()
        )

        self.assertTrue(
            workspace.input_path.is_file()
        )

        self.assertEqual(
            staged.artifact_checksum,
            self.artifact.checksum,
        )

        self.assertEqual(
            staged.artifact_size_bytes,
            self.artifact.size_bytes,
        )

        self.assertEqual(
            staged.input_size_bytes,
            execution.input.size_bytes,
        )

        self.assertEqual(
            staged.input_checksum,
            calculate_checksum(
                workspace.input_path
            ),
        )

        self.assertFalse(
            workspace.output_root.exists()
        )

        self.assertEqual(
            list(workspace.results_dir.iterdir()),
            [],
        )

        self.assertEqual(
            list(workspace.consolidated_dir.iterdir()),
            [],
        )

        self.assertEqual(
            list(workspace.logs_dir.iterdir()),
            [],
        )

        self.assertEqual(
            list(workspace.root.rglob("*.part")),
            [],
        )

        print(
            "\nVerified complete staging:"
        )

        print(
            f"  Artifact SHA-256: "
            f"{staged.artifact_checksum}"
        )

        print(
            f"  Input SHA-256: "
            f"{staged.input_checksum}"
        )

        print(
            f"  Artifact bytes: "
            f"{staged.artifact_size_bytes}"
        )

        print(
            f"  Input bytes: "
            f"{staged.input_size_bytes}"
        )

    def test_queued_execution_cannot_stage(self):

        execution = self.make_job(
            status=ExecutionStatus.QUEUED
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.prepare_execution(
                execution
            )

        self.assertFalse(
            self.manager.workspace_exists(
                execution.execution_id
            )
        )

    def test_cancel_requested_execution_cannot_stage(self):

        execution = self.make_job(
            changes=lambda data: data.update(
                cancel_requested=True
            )
        )

        with self.assertRaises(
            WorkspaceConflictError
        ):

            self.manager.prepare_execution(
                execution
            )

        self.assertFalse(
            self.manager.workspace_exists(
                execution.execution_id
            )
        )

    def test_workspace_identity_mismatch(self):

        execution = self.make_job()

        workspace = self.create_workspace()

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.stage_artifact(
                execution,
                workspace,
            )

    def test_duplicate_preparation_rejected(self):

        execution = self.make_job()

        self.manager.prepare_execution(
            execution
        )

        with self.assertRaises(
            WorkspaceConflictError
        ):

            self.manager.prepare_execution(
                execution
            )

    def test_partial_preparation_retained(self):

        def changes(data):

            data["input"]["etag"] = '"invalid-etag"'

        execution = self.make_job(
            changes=changes
        )

        with self.assertRaises(
            WorkspaceIntegrityError
        ):

            self.manager.prepare_execution(
                execution
            )

        workspace = self.manager.get_workspace(
            execution.execution_id
        )

        self.assertTrue(
            workspace.artifact_path.exists()
        )

        self.assertFalse(
            workspace.input_path.exists()
        )

        self.assertEqual(
            list(workspace.input_dir.iterdir()),
            [],
        )

    # ========================================================
    # Workspace cleanup tests
    # ========================================================

    def test_cleanup_complete_workspace(self):

        execution = self.make_job()

        staged = self.manager.prepare_execution(
            execution
        )

        workspace = staged.workspace

        workspace.output_root.mkdir()

        workspace.accepted_dir.mkdir()

        (
            workspace.accepted_dir / "part-00000.json"
        ).write_text(
            '{"test":true}\n',
            encoding="utf-8",
        )

        workspace.log_path.write_text(
            "Test execution log",
            encoding="utf-8",
        )

        removed = self.manager.cleanup_workspace(
            execution.execution_id
        )

        self.assertTrue(removed)

        self.assertFalse(
            workspace.root.exists()
        )

        self.assertTrue(
            self.workspace_root.exists()
        )

    def test_cleanup_missing_workspace(self):

        self.assertFalse(
            self.manager.cleanup_workspace(
                uuid4()
            )
        )

    def test_cleanup_idempotency(self):

        workspace = self.create_workspace()

        self.assertTrue(
            self.manager.cleanup_workspace(
                workspace.execution_id
            )
        )

        self.assertFalse(
            self.manager.cleanup_workspace(
                workspace.execution_id
            )
        )

    def test_cleanup_does_not_delete_parent_files(self):

        workspace = self.create_workspace()

        sentinel = (
            self.workspace_root
            / f"sentinel_{uuid4()}.txt"
        )

        sentinel.write_text(
            "Do not delete",
            encoding="utf-8",
        )

        self.addCleanup(
            sentinel.unlink,
            missing_ok=True,
        )

        self.manager.cleanup_workspace(
            workspace.execution_id
        )

        self.assertEqual(
            sentinel.read_text(
                encoding="utf-8"
            ),
            "Do not delete",
        )

    def test_cleanup_rejects_filesystem_link(self):

        workspace = self.create_workspace()

        sentinel = (
            self.workspace_root
            / f"outside_{uuid4()}.txt"
        )

        sentinel.write_text(
            "Outside workspace",
            encoding="utf-8",
        )

        self.addCleanup(
            sentinel.unlink,
            missing_ok=True,
        )

        link = workspace.input_dir / "link.txt"

        try:

            link.symlink_to(sentinel)

        except (OSError, NotImplementedError):

            self.skipTest(
                "Symbolic link creation is unavailable "
                "in this environment."
            )

        self.addCleanup(
            link.unlink,
            missing_ok=True,
        )

        with self.assertRaises(
            WorkspaceCleanupError
        ):

            self.manager.cleanup_workspace(
                workspace.execution_id
            )

        self.assertTrue(
            sentinel.exists()
        )

        self.assertTrue(
            workspace.root.exists()
        )

    def test_cleanup_rejects_non_directory(self):

        execution_id = uuid4()

        self.workspace_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        path = (
            self.workspace_root
            / str(execution_id)
        )

        path.write_text(
            "Unexpected file",
            encoding="utf-8",
        )

        self.addCleanup(
            path.unlink,
            missing_ok=True,
        )

        with self.assertRaises(
            WorkspaceCleanupError
        ):

            self.manager.cleanup_workspace(
                execution_id
            )


# ============================================================
# Entry point
# ============================================================

if __name__ == "__main__":

    unittest.main(
        verbosity=2
    )
