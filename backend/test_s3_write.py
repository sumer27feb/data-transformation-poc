import os
import json
import boto3
from dotenv import load_dotenv

load_dotenv()

s3 = boto3.client(
    "s3",
    region_name="ap-southeast-2"
)

bucket = "sumer-data-transformation-poc"
prefix = os.environ["S3_SOURCE_CONFIG_PREFIX"]
key = f"{prefix}_permission_test.json"

# Test data
data = {
    "test": "source_config_storage",
    "status": "success"
}

# Test write
s3.put_object(
    Bucket=bucket,
    Key=key,
    Body=json.dumps(data).encode("utf-8"),
    ContentType="application/json"
)

print("WRITE: Successful")

# Test read
response = s3.get_object(
    Bucket=bucket,
    Key=key
)

result = json.loads(response["Body"].read())

assert result == data

print("READ: Successful")
print(result)

# Test list
response = s3.list_objects_v2(
    Bucket=bucket,
    Prefix=prefix
)

assert any(
    obj["Key"] == key
    for obj in response.get("Contents", [])
)

print("LIST: Successful")