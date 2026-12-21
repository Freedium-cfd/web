"""Medium path validator: non-medium hosts must not be slug-guessed into Medium."""
from __future__ import annotations

import asyncio

from freedium_library.services.medium.validators import (
    MediumServicePathValidator,
    _MediumServiceURLValidator,
)


def _make_validator() -> _MediumServiceURLValidator:
    # Constructed directly (bypasses DI) — only the pure URL logic is exercised.
    from freedium_library.services.medium.validators import _MediumServiceHashesValidator

    return _MediumServiceURLValidator(
        api_service=None, hash_validator=_MediumServiceHashesValidator()
    )


def test_non_medium_host_slug_guess_rejected() -> None:
    """marketwatch/hln.be slugs ending in hex-ish tokens must not be claimed."""
    v = _make_validator()
    resolved = asyncio.run(
        v.resolve_medium_url("https://www.marketwatch.com/arts/2026/12/some-story-abc123def456")
    )
    assert resolved is None


def test_medium_host_slug_guess_still_works() -> None:
    v = _make_validator()
    resolved = asyncio.run(
        v.resolve_medium_url("https://medium.com/@user/some-post-title-abc123def456")
    )
    assert resolved == "abc123def456"


def test_subdomain_medium_host_slug_guess_works() -> None:
    v = _make_validator()
    resolved = asyncio.run(
        v.resolve_medium_url("https://inakcf.medium.com/another-post-0a1b2c3d4e5f")
    )
    assert resolved == "0a1b2c3d4e5f"


def test_tracking_link_resolution_unaffected() -> None:
    """google.com/url?url=... redirects to medium must still resolve."""
    v = _make_validator()
    resolved = asyncio.run(
        v.resolve_medium_url(
            "https://www.google.com/url?url=https%3A%2F%2Fmedium.com%2F%40user%2Ftitle-abcdef123456"
        )
    )
    assert resolved == "abcdef123456"


def test_is_medium_family_host() -> None:
    assert _MediumServiceURLValidator._is_medium_family_host("medium.com")
    assert _MediumServiceURLValidator._is_medium_family_host("inakcf.medium.com")
    assert _MediumServiceURLValidator._is_medium_family_host("towardsdatascience.com")
    assert not _MediumServiceURLValidator._is_medium_family_host("www.marketwatch.com")
    assert not _MediumServiceURLValidator._is_medium_family_host("medium.com.evil.io")
