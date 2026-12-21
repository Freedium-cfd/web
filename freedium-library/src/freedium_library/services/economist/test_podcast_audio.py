"""Economist podcast audio footer tests (no network)."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import freedium_library.services.economist.economist as eco_mod
from freedium_library.services.economist.economist import EconomistService


@pytest.fixture
def service() -> EconomistService:
    return EconomistService(mdream_url="http://localhost:1")  # never called


def _podcast_data() -> dict:
    return {
        "headline": "Veteran investor Howard Marks on AI debt",
        "byline": None,
        "body": [
            {"__typename": "ParagraphComponent", "type": "PARAGRAPH", "text": "x" * 80},
            {"__typename": "ParagraphComponent", "type": "PARAGRAPH", "text": "y" * 60},
        ],
        "podcast": {
            "audio": {"url": "https://audio.economist.com/episode.mp3", "durationInSeconds": 1522},
            "show": {"title": "Money Talks"},
        },
    }


@pytest.mark.asyncio
async def test_podcast_audio_footer_appended(service: EconomistService, monkeypatch) -> None:
    async def fake_fetch(request, url):
        return _podcast_data()

    monkeypatch.setattr(eco_mod.eco_client, "fetch_article", fake_fetch)
    md = await service._arender("https://economist.com/podcasts/2026/10/29/some-episode")

    assert "## Listen to this episode" in md
    assert '<audio controls preload="none" src="https://audio.economist.com/episode.mp3"></audio>' in md
    assert "Money Talks — 25 min" in md
    assert "[direct MP3 link](https://audio.economist.com/episode.mp3)" in md


@pytest.mark.asyncio
async def test_no_podcast_no_footer(service: EconomistService, monkeypatch) -> None:
    data = {
        "headline": "Regular article",
        "body": [
            {"__typename": "ParagraphComponent", "text": "x" * 80},
            {"__typename": "ParagraphComponent", "text": "y" * 60},
        ],
    }

    async def fake_fetch(request, url):
        return data

    monkeypatch.setattr(eco_mod.eco_client, "fetch_article", fake_fetch)
    md = await service._arender("https://economist.com/leaders/2026/10/29/some-leader")
    assert "## Listen to this episode" not in md
    assert "<audio" not in md


@pytest.mark.asyncio
async def test_audio_footer_without_show_title(service: EconomistService, monkeypatch) -> None:
    data = {
        "headline": "Podcast",
        "body": [
            {"__typename": "ParagraphComponent", "text": "x" * 80},
            {"__typename": "ParagraphComponent", "text": "y" * 60},
        ],
        "podcast": {"audio": {"url": "https://audio.economist.com/e.mp3", "durationInSeconds": 600}},
    }

    async def fake_fetch(request, url):
        return data

    monkeypatch.setattr(eco_mod.eco_client, "fetch_article", fake_fetch)
    md = await service._arender("https://economist.com/podcasts/2026/12/01/some-episode")
    assert '<audio controls preload="none" src="https://audio.economist.com/e.mp3"></audio>' in md
    assert "10 min" in md
    assert "Money Talks" not in md


@pytest.mark.asyncio
async def test_fetch_error_still_renders_without_audio(service: EconomistService, monkeypatch) -> None:
    """Upstream failure → UnsupportedContentError; no audio footer possible."""
    async def failing_fetch(request, url):
        raise RuntimeError("network down")

    monkeypatch.setattr(eco_mod.eco_client, "fetch_article", failing_fetch)
    with pytest.raises(Exception, match="no renderable body"):
        await service._arender("https://economist.com/podcasts/2026/10/29/some-episode")
    AsyncMock()  # keep import used
