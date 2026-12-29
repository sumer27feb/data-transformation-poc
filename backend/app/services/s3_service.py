
from typing import Any
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import boto3
import json
import hashlib
import base64

from app.core.config import (
    AWS_PROFILE,
    AWS_REGION,
    S3_BUCKET_NAME,
    S3_RAW_PREFIX,
)


class S3Service:

    def __init__(self):
        self.session = boto3.Session(
            profile_name=AWS_PROFILE,
            region_name=AWS_REGION
        )

        self.client = self.session.client("s3")
        self.bucket = S3_BUCKET_NAME

    # --------------------------------------------------
    # List raw source files
    # --------------------------------------------------

    def list_source_files(self):

        paginator = self.client.get_paginator(
            "list_objects_v2"
        )

        files = []

        for page in paginator.paginate(
            Bucket=self.bucket,
            Prefix=S3_RAW_PREFIX
        ):

            for obj in page.get("Contents", []):

                key = obj["Key"]

                if key.endswith("/"):
                    continue

                files.append({
                    "name": key.rsplit("/", 1)[-1],
                    "key": key,
                    "size_bytes": obj["Size"],
                    "last_modified": obj[
                        "LastModified"
                    ].isoformat()
                })

        return files

    # --------------------------------------------------
    # Preview raw source records
    # --------------------------------------------------

    def preview_source(
        self,
        key: str,
        limit: int = 5
    ):

        if not key.startswith(S3_RAW_PREFIX):
            raise ValueError("Invalid source path")

        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key
        )

        records = []

        with closing(response["Body"]) as body:

            for line in body.iter_lines():

                if not line.strip():
                    continue

                record = json.loads(line)

                if not isinstance(record, dict):
                    raise ValueError(
                        "Expected a JSON object"
                    )

                records.append(record)

                if len(records) >= limit:
                    break

        return records

    # --------------------------------------------------
    # Write immutable JSON object
    # --------------------------------------------------

    def write_json(
        self,
        key: str,
        data: dict[str, Any]
    ) -> None:

        body = json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        ).encode("utf-8")

        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            IfNoneMatch="*"
        )

    # --------------------------------------------------
    # Read JSON object
    # --------------------------------------------------

    def read_json(
        self,
        key: str
    ) -> dict[str, Any]:

        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key
        )

        with closing(response["Body"]) as body:

            data = json.loads(
                body.read()
            )

        if not isinstance(data, dict):

            raise ValueError(
                "Expected a JSON object"
            )

        return data

    # --------------------------------------------------
    # Write immutable UTF-8 text object
    # --------------------------------------------------

    def write_text(
        self,
        key: str,
        content: str,
        *,
        content_type: str = "text/plain; charset=utf-8"
    ) -> None:

        if not key or key.endswith("/"):

            raise ValueError(
                "Expected a valid S3 object key"
            )

        if not isinstance(content, str):

            raise TypeError(
                "Expected text content as a string"
            )

        body = content.encode("utf-8")

        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
            IfNoneMatch="*"
        )

    # --------------------------------------------------
    # Read UTF-8 text object
    # --------------------------------------------------

    def read_text(
        self,
        key: str
    ) -> str:

        if not key or key.endswith("/"):

            raise ValueError(
                "Expected a valid S3 object key"
            )

        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key
        )

        with closing(response["Body"]) as body:

            content = body.read()

        return content.decode("utf-8")

    # --------------------------------------------------
    # List object keys under a prefix
    # --------------------------------------------------

    def list_object_keys(
        self,
        prefix: str
    ) -> list[str]:

        paginator = self.client.get_paginator(
            "list_objects_v2"
        )

        keys = []

        for page in paginator.paginate(
            Bucket=self.bucket,
            Prefix=prefix
        ):

            for obj in page.get("Contents", []):

                key = obj["Key"]

                if key.endswith("/"):
                    continue

                keys.append(key)

        return keys

    # --------------------------------------------------
    # Create JSON object and return its ETag
    # --------------------------------------------------

    def create_json(
        self,
        key: str,
        data: dict[str, Any]
    ) -> str:

        if not key or key.endswith("/"):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        if not isinstance(data, dict):
            raise TypeError(
                "Expected a JSON object"
            )

        body = json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        ).encode("utf-8")

        response = self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            IfNoneMatch="*"
        )

        return response["ETag"]

    # --------------------------------------------------
    # Read JSON object with its ETag
    # --------------------------------------------------

    def read_json_with_etag(
        self,
        key: str
    ) -> tuple[dict[str, Any], str]:

        if not key or key.endswith("/"):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key
        )

        with closing(response["Body"]) as body:

            data = json.loads(
                body.read()
            )

        if not isinstance(data, dict):
            raise ValueError(
                "Expected a JSON object"
            )

        return data, response["ETag"]

    # --------------------------------------------------
    # Conditionally update an existing JSON object
    # --------------------------------------------------

    def update_json(
        self,
        key: str,
        data: dict[str, Any],
        *,
        expected_etag: str
    ) -> str:

        if not key or key.endswith("/"):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        if not isinstance(data, dict):
            raise TypeError(
                "Expected a JSON object"
            )

        if (
            not isinstance(expected_etag, str)
            or not expected_etag.strip()
            or expected_etag.strip() == "*"
        ):
            raise ValueError(
                "Expected a specific S3 object ETag"
            )

        body = json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        ).encode("utf-8")

        response = self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            IfMatch=expected_etag
        )

        return response["ETag"]

    # --------------------------------------------------
    # Retrieve S3 object metadata
    # --------------------------------------------------

    def head_object(
        self,
        key: str,
        *,
        version_id: str | None = None
    ) -> dict[str, Any]:

        if not key or key.endswith("/"):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        request = {
            "Bucket": self.bucket,
            "Key": key
        }

        if version_id is not None:
            request["VersionId"] = version_id

        response = self.client.head_object(
            **request
        )

        return {
            "bucket": self.bucket,
            "key": key,
            "size_bytes": response["ContentLength"],
            "etag": response["ETag"],
            "version_id": response.get("VersionId"),
            "last_modified": response["LastModified"],
            "content_type": response.get("ContentType")
        }

    # --------------------------------------------------
    # Stream S3 object to local disk
    # --------------------------------------------------

    def download_object(
        self,
        key: str,
        destination: Path | str,
        *,
        expected_etag: str,
        expected_size_bytes: int,
        version_id: str | None = None,
        expected_checksum: str | None = None,
        chunk_size: int = 1024 * 1024
    ) -> dict[str, Any]:

        if not key or key.endswith("/"):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        if (
            not isinstance(expected_etag, str)
            or not expected_etag.strip()
            or expected_etag.strip() == "*"
        ):
            raise ValueError(
                "Expected a specific S3 object ETag"
            )

        if (
            type(expected_size_bytes) is not int
            or expected_size_bytes < 0
        ):
            raise ValueError(
                "Expected size must be a non-negative integer"
            )

        if (
            type(chunk_size) is not int
            or chunk_size <= 0
        ):
            raise ValueError(
                "Chunk size must be a positive integer"
            )

        if expected_checksum is not None:

            if (
                not isinstance(expected_checksum, str)
                or len(expected_checksum) != 64
                or any(
                    char not in "0123456789abcdef"
                    for char in expected_checksum
                )
            ):
                raise ValueError(
                    "Expected a lowercase SHA-256 checksum"
                )

        destination = Path(destination)

        if not destination.parent.is_dir():
            raise FileNotFoundError(
                f"Destination directory does not exist: "
                f"{destination.parent}"
            )

        if destination.exists() or destination.is_symlink():
            raise FileExistsError(
                f"Destination already exists: {destination}"
            )

        temporary_path = destination.with_name(
            f".{destination.name}.{uuid4().hex}.part"
        )

        request = {
            "Bucket": self.bucket,
            "Key": key,
            "IfMatch": expected_etag
        }

        if version_id is not None:
            request["VersionId"] = version_id

        checksum = hashlib.sha256()

        downloaded_bytes = 0

        temporary_created = False

        try:

            response = self.client.get_object(
                **request
            )

            with closing(response["Body"]) as body:

                if response["ETag"] != expected_etag:
                    raise ValueError(
                        "Downloaded object ETag does not "
                        "match the expected ETag"
                    )

                if (
                    version_id is not None
                    and response.get("VersionId")
                    != version_id
                ):
                    raise ValueError(
                        "Downloaded object version does not "
                        "match the expected version"
                    )

                if (
                    response["ContentLength"]
                    != expected_size_bytes
                ):
                    raise ValueError(
                        "S3 object size does not match "
                        "the expected size"
                    )

                with temporary_path.open("xb") as output:

                    temporary_created = True

                    for chunk in body.iter_chunks(
                        chunk_size=chunk_size
                    ):

                        if not chunk:
                            continue

                        downloaded_bytes += len(chunk)

                        if (
                            downloaded_bytes
                            > expected_size_bytes
                        ):
                            raise ValueError(
                                "Downloaded content exceeds "
                                "the expected size"
                            )

                        output.write(chunk)

                        checksum.update(chunk)

            if downloaded_bytes != expected_size_bytes:
                raise ValueError(
                    f"Incomplete download: expected "
                    f"{expected_size_bytes} bytes, "
                    f"received {downloaded_bytes}"
                )

            actual_checksum = checksum.hexdigest()

            if (
                expected_checksum is not None
                and actual_checksum != expected_checksum
            ):
                raise ValueError(
                    "Downloaded content SHA-256 checksum "
                    "does not match the expected checksum"
                )

            # Publish the verified file without replacing
            # an existing destination.

            destination.hardlink_to(
                temporary_path
            )

            return {
                "path": destination,
                "size_bytes": downloaded_bytes,
                "checksum": actual_checksum,
                "etag": response["ETag"],
                "version_id": response.get("VersionId")
            }

        finally:

            if temporary_created:

                temporary_path.unlink(
                    missing_ok=True
                )

    # ==================================================
    # R5.4 — File upload and integrity verification
    # ==================================================

    # --------------------------------------------------
    # Stream local file to an immutable S3 object
    # --------------------------------------------------

    def upload_file(
        self,
        key: str,
        source: Path | str,
        *,
        content_type: str = "application/octet-stream",
        expected_size_bytes: int | None = None,
        expected_checksum: str | None = None,
        chunk_size: int = 1024 * 1024
    ) -> dict[str, Any]:

        # Validate destination object key.

        if (
            not isinstance(key, str)
            or not key.strip()
            or key.endswith("/")
        ):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        # Validate content type.

        if (
            not isinstance(content_type, str)
            or not content_type.strip()
        ):
            raise ValueError(
                "Expected a valid content type"
            )

        # Validate expected file size.

        if expected_size_bytes is not None:

            if (
                type(expected_size_bytes) is not int
                or expected_size_bytes < 0
            ):
                raise ValueError(
                    "Expected size must be "
                    "a non-negative integer"
                )

        # Validate expected checksum.

        if expected_checksum is not None:

            if (
                not isinstance(expected_checksum, str)
                or len(expected_checksum) != 64
                or any(
                    char not in "0123456789abcdef"
                    for char in expected_checksum
                )
            ):
                raise ValueError(
                    "Expected a lowercase SHA-256 checksum"
                )

        # Validate streaming chunk size.

        if (
            type(chunk_size) is not int
            or chunk_size <= 0
        ):
            raise ValueError(
                "Chunk size must be a positive integer"
            )

        source = Path(source)

        if not source.is_file():
            raise FileNotFoundError(
                f"Source file does not exist: {source}"
            )

        if source.is_symlink():
            raise ValueError(
                "Source file cannot be a symbolic link"
            )

        initial_size = source.stat().st_size

        # Single-request S3 PUT limit.
        # Multipart uploads are not used in this POC.

        max_single_upload_size = (
            5 * 1024 ** 3
        )

        if initial_size > max_single_upload_size:
            raise ValueError(
                "File exceeds the supported "
                "single-request upload limit"
            )

        if (
            expected_size_bytes is not None
            and initial_size != expected_size_bytes
        ):
            raise ValueError(
                "Local file size does not match "
                "the expected size"
            )

        checksum = hashlib.sha256()

        actual_size = 0

        with source.open("rb") as file:

            # Calculate the checksum without loading
            # the entire file into memory.

            while True:

                chunk = file.read(
                    chunk_size
                )

                if not chunk:
                    break

                actual_size += len(chunk)

                if actual_size > max_single_upload_size:
                    raise ValueError(
                        "File exceeds the supported "
                        "single-request upload limit"
                    )

                checksum.update(chunk)

            if actual_size != initial_size:
                raise ValueError(
                    "Local file size changed "
                    "during checksum calculation"
                )

            if (
                expected_size_bytes is not None
                and actual_size != expected_size_bytes
            ):
                raise ValueError(
                    "Local file size does not match "
                    "the expected size"
                )

            actual_checksum = checksum.hexdigest()

            if (
                expected_checksum is not None
                and actual_checksum != expected_checksum
            ):
                raise ValueError(
                    "Local file SHA-256 checksum "
                    "does not match the expected checksum"
                )

            # S3 expects checksum values in Base64
            # representation, not hexadecimal.

            checksum_base64 = (
                base64.b64encode(
                    checksum.digest()
                ).decode("ascii")
            )

            # Reset the file pointer before upload.

            file.seek(0)

            # Upload directly from the open file.
            #
            # IfNoneMatch prevents overwriting an
            # existing execution result.
            #
            # S3 validates the supplied SHA-256 checksum
            # against the actual uploaded bytes.

            response = self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=file,
                ContentLength=actual_size,
                ContentType=content_type,
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=checksum_base64,
                Metadata={
                    "sha256": actual_checksum
                },
                IfNoneMatch="*"
            )

        returned_checksum = response.get(
            "ChecksumSHA256"
        )

        if (
            returned_checksum is not None
            and returned_checksum != checksum_base64
        ):
            raise ValueError(
                "S3 upload response checksum "
                "does not match the local checksum"
            )

        # Independently verify the stored S3 object
        # before reporting successful persistence.

        return self.verify_uploaded_file(
            key=key,
            expected_size_bytes=actual_size,
            expected_checksum=actual_checksum,
            expected_content_type=content_type,
            expected_etag=response["ETag"],
            version_id=response.get("VersionId")
        )

    # --------------------------------------------------
    # Verify uploaded S3 file integrity
    # --------------------------------------------------

    def verify_uploaded_file(
        self,
        key: str,
        *,
        expected_size_bytes: int,
        expected_checksum: str,
        expected_content_type: str | None = None,
        expected_etag: str | None = None,
        version_id: str | None = None
    ) -> dict[str, Any]:

        if (
            not isinstance(key, str)
            or not key.strip()
            or key.endswith("/")
        ):
            raise ValueError(
                "Expected a valid S3 object key"
            )

        if (
            type(expected_size_bytes) is not int
            or expected_size_bytes < 0
        ):
            raise ValueError(
                "Expected size must be "
                "a non-negative integer"
            )

        if (
            not isinstance(expected_checksum, str)
            or len(expected_checksum) != 64
            or any(
                char not in "0123456789abcdef"
                for char in expected_checksum
            )
        ):
            raise ValueError(
                "Expected a lowercase SHA-256 checksum"
            )

        expected_checksum_base64 = (
            base64.b64encode(
                bytes.fromhex(
                    expected_checksum
                )
            ).decode("ascii")
        )

        request = {
            "Bucket": self.bucket,
            "Key": key,
            "ChecksumMode": "ENABLED"
        }

        if version_id is not None:

            request["VersionId"] = (
                version_id
            )

        if expected_etag is not None:

            if (
                not isinstance(expected_etag, str)
                or not expected_etag.strip()
                or expected_etag.strip() == "*"
            ):
                raise ValueError(
                    "Expected a specific S3 object ETag"
                )

            request["IfMatch"] = (
                expected_etag
            )

        response = self.client.head_object(
            **request
        )

        # Verify object size.

        if (
            response["ContentLength"]
            != expected_size_bytes
        ):
            raise ValueError(
                "Stored S3 object size does not "
                "match the expected size"
            )

        # Verify S3-managed SHA-256 checksum.

        stored_checksum = response.get(
            "ChecksumSHA256"
        )

        if stored_checksum is None:
            raise ValueError(
                "Stored S3 object does not expose "
                "a SHA-256 checksum"
            )

        if (
            stored_checksum
            != expected_checksum_base64
        ):
            raise ValueError(
                "Stored S3 object SHA-256 checksum "
                "does not match the expected checksum"
            )

        # Verify application-level checksum metadata.

        metadata = response.get(
            "Metadata",
            {}
        )

        if (
            metadata.get("sha256")
            != expected_checksum
        ):
            raise ValueError(
                "Stored S3 object checksum metadata "
                "does not match the expected checksum"
            )

        # Verify object content type.

        actual_content_type = response.get(
            "ContentType"
        )

        if (
            expected_content_type is not None
            and actual_content_type
            != expected_content_type
        ):
            raise ValueError(
                "Stored S3 object content type "
                "does not match the expected content type"
            )

        # Verify object identity.

        if (
            expected_etag is not None
            and response["ETag"]
            != expected_etag
        ):
            raise ValueError(
                "Stored S3 object ETag does not "
                "match the expected ETag"
            )

        if (
            version_id is not None
            and response.get("VersionId")
            != version_id
        ):
            raise ValueError(
                "Stored S3 object version does not "
                "match the expected version"
            )

        return {
            "bucket": self.bucket,
            "key": key,
            "size_bytes": response["ContentLength"],
            "checksum": expected_checksum,
            "etag": response["ETag"],
            "version_id": response.get("VersionId"),
            "last_modified": response["LastModified"],
            "content_type": actual_content_type
        }
