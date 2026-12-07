"""Endpoint matching: whether a captured URL addresses a declared endpoint.

This is the replay server's rule: ``is_restart_request`` and
``is_logout_request`` call the same ``endpoint_matches_path`` on the
path ``server.py`` takes from the URL, so a check against a capture
agrees with what replay would route.

It lives in Core because its users sit on both sides of a boundary
neither can cross: Catalog's audit generator (restart evidence) and
catalog_tools' intake (endpoint grounding). Catalog may not import
catalog_tools, and catalog_tools cannot import Catalog's unshipped
scripts, so Core's harness, which owns the rule, is their one common
upstream.
"""

from __future__ import annotations

from urllib.parse import urlparse

from .auth.base import endpoint_matches_path


def url_matches_endpoint(endpoint: str, url: str) -> bool:
    """Whether a captured URL addresses the declared endpoint, as replay decides it."""
    return endpoint_matches_path(endpoint, urlparse(url).path)
