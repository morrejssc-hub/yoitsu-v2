from __future__ import annotations

import pytest

from coordinator.s3_ops import _uri_to_key


def test_uri_to_key_accepts_matching_bucket() -> None:
    assert _uri_to_key("s3://yoitsu/factorio/save.zip", bucket="yoitsu") == "factorio/save.zip"


def test_uri_to_key_rejects_bucket_mismatch() -> None:
    with pytest.raises(ValueError, match="bucket mismatch"):
        _uri_to_key("s3://other/factorio/save.zip", bucket="yoitsu")


def test_uri_to_key_rejects_empty_s3_key() -> None:
    with pytest.raises(ValueError, match="object key"):
        _uri_to_key("s3://yoitsu", bucket="yoitsu")
