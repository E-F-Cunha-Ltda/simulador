"""Opaque continuation tokens for the list operations of the Phase 3 / Block 2 services.

ElastiCache (``Marker``), SNS (``NextToken``) and Amazon MQ (``nextToken``) all page the same way:
the caller sends back the token of the previous page and the service answers the next slice. A
token is an opaque string to the caller; here it encodes the offset of the next row in the stable,
sorted result, so two walks of the same estate produce the same pages.
"""
from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import TypeVar

T = TypeVar("T")


class InvalidToken(ValueError):
    """The token is not one this emulator minted."""


def encode(offset: int) -> str:
    return base64.urlsafe_b64encode(f"offset:{offset}".encode()).decode().rstrip("=")


def decode(token: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        prefix, _, number = raw.partition(":")
        offset = int(number)
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidToken(token) from exc
    if prefix != "offset" or offset < 0:
        raise InvalidToken(token)
    return offset


def page(rows: Sequence[T], size: int, token: str | None) -> tuple[list[T], str | None]:
    """The slice of ``rows`` after ``token`` (``size`` rows) and the token of the next slice, if any."""
    start = decode(token) if token else 0
    chunk = list(rows[start : start + size])
    end = start + len(chunk)
    return chunk, (encode(end) if end < len(rows) else None)