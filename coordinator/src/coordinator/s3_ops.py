"""S3 operations for Coordinator: download artifacts on prepare, upload on finalize."""

from __future__ import annotations

import hashlib
from pathlib import Path

from loguru import logger


class S3Client:
    """Thin S3 client using boto3. Supports any S3-compatible endpoint."""

    def __init__(
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "us-east-1",
    ) -> None:
        import boto3  # deferred so non-Phase-2 runs don't need boto3
        self._bucket = bucket
        self._s3 = boto3.client(
            "s3",
            endpoint_url=endpoint or None,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
            region_name=region,
        )

    def download(self, s3_uri: str, local_path: Path, *, expected_hash: str = "") -> None:
        """Download from s3://bucket/key URI to local_path. Verifies hash if provided."""
        key = _uri_to_key(s3_uri)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info(f"S3 download: {s3_uri} → {local_path}")
        self._s3.download_file(self._bucket, key, str(local_path))
        if expected_hash:
            actual = _sha256(local_path)
            if not actual.endswith(expected_hash.split(":")[-1]):
                raise ValueError(
                    f"Hash mismatch for {local_path.name}: "
                    f"expected {expected_hash}, got sha256:{actual}"
                )

    def upload(self, local_path: Path, s3_uri: str, *, expected_hash: str = "") -> None:
        """Upload local_path to s3://bucket/key URI. Verifies hash before upload."""
        if not local_path.exists():
            raise FileNotFoundError(f"Artifact not found: {local_path}")
        if expected_hash:
            actual = _sha256(local_path)
            if not actual.endswith(expected_hash.split(":")[-1]):
                raise ValueError(
                    f"Hash mismatch before upload for {local_path.name}: "
                    f"expected {expected_hash}, got sha256:{actual}"
                )
        key = _uri_to_key(s3_uri)
        logger.info(f"S3 upload: {local_path} → {s3_uri}")
        self._s3.upload_file(str(local_path), self._bucket, key)


def build_s3_client_from_env() -> S3Client | None:
    """Build S3Client from environment variables. Returns None if S3_ENDPOINT not set."""
    import os
    endpoint = os.environ.get("S3_ENDPOINT", "")
    if not endpoint:
        return None
    return S3Client(
        endpoint=endpoint,
        access_key=os.environ.get("S3_ACCESS_KEY", ""),
        secret_key=os.environ.get("S3_SECRET_KEY", ""),
        bucket=os.environ.get("S3_BUCKET", "yoitsu-artifacts"),
    )


def _uri_to_key(s3_uri: str) -> str:
    """Extract the object key from an s3://bucket/key URI."""
    if s3_uri.startswith("s3://"):
        parts = s3_uri[5:].split("/", 1)
        return parts[1] if len(parts) > 1 else ""
    return s3_uri


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
