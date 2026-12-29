"""GitLab CI: wait for the MinIO service, then create the bucket + raw/ lifecycle rule.

A GitLab service container can't be exec'd into, so this uses boto3 (already a
dependency) against the same settings the tests read. Idempotent.

    uv run python .gitlab/ci/minio_bucket.py
"""

import logging
import os
import sys
import time
import urllib.request

import boto3
from botocore.exceptions import ClientError

log = logging.getLogger("minio_bucket")

ENDPOINT = os.environ.get("LATCH_CORE__OBJECT_STORE_ENDPOINT", "http://localhost:9000")
BUCKET = os.environ.get("LATCH_CORE__OBJECT_STORE_BUCKET", "latch-docs")
KEY = os.environ.get("LATCH_CORE__OBJECT_STORE_KEY", "latch")
SECRET = os.environ.get("LATCH_CORE__OBJECT_STORE_SECRET", "latchlatch")
WAIT_S = 60


def wait_until_ready() -> None:
    url = f"{ENDPOINT}/minio/health/ready"
    for _ in range(WAIT_S):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:  # noqa: S310 — fixed CI URL
                if r.status == 200:  # noqa: PLR2004
                    return
        except OSError:
            pass
        time.sleep(1)
    sys.exit(f"MinIO not ready at {url} after {WAIT_S}s")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    wait_until_ready()
    s3 = boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id=KEY,
        aws_secret_access_key=SECRET,
        region_name="ap-southeast-2",
    )
    try:
        s3.create_bucket(Bucket=BUCKET)
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise
    # same rule as production (privacy.md): raw uploads expire after 1 day
    s3.put_bucket_lifecycle_configuration(
        Bucket=BUCKET,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": "expire-raw",
                    "Filter": {"Prefix": "raw/"},
                    "Status": "Enabled",
                    "Expiration": {"Days": 1},
                }
            ]
        },
    )
    log.info("minio ready: bucket %s at %s", BUCKET, ENDPOINT)


if __name__ == "__main__":
    main()
