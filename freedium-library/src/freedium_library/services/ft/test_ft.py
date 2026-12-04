"""Unit tests for FtService frontmatter with null fields (no network)."""
from __future__ import annotations

from freedium_library.services.ft.ft import FtService, _is_ft_url


def test_frontmatter_handles_null_byline() -> None:
    data = {
        "title": "Your stodgy bond fund may be turning into a bet on AI",
        "topper": {"__typename": "OpinionTopper", "headline": "Topper Headline"},
        "byline": None,
        "standfirst": "Sub",
        "publishedDate": "2026-12-03T05:00:05.742Z",
        "mainImage": None,
    }
    fm = FtService._frontmatter(data, "https://www.ft.com/content/uuid/")
    assert "title: Topper Headline" in fm
    assert "name: Financial Times" in fm
    assert "subtitle: Sub" in fm


def test_frontmatter_maps_byline_tree() -> None:
    data = {
        "title": "T",
        "topper": None,
        "byline": {"tree": {"children": [{"type": "text", "value": "By Jane Doe"}]}},
        "standfirst": None,
        "mainImage": {"url": "https://images.ft.com/x.jpg", "caption": "C", "credit": "R"},
    }
    fm = FtService._frontmatter(data, "https://www.ft.com/content/uuid/")
    assert "name: By Jane Doe" in fm
    assert "images.ft.com/x.jpg" in fm


def test_is_ft_url() -> None:
    assert _is_ft_url("https://www.ft.com/content/2ddc0b7e-0436-40ec-9e13-9321e772796d")
    assert _is_ft_url("https:/www.ft.com/content/uuid/")
    assert not _is_ft_url("https://medium.com/x")
    assert not _is_ft_url("https://evil.com/ft.com/x")
