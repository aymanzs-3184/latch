"""S3ObjectStore — boto3 against MinIO (dev) or S3 (prod). Implements ports.ObjectStore."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, ClassVar

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from latch.config.core import CoreSettings
from latch.contracts import PresignedUpload

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef

_NOT_FOUND = {"404", "NoSuchKey", "NotFound"}


class S3ObjectStore:
    IS_STUB: ClassVar[bool] = False

    def __init__(self, s: CoreSettings, presign_expiry_s: int = 600) -> None:
        self._bucket = s.object_store_bucket
        self._default_expiry = presign_expiry_s
        self._c: S3Client = boto3.client(
            "s3",
            endpoint_url=s.object_store_endpoint,
            region_name=s.object_store_region,
            aws_access_key_id=(
                s.object_store_key.get_secret_value() if s.object_store_key else None
            ),
            aws_secret_access_key=(
                s.object_store_secret.get_secret_value() if s.object_store_secret else None
            ),
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def presign_put(
        self, key: str, content_type: str, size_bytes: int, expires_s: int = 600
    ) -> PresignedUpload:
        """Signs Content-Type AND Content-Length so the browser can't upload another size/type."""
        url = self._c.generate_presigned_url(
            "put_object",
            ExpiresIn=expires_s,
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ContentType": content_type,
                "ContentLength": size_bytes,
            },
        )
        return PresignedUpload(
            url=url,
            headers={"Content-Type": content_type},
            expires_at=datetime.now(UTC) + timedelta(seconds=expires_s),
        )

    def presign_get(self, key: str, expires_s: int = 600) -> str:
        return self._c.generate_presigned_url(
            "get_object", ExpiresIn=expires_s, Params={"Bucket": self._bucket, "Key": key}
        )

    async def head(self, key: str) -> int | None:
        """Object size in bytes, or None if it does not exist."""

        def _head() -> int | None:
            try:
                return self._c.head_object(Bucket=self._bucket, Key=key)["ContentLength"]
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") in _NOT_FOUND:
                    return None
                raise

        return await asyncio.to_thread(_head)

    async def get_bytes(self, key: str) -> bytes:
        def _get() -> bytes:
            return self._c.get_object(Bucket=self._bucket, Key=key)["Body"].read()

        return await asyncio.to_thread(_get)

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._c.put_object, Bucket=self._bucket, Key=key, Body=data, ContentType=content_type
        )

    async def delete_prefix(self, prefix: str) -> int:
        """Delete every object under prefix. Returns how many were deleted."""

        def _delete() -> int:
            n = 0
            pages = self._c.get_paginator("list_objects_v2").paginate(
                Bucket=self._bucket, Prefix=prefix
            )
            for page in pages:
                keys: list[ObjectIdentifierTypeDef] = [
                    {"Key": o["Key"]} for o in page.get("Contents", []) if "Key" in o
                ]
                if keys:
                    self._c.delete_objects(Bucket=self._bucket, Delete={"Objects": keys})
                    n += len(keys)
            return n

        return await asyncio.to_thread(_delete)
