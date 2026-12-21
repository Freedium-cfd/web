"""Bloomberg URL validation + error-mapping tests (no network)."""
from __future__ import annotations

import pytest

from freedium_library.services.bloomberg.bloomberg import _is_bloomberg_url
from freedium_library.services.exceptions import UnsupportedContentError


@pytest.mark.parametrize(
    "url, expected",
    [
        # Real articles pass.
        ("https://www.bloomberg.com/news/articles/2026-12-18/fed-s-chaos-actor-powell", True),
        ("https://www.bloomberg.com/opinion/2026-12-18/some-opinion-piece", True),
        ("https://www.bloomberg.com/news/articles/2026-12-18/slug?utm=x", True),
        # Non-articles that used to fall through and 500.
        ("https://www.bloomberg.com/news/videos/2026-12-19/weekly-quiz-video", False),
        ("https://www.bloomberg.com/games/embed/v2", False),
        ("https://www.bloomberg.com/asia", False),
        ("https://www.bloomberg.com/europe/live/2026-12-19-fed-day", False),
        ("https://www.bloomberg.com/view/times-videos", False),
        # Non-bloomberg hosts never pass.
        ("https://www.marketwatch.com/news/articles/2026-12-18/x", False),
        ("https://example.com/news/articles/2026-12-18/x", False),
    ],
)
def test_is_bloomberg_url(url: str, expected: bool) -> None:
    assert _is_bloomberg_url(url) is expected


@pytest.mark.asyncio
async def test_external_echo_raises_unsupported(monkeypatch) -> None:
    """Lookup API `{"type": "external"}` echo → UnsupportedContentError (422), not ValueError (500)."""
    from unittest.mock import AsyncMock

    import freedium_library.services.bloomberg.client as client_mod
    from freedium_library.services.bloomberg import client as bbg_client

    fake_resp = AsyncMock(return_value=None)
    fake_resp.side_effect = None

    class FakeResp:
        status_code = 200

        @staticmethod
        def raise_for_status() -> None:
            return None

        @staticmethod
        def json() -> dict:
            return {"type": "external", "url": "https://www.bloomberg.com/news/videos/x"}

    fake_request = type("FakeRequest", (), {})()
    fake_request.aget = AsyncMock(return_value=FakeResp())

    with pytest.raises(UnsupportedContentError):
        await bbg_client.fetch_article(fake_request, "https://www.bloomberg.com/news/videos/2026-12-19/x")
    # Silence unused-var lint for fake_resp scaffolding.
    assert fake_resp is not None
