"""Unit tests for the local FileStore and signed URLs (step 04)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agridrone.core.errors import InvalidInputError, NotFoundError
from agridrone.storage.cleanup import cleanup_stale_uploads
from agridrone.storage.filestore import LocalFileStore
from agridrone.storage.signing import SignedURLSigner
from agridrone.storage.tokens import InvalidUploadToken, UploadTokenSigner


def test_filestore_roundtrip_and_usage(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path / "store", "secret")
    store.write_atomic("a/b/file.txt", b"hello")
    assert store.exists("a/b/file.txt")
    assert store.path("a/b/file.txt").read_bytes() == b"hello"
    assert store.list("a") == ["a/b/file.txt"]
    assert store.usage() == 5

    store.move("a/b/file.txt", "a/c/moved.txt")
    assert not store.exists("a/b/file.txt")
    assert store.exists("a/c/moved.txt")

    source = tmp_path / "source.bin"
    source.write_bytes(b"copied")
    store.copy_file("a/c/copied.bin", source)
    assert store.path("a/c/copied.bin").read_bytes() == b"copied"

    store.delete("a/c/moved.txt")
    store.delete("a/c/copied.bin")
    assert not store.exists("a/c/moved.txt")
    with pytest.raises(NotFoundError):
        store.move("missing", "elsewhere")


@pytest.mark.parametrize("key", ["../outside", "/etc/passwd", "a/../../outside", "", "a\\..\\outside"])
def test_filestore_rejects_traversal(tmp_path: Path, key: str) -> None:
    store = LocalFileStore(tmp_path / "store", "secret")
    with pytest.raises(InvalidInputError):
        store.path(key)
    with pytest.raises(InvalidInputError):
        store.signed_url(key)


def test_signed_urls_expire_and_reject_tampering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agridrone.storage.signing.time.time", lambda: 1_000_000.0)
    signer = SignedURLSigner("secret")
    url = signer.signed_url("a/b.txt", 60)
    assert "exp=1000060" in url
    assert signer.verify("a/b.txt", 1_000_060, url.split("sig=")[1])

    assert not signer.verify("a/b.txt", 1_000_000, "bad")
    assert not signer.verify("other.txt", 1_000_060, url.split("sig=")[1])
    monkeypatch.setattr("agridrone.storage.signing.time.time", lambda: 1_000_061.0)
    assert not signer.verify("a/b.txt", 1_000_060, url.split("sig=")[1])


def test_cleanup_removes_only_old_uploads(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path / "store", "secret")
    old = store.write_atomic("_uploads/old", b"old")
    fresh = store.write_atomic("_uploads/fresh", b"fresh")
    old_time = (datetime.now(UTC) - timedelta(hours=49)).timestamp()
    os.utime(old, (old_time, old_time))

    deleted = cleanup_stale_uploads(store, older_than=timedelta(hours=48))
    assert deleted == ["_uploads/old"]
    assert not store.exists("_uploads/old")
    assert store.exists("_uploads/fresh")
    assert fresh.is_file()


def test_upload_token_roundtrip_and_tampering() -> None:
    from uuid import uuid4

    org_id = uuid4()
    flight_id = uuid4()
    signer = UploadTokenSigner("secret")
    token = signer.issue(org_id, flight_id, ttl_seconds=3600)
    claims = signer.verify(token)
    assert claims.org_id == org_id
    assert claims.flight_id == flight_id

    with pytest.raises(InvalidUploadToken):
        signer.verify(token + "x")
    with pytest.raises(InvalidUploadToken):
        signer.verify("not-a-token")
