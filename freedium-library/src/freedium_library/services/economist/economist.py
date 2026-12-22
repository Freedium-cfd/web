"""EconomistService — renders The Economist articles for Freedium.

Dual fetch: HMAC-signed GraphQL API (primary, full body) + curl_cffi web
scraping (__NEXT_DATA__, fallback). Structured body components → markdown.
Images from cdn.static-economist.com → /img/economist/.
"""
from __future__ import annotations


from typing import Any

from loguru import logger

from freedium_library.services.base import BaseService
from freedium_library.services.economist import client as eco_client
from freedium_library.services.exceptions import UnsupportedContentError, UpstreamBlockedError
from freedium_library.utils.http import CurlRequest
from freedium_library.utils.http.client.config import RequestConfig, RequestProxyConfig
from freedium_library.utils.url import escape_html as _esc, normalize_url as _normalize_url

_ECO_IMG_PREFIX = "https://www.economist.com/cdn-cgi/image/"
_ECO_IMG_PREFIX2 = "https://cdn.static-economist.com/"


def _is_economist_url(url: str) -> bool:
    url = _normalize_url(url).lower()
    if not url.startswith(("https://", "http://")):
        return False
    host = url.split("//", 1)[1].split("/", 1)[0].split("?", 1)[0]
    return host == "www.economist.com" or host == "economist.com"


class EconomistService(BaseService):

    def __init__(
        self,
        request: CurlRequest | None = None,
        proxy: str | RequestProxyConfig | None = None,
        mdream_url: str = "http://mdream:8085",
    ) -> None:
        # One client per service (services are singletons), so the session and
        # its connection pool are reused across renders.
        self._request = request or CurlRequest(config=RequestConfig.with_proxy(proxy), persistent=True)
        self._mdream_url = mdream_url.rstrip("/")

    def _is_valid(self, path: str) -> bool:
        return _is_economist_url(path)

    async def _ais_valid(self, path: str) -> bool:
        return _is_economist_url(path)

    async def _arender(self, path: str) -> str:
        url = _normalize_url(path)
        request = self._request

        # Try GraphQL first (standard articles → full body).
        # Propagate UpstreamBlockedError (502) directly — never fall back to
        # web HTML on GraphQL blocks, because web HTML returns a 1-paragraph
        # paywall stub that would permanently poison rendered_cache.
        data: dict = {}
        try:
            data = await eco_client.fetch_article(request, url)
        except UpstreamBlockedError:
            raise
        except Exception as exc:
            logger.debug(f"Economist fetch_article failed: {exc}")

        body_md = self._body_to_markdown(data.get("body") or []) if data else ""
        # Only fall back to web HTML → mdream for interactive pages (not
        # paywalled standard articles).
        if len(body_md) < 50 and "/interactive/" in url.lower():
            body_md = await self._web_fallback(request, url)
        if len(body_md) < 50:
            raise UnsupportedContentError("no renderable body")

        markdown = self._frontmatter(data, url) + body_md
        markdown = markdown.replace(_ECO_IMG_PREFIX, "/img/economist/")
        markdown = markdown.replace(_ECO_IMG_PREFIX2, "/img/economist-static/")

        # Podcast episodes: append the listenable audio at the bottom. The
        # GraphQL payload carries podcast { audio { url durationInSeconds } }
        # (PodcastAudioFragment) — the web page only hides it behind a player.
        podcast = data.get("podcast") or {}
        audio = (podcast.get("audio") or {}) if isinstance(podcast, dict) else {}
        audio_url = audio.get("url", "")
        if audio_url:
            duration = audio.get("durationInSeconds")
            minutes = f"{duration // 60} min" if isinstance(duration, int) and duration else ""
            show_title = ""
            show = podcast.get("show") or {}
            if isinstance(show, dict):
                show_title = show.get("title", "") or ""
            listen = ["\n---\n", "## Listen to this episode", ""]
            listen.append(f'<audio controls preload="none" src="{_esc(audio_url)}"></audio>')
            meta = " — ".join(p for p in (show_title, minutes) if p)
            if meta:
                listen.append(f"\n*{meta} ·* [direct MP3 link]({_esc(audio_url)})")
            else:
                listen.append(f"\n[direct MP3 link]({_esc(audio_url)})")
            markdown += "\n\n".join(listen)

        return markdown

    @classmethod
    def _body_to_markdown(cls, body: list[dict[str, Any]]) -> str:
        out: list[str] = []
        for comp in body:
            if not isinstance(comp, dict):
                continue
            # GraphQL: __typename="ParagraphComponent", type="PARAGRAPH".
            # Web: type="PARAGRAPH". Normalize to lowercase for all checks.
            t = (comp.get("__typename") or comp.get("type") or "").lower()

            if "paragraph" in t:
                text = cls._annotated_text(comp)
                if text.strip():
                    out.append(text)
            elif "crosshead" in t:
                text = comp.get("text", "")
                if text.strip():
                    out.append(f"## {text}")
            elif "image" in t:
                img_url = comp.get("url", "")
                caption = (comp.get("caption") or {}).get("text", "") if isinstance(comp.get("caption"), dict) else ""
                credit = comp.get("credit", "")
                if img_url:
                    visible = " — ".join(p for p in (caption, credit) if p)
                    cap_attr = f' data-caption="{_esc(visible)}"' if visible else ""
                    figcap = f"<figcaption>{_esc(visible)}</figcaption>" if visible else ""
                    out.append(
                        f'\n<figure><img src="{_esc(img_url)}" alt="{_esc(caption or "image")}"'
                        f' loading="lazy"{cap_attr} class="prose-image"/>{figcap}</figure>\n'
                    )
            elif "blockquote" in t or "pullquote" in t:
                text = comp.get("text", "")
                if text.strip():
                    out.append(f"> {text}")
            elif "list" in t:
                for item in comp.get("items") or []:
                    text = item.get("text", "") if isinstance(item, dict) else str(item)
                    if text.strip():
                        out.append(f"- {text}")
            elif "infobox" in t:
                for sub in comp.get("components") or []:
                    sub_md = cls._body_to_markdown([sub])
                    if sub_md.strip():
                        out.append(sub_md)
        return "\n\n".join(out)

    @staticmethod
    def _annotated_text(comp: dict[str, Any]) -> str:
        """Render ParagraphComponent with annotations (links, bold, italic).

        Boundary-event walker over the ORIGINAL text. The old reverse-splice
        approach corrupted overlapping spans (Economist sends bold AND italic
        with identical ranges — often a range longer than the text) into
        garbage like `_Guests and hosts:_s:**`. Nested spans now emit proper
        markers: bold outer, italic inner → `**_text_**`. Unknown annotation
        types (drop_caps, scaps) are skipped."""
        text = comp.get("text", "")
        annotations = comp.get("annotations") or []
        if not annotations:
            return text

        # Annotation → markdown marker pair. Order at a shared boundary:
        # opens outermost→innermost (bold, italic, link), closes reversed
        # (link, italic, bold) → `**_[text](href)_**`.
        opens: dict[int, list[tuple[int, str]]] = {}
        closes: dict[int, list[tuple[int, str]]] = {}

        for ann in annotations:
            atype = ann.get("type", "")
            idx = max(0, min(int(ann.get("index", 0)), len(text)))
            length = int(ann.get("length", 0))
            end = max(idx, min(idx + length, len(text)))
            if end <= idx:
                continue
            if atype == "bold":
                opens.setdefault(idx, []).append((0, "**"))
                closes.setdefault(end, []).append((0, "**"))
            elif atype == "italic":
                opens.setdefault(idx, []).append((1, "_"))
                closes.setdefault(end, []).append((1, "_"))
            elif atype == "link":
                attrs = {
                    a["name"]: a["value"]
                    for a in ann.get("attributes") or []
                    if "name" in a and "value" in a
                }
                href = attrs.get("href", "")
                if href:
                    opens.setdefault(idx, []).append((2, "["))
                    closes.setdefault(end, []).append((2, f"]({href})"))

        out: list[str] = []
        for pos in range(len(text) + 1):
            for _order, marker in sorted(closes.get(pos, []), reverse=True):
                out.append(marker)
            for _order, marker in sorted(opens.get(pos, [])):
                out.append(marker)
            if pos < len(text):
                out.append(text[pos])
        return "".join(out)

    @staticmethod
    def _frontmatter(data: dict[str, Any], url: str) -> str:
        import yaml

        headline = data.get("headline", "Untitled")
        rubric = data.get("rubric", "")
        byline = data.get("byline", "")
        section = (data.get("section") or {}).get("name", "") if isinstance(data.get("section"), dict) else ""
        date = data.get("datePublished", "")

        authors: list[dict[str, str]] = []
        if byline:
            authors = [{"name": byline}]
        if not authors:
            authors = [{"name": "The Economist"}]

        meta: dict[str, Any] = {
            "title": headline,
            "authors": authors,
            "publication": "The Economist",
            "is_locked": False,
            "url": url,
        }
        if rubric:
            meta["subtitle"] = rubric
        if date:
            meta["date"] = date
        if section:
            meta["tags"] = [section]
        if data.get("flyTitle"):
            meta["kicker"] = data["flyTitle"]

        # Cover image from teaserImage or leadComponent.
        for key in ("teaserImage", "leadComponent"):
            img = data.get(key)
            if isinstance(img, dict) and img.get("url"):
                cap = (img.get("caption") or {}).get("text", "") if isinstance(img.get("caption"), dict) else ""
                meta["preview_image"] = {
                    "medium": img["url"],
                    "zoom": img["url"],
                    "caption": cap,
                }
                break

        return "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n\n"

    async def _web_fallback(self, request: CurlRequest, url: str) -> str:
        """Fetch the web page HTML + convert via mdream sidecar. Works for
        interactive, insider, and any non-standard Economist layout."""
        import httpx

        try:
            html = await eco_client.fetch_web_html(request, url)
        except Exception as exc:
            logger.debug(f"Economist web fetch failed: {exc}")
            return ""
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                resp = await c.post(
                    self._mdream_url + "/",
                    content=html.encode("utf-8"),
                    headers={"content-type": "text/html"},
                )
                resp.raise_for_status()
                return resp.text
        except Exception as exc:
            logger.debug(f"mdream conversion failed: {exc}")
            return ""

    def _render(self, path: str) -> str:
        raise NotImplementedError("use async _arender")

    async def _asearch(self, keywords: list[str]) -> list[dict[str, str]]:
        return []

    def _search(self, keywords: list[str]) -> list[dict[str, str]]:
        return []
