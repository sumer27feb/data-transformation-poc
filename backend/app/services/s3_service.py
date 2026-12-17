from typing import Any
import boto3
import json
from contextlib import closing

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

    def preview_source(self, key: str, limit: int = 5):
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
                    raise ValueError("Expected a JSON object")

                records.append(record)

                if len(records) >= limit:
                    break

        return records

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