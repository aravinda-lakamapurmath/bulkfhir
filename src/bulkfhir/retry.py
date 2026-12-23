"""Retry-After parsing and backoff.

Bulk Data servers lean on Retry-After far more than ordinary REST APIs: it
appears on the 202 while an export is building and on the 429 when a client
polls too eagerly. Ignoring it is the quickest way to get throttled or banned.
"""

from __future__ import annotations

import email.utils
import random
import time
from dataclasses import dataclass


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    """Return seconds to wait, from either Retry-After form.

    The header is either delta-seconds ("120") or an HTTP-date
    ("Wed, 21 Oct 2026 07:28:00 GMT"). Returns None when absent or unparseable,
    and never returns a negative wait.
    """
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return max(0.0, float(int(value)))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed is None:
        return None
    reference = time.time() if now is None else now
    return max(0.0, parsed.timestamp() - reference)


@dataclass(frozen=True)
class Backoff:
    """Exponential backoff with full jitter, bounded by ``maximum``."""

    base: float = 1.0
    factor: float = 2.0
    maximum: float = 300.0
    jitter: bool = True

    def delay(self, attempt: int) -> float:
        """Delay before ``attempt`` (0-indexed)."""
        raw = min(self.maximum, self.base * (self.factor ** max(0, attempt)))
        if not self.jitter:
            return raw
        return random.uniform(0.0, raw)

    def wait_for(self, attempt: int, retry_after: str | None = None) -> float:
        """Honour Retry-After when the server sent one, else back off."""
        server = parse_retry_after(retry_after)
        if server is not None:
            return min(server, self.maximum)
        return self.delay(attempt)
