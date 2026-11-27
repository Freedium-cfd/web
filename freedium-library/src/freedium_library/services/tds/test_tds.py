"""Unit tests for Towards Data Science (TdsService) — no network."""
from __future__ import annotations

import pytest

from freedium_library.services.tds.tds import TdsService, _extract_metadata, _is_tds_url


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://towardsdatascience.com/how-to-build-an-efficient-knowledge-base-for-ai-models", True),
        ("https://towardsdatascience.com/how-to-build-an-efficient-knowledge-base-for-ai-models/", True),
        ("https:/towardsdatascience.com/how-to-build-an-efficient-knowledge-base-for-ai-models", True),
        ("https://www.towardsdatascience.com/some-slug/", True),
        ("https://towardsdatascience.com/", False),
        ("https://towardsdatascience.com/tag/llm/", False),
        ("https://towardsdatascience.com/author/jane/", False),
        ("https://medium.com/towards-data-science/something-abc123def456", False),
        ("https://evil.com/towardsdatascience.com/foo", False),
    ],
)
def test_is_tds_url(url: str, expected: bool) -> None:
    assert _is_tds_url(url) is expected


def test_extract_metadata_from_json_ld() -> None:
    sample = """
    <html><head>
    <meta name="description" content="Fallback desc">
    <script type="application/ld+json">
    {"@context":"https://schema.org","@graph":[
      {"@type":"Article","headline":"Test &amp; Title","datePublished":"2026-05-04T11:40:46.000Z",
       "keywords":["AI","RAG"],"author":{"@type":"Person","name":"Jane Doe"},
       "thumbnailUrl":"https://assets.insightmediagroup.io/media/wp-content/uploads/a.jpg"},
      {"@type":"WebPage","description":"Lead summary"}
    ]}
    </script></head><body></body></html>
    """
    meta = _extract_metadata(sample)
    assert meta["title"] == "Test & Title"
    assert meta["subtitle"] == "Lead summary"
    assert meta["date"] == "2026-05-04T11:40:46.000Z"
    assert meta["tags"] == ["AI", "RAG"]
    assert meta["authors"] == [{"name": "Jane Doe"}]
    assert "assets.insightmediagroup.io" in meta["image"]


def test_frontmatter_maps_fields() -> None:
    fm = TdsService._frontmatter(
        {
            "title": "My TDS Post",
            "authors": [{"name": "Jane Doe"}],
            "subtitle": "Sub",
            "date": "2026-05-04T11:40:46.000Z",
            "tags": ["AI"],
            "image": "https://assets.insightmediagroup.io/a.jpg",
        },
        "https://towardsdatascience.com/my-tds-post/",
    )
    assert "title: My TDS Post" in fm
    assert "publication: Towards Data Science" in fm
    assert "name: Jane Doe" in fm
    assert "preview_image:" in fm


def test_clean_article_html_strips_chrome_and_preserves_code_newlines() -> None:
    raw = (
        '<article><header><h1>Title</h1></header>'
        '<p>Body</p>'
        '<div><span>python</span><div><button aria-label="Copy code"><svg></svg></button></div></div>'
        '<div><div><pre><code><span class="line">import math</span><span class="line">print(1)</span></code></pre></div></div>'
        '<footer>Write for TDS</footer></article>'
    )
    cleaned = TdsService._clean_article_html(raw)
    assert "<header>" not in cleaned
    assert "Write for TDS" not in cleaned
    assert '<code class="language-python">' in cleaned
    assert "<span>python</span>" not in cleaned
    assert '<span class="line">import math</span>\n<span class="line">print(1)</span>' in cleaned
