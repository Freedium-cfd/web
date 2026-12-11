"""The Athletic article client.

The Athletic's paywall is soft: the full article ships inside the page's
__NEXT_DATA__ payload and is only hidden by a JS overlay, so a plain fetch
(which runs no JS) gets everything. No auth, no API key.

The app's GraphQL API is deliberately not used — its body field is gated
server-side by the JWT's subscription status, and the metadata op that would
only resolve an id → permalink needs a captured token. Since Freedium is
always given a full URL, the web page alone is sufficient.
"""
from __future__ import annotations

import json
import re
from typing import Any

from freedium_library.services.exceptions import UnsupportedContentError
from freedium_library.utils.http import CurlRequest

# No custom UA or Referer: curl_cffi's chrome146 impersonation sends a
# consistent UA/TLS pair, and DataDome passes it (verified 200 over WARP).
# The old "Google referer = organic visit" trick backfired — a google.com
# referrer from a datacenter IP triggers the DataDome challenge (403).
HEADERS: dict[str, str] = {}

_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)


async def fetch_article(request: CurlRequest, url: str) -> dict[str, Any]:
    """The page's `pageProps.article` object: body HTML plus metadata."""
    from freedium_library.services.exceptions import UpstreamBlockedError

    try:
        resp = await request.aget(url, headers=HEADERS)
        resp.raise_for_status()
    except Exception as e:
        err_msg = str(e).lower()
        if "403" in err_msg or "datadome" in err_msg:
            raise UpstreamBlockedError("The Athletic is protected by DataDome bot challenge") from e
        raise

    if "datadome" in resp.text.lower() or "captcha" in resp.text.lower():
        raise UpstreamBlockedError("The Athletic is protected by DataDome bot challenge")

    m = _NEXT_DATA_RE.search(resp.text)
    if not m:
        raise UnsupportedContentError("no __NEXT_DATA__ in Athletic page")
    data = json.loads(m.group(1))

    article = (data.get("props") or {}).get("pageProps", {}).get("article")
    if not isinstance(article, dict) or not article.get("article_body"):
        raise UnsupportedContentError("no article body in Athletic page")
    return article
