"""Custom Jinja2 filters for the aihost project."""

from __future__ import annotations

from urllib.parse import quote


def urlquote(value: object, safe: str = "") -> str:
    """Percent-encode ``value`` for safe embedding in a URL.

    Unlike Ansible's builtin ``urlencode`` (which leaves ``/`` unencoded), this
    encodes every reserved character so passwords and other opaque credentials
    can be embedded in a DSN without breaking authority parsing.
    """
    return quote(str(value), safe=safe)


class FilterModule:
    """Ansible custom filter plugins."""

    def filters(self) -> dict[str, object]:
        return {"urlquote": urlquote}
