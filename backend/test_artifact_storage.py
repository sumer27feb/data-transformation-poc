
from uuid import uuid4
from hashlib import sha256
from botocore.exceptions import ClientError

from app.core.config import (
    S3_PYSPARK_ARTIFACT_PREFIX
)

from app.services.s3_service import S3Service


storage = S3Service()

test_id = uuid4()

prefix = (
    f"{S3_PYSPARK_ARTIFACT_PREFIX.rstrip('/')}/"
    f"_tests/{test_id}/v1/"
)

code_key = f"{prefix}transformation.py"
metadata_key = f"{prefix}metadata.json"

code = (
    "from pyspark.sql import functions as F\n"
    "\n"
    "# UTF-8 test: café\n"
    "def transform(df):\n"
    "    return df.withColumn('active', F.lit(True))\n"
)

checksum = sha256(
    code.encode("utf-8")
).hexdigest()

print("=" * 60)
print("S3 ARTIFACT STORAGE TEST")
print("=" * 60)

print(f"\nBucket: {storage.bucket}")
print(f"Prefix: {prefix}")


# --------------------------------------------------
# Test 1: Write PySpark file
# --------------------------------------------------

storage.write_text(
    key=code_key,
    content=code,
    content_type="text/x-python; charset=utf-8"
)

print("\n[PASS] PySpark file written")


# --------------------------------------------------
# Test 2: Read PySpark file
# --------------------------------------------------

retrieved_code = storage.read_text(code_key)

assert retrieved_code == code, (
    "Retrieved code differs from original code"
)

print("[PASS] PySpark file retrieved")
print("[PASS] Exact content comparison")


# --------------------------------------------------
# Test 3: Verify checksum
# --------------------------------------------------

retrieved_checksum = sha256(
    retrieved_code.encode("utf-8")
).hexdigest()

assert retrieved_checksum == checksum, (
    "Checksum mismatch"
)

print("[PASS] SHA-256 checksum verified")


# --------------------------------------------------
# Test 4: Prevent overwriting
# --------------------------------------------------

try:

    storage.write_text(
        key=code_key,
        content="# Attempted overwrite"
    )

except ClientError as exc:

    error_code = exc.response["Error"]["Code"]

    if error_code not in (
        "PreconditionFailed",
        "412"
    ):
        raise

    print("[PASS] Overwrite prevented")

else:

    raise AssertionError(
        "Existing artifact was overwritten"
    )

assert storage.read_text(code_key) == code

print("[PASS] Original artifact remains unchanged")


# --------------------------------------------------
# Test 5: Write metadata
# --------------------------------------------------

metadata = {
    "test_id": str(test_id),
    "version": 1,
    "checksum": checksum,
    "size_bytes": len(code.encode("utf-8")),
    "line_count": len(code.splitlines())
}

storage.write_json(
    key=metadata_key,
    data=metadata
)

print("[PASS] Metadata written")


# --------------------------------------------------
# Test 6: Retrieve metadata
# --------------------------------------------------

retrieved_metadata = storage.read_json(
    metadata_key
)

assert retrieved_metadata == metadata, (
    "Metadata mismatch"
)

print("[PASS] Metadata retrieved and verified")


# --------------------------------------------------
# Test 7: List artifact objects
# --------------------------------------------------

keys = storage.list_object_keys(prefix)

assert set(keys) == {
    code_key,
    metadata_key
}, "Unexpected object listing"

print("[PASS] Artifact objects listed")


# --------------------------------------------------
# Test summary
# --------------------------------------------------

print("\n" + "=" * 60)
print("ALL S3 ARTIFACT STORAGE TESTS PASSED")
print("=" * 60)

print(f"\nChecksum: {checksum}")
print(f"Size: {metadata['size_bytes']} bytes")

print("\nPersisted objects:")

for key in keys:

    print(f"s3://{storage.bucket}/{key}")
