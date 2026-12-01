"""Unit tests for WapoService URL filtering and Rainbow API error mapping."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from freedium_library.services.exceptions import (
    ArticleNotFoundError,
    UnsupportedContentError,
)
from freedium_library.services.wapo import client as wapo_client
from freedium_library.services.wapo.wapo import WapoService


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.washingtonpost.com/politics/2026/07/17/trump-wants-impose-tariffs/", True),
        ("https://washingtonpost.com/business/2026/01/01/some-story/", True),
        ("https:/www.washingtonpost.com/politics/2026/07/17/some-story/", True),
        # Non-article / Rainbow-415 surfaces excluded
        ("https://www.washingtonpost.com/arcio/rss/author/Tara%20-Copp", False),
        ("https://www.washingtonpost.com/archive/politics/2002/07/29/dream-job/2f38914f/", False),
        ("https://www.washingtonpost.com/page/2010-2019/WashingtonPost/2019/01/27/release_540.xml", False),
        ("https://www.washingtonpost.com/technology/interactive/2026/11/24/nvidias-jensen-huang/", False),
        ("https://www.washingtonpost.com/video/politics/some-clip", False),
        ("https://www.washingtonpost.com/feed.rss", False),
    ],
)
def test_wapo_is_valid(url: str, expected: bool) -> None:
    assert WapoService()._is_valid(url) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status_code,exc_cls",
    [
        (404, ArticleNotFoundError),
        (415, UnsupportedContentError),
    ],
)
async def test_wapo_client_maps_404_and_415(monkeypatch, status_code: int, exc_cls: type[Exception]) -> None:
    resp = MagicMock()
    resp.status_code = status_code

    client_inst = AsyncMock()
    client_inst.get = AsyncMock(return_value=resp)
    client_cm = AsyncMock()
    client_cm.__aenter__ = AsyncMock(return_value=client_inst)
    client_cm.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(wapo_client.httpx, "AsyncClient", lambda: client_cm)

    with pytest.raises(exc_cls):
        await wapo_client.fetch_article("https://www.washingtonpost.com/politics/2026/x/")
