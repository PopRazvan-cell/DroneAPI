"""Local-disk FileStore implementation (contracts §8)."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import IO, Any, Protocol

from agridrone.core.errors import InvalidInputError, NotFoundError, StorageError
from agridrone.storage.signing import SignedURLSigner


class FileStore(Protocol):
    def path(self, key: str) -> Path: ...
    def open(self, key: str, mode: str = "rb") -> IO[Any]: ...
    def write_atomic(self, key: str, data: bytes) -> Path: ...
    def copy_file(self, key: str, source: Path) -> Path: ...
    def exists(self, key: str) -> bool: ...
    def move(self, source: str, destination: str) -> None: ...
    def list(self, prefix: str = "") -> list[str]: ...
    def delete(self, key: str) -> None: ...
    def usage(self) -> int: ...
    def signed_url(self, key: str, ttl_seconds: int = 900) -> str: ...
    def verify_signed_url(self, key: str, expires: int, signature: str) -> bool: ...


class LocalFileStore:
    """Store files under one root directory, with traversal protection."""

    def __init__(self, root: Path, secret_key: str) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._signer = SignedURLSigner(secret_key)

    def _normalize(self, key: str) -> str:
        if not key or "\x00" in key:
            raise InvalidInputError("Invalid storage key")
        path = PurePosixPath(key.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts:
            raise InvalidInputError("Storage key escapes the storage root")
        normalized = path.as_posix()
        if normalized.startswith("./"):
            normalized = normalized[2:]
        if not normalized:
            raise InvalidInputError("Invalid storage key")
        return normalized

    def path(self, key: str) -> Path:
        normalized = self._normalize(key)
        candidate = (self.root / normalized).resolve()
        if candidate == self.root or not candidate.is_relative_to(self.root):
            raise InvalidInputError("Storage key escapes the storage root")
        return candidate

    def open(self, key: str, mode: str = "rb") -> IO[Any]:
        path = self.path(key)
        if "w" in mode or "a" in mode or "x" in mode:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path.open(mode)

    def write_atomic(self, key: str, data: bytes) -> Path:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except OSError as exc:
            Path(temporary).unlink(missing_ok=True)
            raise StorageError(f"Failed to write {key}: {exc}") from exc
        return path

    def copy_file(self, key: str, source: Path) -> Path:
        """Atomically copy a local file into the store without loading it in memory."""
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        os.close(descriptor)
        try:
            shutil.copyfile(source, temporary)
            os.replace(temporary, path)
        except OSError as exc:
            Path(temporary).unlink(missing_ok=True)
            raise StorageError(f"Failed to copy {source} -> {key}: {exc}") from exc
        return path

    def exists(self, key: str) -> bool:
        return self.path(key).is_file()

    def move(self, source: str, destination: str) -> None:
        source_path = self.path(source)
        destination_path = self.path(destination)
        if not source_path.is_file():
            raise NotFoundError(f"Storage file not found: {source}")
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(source_path, destination_path)
        except OSError as exc:
            raise StorageError(f"Failed to move {source} -> {destination}: {exc}") from exc

    def list(self, prefix: str = "") -> list[str]:
        base = self.path(prefix) if prefix else self.root
        if not base.exists():
            return []
        if base.is_file():
            return [base.relative_to(self.root).as_posix()]
        return sorted(path.relative_to(self.root).as_posix() for path in base.rglob("*") if path.is_file())

    def delete(self, key: str) -> None:
        path = self.path(key)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)

    def usage(self) -> int:
        return sum(path.stat().st_size for path in self.root.rglob("*") if path.is_file())

    def signed_url(self, key: str, ttl_seconds: int = 900) -> str:
        return self._signer.signed_url(self._normalize(key), ttl_seconds)

    def verify_signed_url(self, key: str, expires: int, signature: str) -> bool:
        try:
            normalized = self._normalize(key)
        except InvalidInputError:
            return False
        return self._signer.verify(normalized, expires, signature)
