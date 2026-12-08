"""Signed upload tokens for tusd metadata."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from uuid import UUID


class InvalidUploadToken(ValueError):
    """Raised when an upload token is malformed, expired or tampered with."""


@dataclass(frozen=True, slots=True)
class UploadClaims:
    org_id: UUID
    flight_id: UUID
    expires: int


class UploadTokenSigner:
    def __init__(self, secret_key: str) -> None:
        self._secret = secret_key.encode("utf-8")

    def _signature(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, org_id: UUID, flight_id: UUID, ttl_seconds: int = 86_400) -> str:
        payload = json.dumps(
            {
                "org_id": str(org_id),
                "flight_id": str(flight_id),
                "exp": int(time.time()) + int(ttl_seconds),
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        encoded = base64.urlsafe_b64encode(payload.encode()).rstrip(b"=").decode()
        return f"{encoded}.{self._signature(encoded)}"

    def verify(self, token: str) -> UploadClaims:
        try:
            encoded, signature = token.split(".", 1)
        except ValueError as exc:
            raise InvalidUploadToken("Malformed upload token") from exc
        if not hmac.compare_digest(self._signature(encoded), signature):
            raise InvalidUploadToken("Invalid upload token signature")
        try:
            padded = encoded + "=" * (-len(encoded) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
            expires = int(payload["exp"])
            org_id = UUID(payload["org_id"])
            flight_id = UUID(payload["flight_id"])
        except Exception as exc:
            raise InvalidUploadToken("Invalid upload token payload") from exc
        if expires < int(time.time()):
            raise InvalidUploadToken("Upload token expired")
        return UploadClaims(org_id=org_id, flight_id=flight_id, expires=expires)
