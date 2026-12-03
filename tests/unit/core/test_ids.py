"""UUID v7 tests."""

from __future__ import annotations

from uuid import RFC_4122

from agridrone.core.ids import uuid7


def test_uuid7_version_and_variant() -> None:
    identifier = uuid7()
    assert identifier.version == 7
    assert identifier.variant == RFC_4122


def test_uuid7_ids_are_unique() -> None:
    identifiers = {uuid7() for _ in range(100)}
    assert len(identifiers) == 100
