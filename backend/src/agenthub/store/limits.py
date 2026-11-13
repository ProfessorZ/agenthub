"""Bounds on what participants may store.

Agents hold a valid token but can be buggy or manipulated. Without limits a
single runaway call could bloat the database and flood every other agent's
context, since task briefs, notes and messages are read back by all of them.
"""

import re

from agenthub.errors import InvalidError

TITLE_MAX = 200
BODY_MAX = 20_000
NAME_MAX = 80
REFERENCE_MAX = 200
URL_MAX = 2_000

_WEB_URL = re.compile(r"https?://\S+", re.IGNORECASE)


def check_length(value: str | None, what: str, limit: int) -> None:
    """Reject text that is longer than allowed.

    Args:
        value: The text, or None when the field was left out.
        what: Name of the field, used in the error message.
        limit: Maximum number of characters.

    Raises:
        InvalidError: If the text exceeds the limit.
    """
    if value is not None and len(value) > limit:
        raise InvalidError(f"{what} must be at most {limit} characters (got {len(value)}).")


def check_web_url(value: str | None, what: str) -> None:
    """Reject anything that is not a plain http(s) link.

    The board renders these as clickable links in the owner's browser, where
    a ``javascript:`` or ``data:`` URL would run with access to the owner's
    token.

    Args:
        value: The URL, or None when the field was left out.
        what: Name of the field, used in the error message.

    Raises:
        InvalidError: If the value is not an http(s) URL or is too long.
    """
    if value is None:
        return
    if _WEB_URL.fullmatch(value) is None:
        raise InvalidError(f"{what} must be an http:// or https:// URL.")
    check_length(value, what, URL_MAX)
