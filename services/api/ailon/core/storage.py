"""Dosya deposu: yerel disk veya S3/MinIO. Anahtarlar {org_id}/{project_id}/... önekiyle ayrılır."""
import asyncio
from pathlib import Path

import boto3
from botocore.config import Config

from .config import settings
from .i18n import t as _t


def _s3():
    s = settings()
    return boto3.client("s3", endpoint_url=s.s3_endpoint or None, aws_access_key_id=s.s3_access_key,
                        aws_secret_access_key=s.s3_secret_key, region_name="us-east-1",
                        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3}))


def _path(key: str) -> Path:
    base = Path(settings().storage_path).resolve()
    p = (base / key).resolve()
    if not p.is_relative_to(base):
        raise ValueError(_t("invalid file key"))
    return p


async def put(key: str, data: bytes) -> None:
    def run():
        if settings().storage_backend == "s3":
            c = _s3()
            try:
                c.head_bucket(Bucket=settings().s3_bucket)
            except c.exceptions.ClientError:
                c.create_bucket(Bucket=settings().s3_bucket)
            c.put_object(Bucket=settings().s3_bucket, Key=key, Body=data)
        else:
            p = _path(key)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    await asyncio.to_thread(run)


async def get(key: str) -> bytes:
    def run():
        if settings().storage_backend == "s3":
            return _s3().get_object(Bucket=settings().s3_bucket, Key=key)["Body"].read()
        return _path(key).read_bytes()
    return await asyncio.to_thread(run)


async def delete(key: str) -> None:
    def run():
        if settings().storage_backend == "s3":
            _s3().delete_object(Bucket=settings().s3_bucket, Key=key)
        else:
            _path(key).unlink(missing_ok=True)
    await asyncio.to_thread(run)
