"""Unit tests for EconomistService GraphQL retry + anti-stub-poisoning guards."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from freedium_library.services.economist import client as eco_client
from freedium_library.services.economist.economist import EconomistService
from freedium_library.services.exceptions import UnsupportedContentError, UpstreamBlockedError

_STD_URL = "https://www.economist.com/united-states/2026/10/29/the-midterms-could-reshape-american-politics-far-beyond-congress"
_INT_URL = "https://www.economist.com/interactive/2026/us-midterms/results/summary"


@pytest.mark.asyncio
async def test_graphql_error_raises_upstream_blocked_without_web_fallback(monkeypatch) -> None:
    gql_mock = AsyncMock(side_effect=RuntimeError("HTTP 403"))
    web_mock = AsyncMock(return_value={"headline": "Stub", "body": []})
    monkeypatch.setattr(eco_client, "fetch_via_graphql", gql_mock)
    monkeypatch.setattr(eco_client, "fetch_via_web", web_mock)
    monkeypatch.setattr(eco_client.asyncio, "sleep", AsyncMock())

    svc = EconomistService(request=AsyncMock())
    web_html_mock = AsyncMock(return_value="should not be called")
    monkeypatch.setattr(svc, "_web_fallback", web_html_mock)

    with pytest.raises(UpstreamBlockedError):
        await svc._arender(_STD_URL)

    assert gql_mock.await_count == 2
    assert web_mock.await_count == 0
    assert web_html_mock.await_count == 0


@pytest.mark.asyncio
async def test_graphql_recovers_on_second_attempt(monkeypatch) -> None:
    full_article = {
        "headline": "Full Title",
        "body": [
            {"__typename": "ParagraphComponent", "type": "PARAGRAPH", "text": "A" * 120},
        ],
    }
    gql_mock = AsyncMock(side_effect=[RuntimeError("transient"), full_article])
    monkeypatch.setattr(eco_client, "fetch_via_graphql", gql_mock)
    monkeypatch.setattr(eco_client.asyncio, "sleep", AsyncMock())

    svc = EconomistService(request=AsyncMock())
    md = await svc._arender(_STD_URL)

    assert gql_mock.await_count == 2
    assert "title: Full Title" in md
    assert "A" * 120 in md


@pytest.mark.asyncio
async def test_standard_article_empty_graphql_does_not_hit_web_fallback(monkeypatch) -> None:
    monkeypatch.setattr(eco_client, "fetch_via_graphql", AsyncMock(return_value={}))
    svc = EconomistService(request=AsyncMock())
    web_html_mock = AsyncMock(return_value="X" * 200)
    monkeypatch.setattr(svc, "_web_fallback", web_html_mock)

    with pytest.raises(UnsupportedContentError):
        await svc._arender(_STD_URL)

    assert web_html_mock.await_count == 0


@pytest.mark.asyncio
async def test_interactive_page_uses_web_fallback(monkeypatch) -> None:
    monkeypatch.setattr(eco_client, "fetch_via_graphql", AsyncMock(return_value={}))
    monkeypatch.setattr(eco_client, "fetch_via_web", AsyncMock(return_value={}))
    svc = EconomistService(request=AsyncMock())
    web_html_mock = AsyncMock(return_value="Interactive content " * 10)
    monkeypatch.setattr(svc, "_web_fallback", web_html_mock)

    md = await svc._arender(_INT_URL)

    assert web_html_mock.await_count == 1
    assert "Interactive content" in md
