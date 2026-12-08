"""HMAC-signed URLs for local file access."""

from __future__ import annotations

import hashlib
import hmac
import time
from urllib.parse import quote, urlencode


class SignedURLSigner:
    """Sign relative storage keys; clients never receive an absolute path."""

    def __init__(self, secret_key: str, prefix: str = "/api/v1/files") -> None:
        self._secret = secret_key.encode("utf-8")
        self._prefix = prefix.rstrip("/")

    def _signature(self, key: str, expires: int) -> str:
        message = f"{key}\n{expires}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()

    def signed_url(self, key: str, ttl_seconds: int = 900) -> str:
        expires = int(time.time()) + int(ttl_seconds)
        signature = self._signature(key, expires)
        encoded_key = quote(key, safe="/")
        query = urlencode({"exp": expires, "sig": signature})
        return f"{self._prefix}/{encoded_key}?{query}"

    def verify(self, key: str, expires: int, signature: str) -> bool:
        if expires < int(time.time()):
            return False
        expected = self._signature(key, expires)
        return hmac.compare_digest(expected, signature)
