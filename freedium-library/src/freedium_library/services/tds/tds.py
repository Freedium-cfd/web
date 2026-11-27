"""TdsService — renders Towards Data Science (towardsdatascience.com) articles.

TDS moved off Medium to standalone WordPress in 2025. Direct datacenter IPs
get HTTP 403, so fetches go through CurlRequest (chrome146) + WARP proxy.
Metadata is parsed from Yoast @graph JSON-LD; <article> HTML is converted
to Markdown via the mdream sidecar.
"""
from __future__ import annotations

import html as _html
import json
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from loguru import logger

from freedium_library.services.base import BaseService
from freedium_library.services.exceptions import ArticleNotFoundError, UnsupportedContentError
from freedium_library.utils.http import CurlRequest
from freedium_library.utils.http.client.config import RequestConfig, RequestProxyConfig
from freedium_library.utils.url import normalize_url as _normalize_url

_TDS_IMG_PREFIX = "https://assets.insightmediagroup.io/"
_NON_ARTICLE_PREFIXES = (
    "/tag/",
    "/author/",
    "/category/",
    "/wp-content/",
    "/wp-json/",
    "/wp-admin/",
    "/feed/",
    "/page/",
    "/search/",
)
_JSON_LD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.S | re.I,
)
_ARTICLE_RE = re.compile(r"<article\b[^>]*>.*?</article>", re.S | re.I)
_MAIN_RE = re.compile(r"<main\b[^>]*>.*?</main>", re.S | re.I)
_HEADER_RE = re.compile(r"<header\b[^>]*>.*?</header>", re.S | re.I)
_FOOTER_RE = re.compile(r"<footer\b[^>]*>.*?</footer>", re.S | re.I)
_PRE_BLOCK_RE = re.compile(r"<pre\b[^>]*>.*?</pre>", re.S | re.I)
_LINE_SPAN_BOUNDARY_RE = re.compile(r"</span>(?=<span\b[^>]*\bline\b)", re.I)
_CODE_HEADER_PRE_RE = re.compile(
    r'<div\b[^>]*>\s*<span\b[^>]*>([a-zA-Z0-9_+#.-]+)</span>\s*<div\b[^>]*>\s*'
    r'<button\b[^>]*aria-label="Copy code"[^>]*>.*?</button>\s*</div>\s*</div>\s*'
    r'(<div\b[^>]*>\s*<div>\s*<pre\b[^>]*>)\s*<code>',
    re.S | re.I,
)
_META_DESC_RE = re.compile(
    r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
    re.I,
)
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)


def _is_tds_url(url: str) -> bool:
    normalized = _normalize_url(url).lower()
    if not normalized.startswith(("https://", "http://")):
        return False
    try:
        parsed = urlparse(normalized)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if host not in ("towardsdatascience.com", "www.towardsdatascience.com"):
        return False
    path = parsed.path or "/"
    if path == "/" or any(path.startswith(p) for p in _NON_ARTICLE_PREFIXES):
        return False
    return len(path.strip("/")) >= 3


def _extract_metadata(page_html: str) -> dict[str, Any]:
    """Extract headline, subtitle, authors, date, tags, and cover image from JSON-LD."""
    meta: dict[str, Any] = {}
    graph: list[dict[str, Any]] = []
    for raw in _JSON_LD_RE.findall(page_html):
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("@graph"), list):
            graph.extend(n for n in obj["@graph"] if isinstance(n, dict))
        elif isinstance(obj, dict):
            graph.append(obj)

    for node in graph:
        ntype = node.get("@type")
        if ntype == "Article" or (isinstance(ntype, list) and "Article" in ntype):
            if node.get("headline"):
                meta["title"] = _html.unescape(str(node["headline"]))
            if node.get("datePublished"):
                meta["date"] = str(node["datePublished"])
            if node.get("thumbnailUrl"):
                meta["image"] = str(node["thumbnailUrl"])
            kw = node.get("keywords") or []
            if isinstance(kw, str):
                kw = [k.strip() for k in kw.split(",") if k.strip()]
            if kw:
                meta["tags"] = [str(k) for k in kw]
            author = node.get("author")
            if isinstance(author, dict) and author.get("name"):
                meta["authors"] = [{"name": str(author["name"])}]
            elif isinstance(author, list):
                names = [{"name": str(a["name"])} for a in author if isinstance(a, dict) and a.get("name")]
                if names:
                    meta["authors"] = names
        elif ntype == "WebPage" and node.get("description") and "subtitle" not in meta:
            meta["subtitle"] = _html.unescape(str(node["description"]))
        elif ntype == "ImageObject" and not meta.get("image"):
            u = node.get("url") or node.get("contentUrl")
            if u:
                meta["image"] = str(u)

    if "subtitle" not in meta:
        m_desc = _META_DESC_RE.search(page_html)
        if m_desc:
            meta["subtitle"] = _html.unescape(m_desc.group(1).strip())

    if "title" not in meta:
        m_title = _TITLE_RE.search(page_html)
        if m_title:
            title = _html.unescape(m_title.group(1).strip())
            title = re.sub(r"\s*\|\s*Towards Data Science\s*$", "", title)
            if title:
                meta["title"] = title

    return meta


class TdsService(BaseService):
    """Renders towardsdatascience.com articles."""

    def __init__(
        self,
        request: CurlRequest | None = None,
        proxy: str | RequestProxyConfig | None = None,
        mdream_url: str = "http://mdream:8085",
    ) -> None:
        self._request = request or CurlRequest(
            config=RequestConfig.with_proxy(proxy),
            persistent=True,
        )
        self._mdream_url = mdream_url.rstrip("/")

    def _is_valid(self, path: str) -> bool:
        return _is_tds_url(path)

    async def _ais_valid(self, path: str) -> bool:
        return _is_tds_url(path)

    async def _arender(self, path: str) -> str:
        url = _normalize_url(path)
        resp = await self._request.aget(url)
        if resp.status_code == 404:
            raise ArticleNotFoundError("Towards Data Science article not found")
        resp.raise_for_status()

        page_html = resp.text
        meta = _extract_metadata(page_html)

        m_body = _ARTICLE_RE.search(page_html) or _MAIN_RE.search(page_html)
        body_html = m_body.group(0) if m_body else page_html
        body_html = self._clean_article_html(body_html)
        body_md = await self._to_markdown(body_html)
        if len(body_md.strip()) < 100:
            raise UnsupportedContentError("No renderable body in Towards Data Science page")

        markdown = self._frontmatter(meta, url) + body_md
        return markdown.replace(_TDS_IMG_PREFIX, "/img/tds/")

    @staticmethod
    def _clean_article_html(body_html: str) -> str:
        """Strip duplicate article <header>/<footer> and restore newlines between
        Shiki <span class="line"> code lines so mdream preserves code formatting."""
        cleaned = _HEADER_RE.sub("", body_html)
        cleaned = _FOOTER_RE.sub("", cleaned)
        cleaned = _CODE_HEADER_PRE_RE.sub(r'\2<code class="language-\1">', cleaned)
        return _PRE_BLOCK_RE.sub(
            lambda m: _LINE_SPAN_BOUNDARY_RE.sub("</span>\n", m.group(0)),
            cleaned,
        )

    async def _to_markdown(self, body_html: str) -> str:
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                resp = await c.post(
                    self._mdream_url + "/",
                    content=body_html.encode("utf-8"),
                    headers={"content-type": "text/html"},
                )
                resp.raise_for_status()
                return resp.text
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"TDS mdream conversion failed: {exc!r}")
            return ""

    @staticmethod
    def _frontmatter(meta: dict[str, Any], url: str) -> str:
        import yaml

        fm: dict[str, Any] = {
            "title": meta.get("title") or "Untitled",
            "authors": meta.get("authors") or [{"name": "Towards Data Science"}],
            "publication": "Towards Data Science",
            "is_locked": False,
            "url": url,
        }
        if meta.get("subtitle"):
            fm["subtitle"] = meta["subtitle"]
        if meta.get("date"):
            fm["date"] = meta["date"]
        if meta.get("tags"):
            fm["tags"] = meta["tags"]
        if meta.get("image"):
            fm["preview_image"] = {
                "medium": meta["image"],
                "zoom": meta["image"],
                "caption": "",
            }
        return "---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False) + "---\n\n"

    def _render(self, path: str) -> str:
        raise NotImplementedError("use async _arender")

    async def _asearch(self, keywords: list[str]) -> list[dict[str, str]]:
        return []

    def _search(self, keywords: list[str]) -> list[dict[str, str]]:
        return []
