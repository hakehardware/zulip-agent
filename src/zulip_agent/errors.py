"""The two ways a command stops, and the redaction applied to anything printed."""

from __future__ import annotations

_SECRETS: list[str] = []


def remember_secret(*values: str) -> None:
    """Register values that must never be printed: the key and its Basic token."""
    _SECRETS.extend(v for v in values if v)


def redact(text: str) -> str:
    for secret in _SECRETS:
        text = text.replace(secret, "[key removed]")
    return text


class Refused(Exception):
    """A check failed. The message says why."""


class ZulipError(Exception):
    """Zulip answered with an error."""

    def __init__(self, status: int, code: str, msg: str, retry_after: object = None) -> None:
        self.status, self.code, self.msg = status, code, msg
        self.retry_after: float | None = None
        if isinstance(retry_after, (int, float)) and not isinstance(retry_after, bool) and retry_after >= 0:
            self.retry_after = float(retry_after)
        extra = f"; retry after {self.retry_after:g} s" if self.retry_after is not None else ""
        super().__init__(f"Zulip said {status} {code}: {msg}{extra}")
