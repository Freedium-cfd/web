"""Unit tests for _iframe_payload gist detection + _load_iframe_payload caching."""
from __future__ import annotations

import json

from unittest.mock import AsyncMock

import pytest

from freedium_library.api.handlers.render import (
    RenderRequest,
    _iframe_payload,
    _iframe_payload_cached,
    _load_iframe_payload,
)

_GIST_HTML = (
    "<html><head><title>Riverpod gist</title></head><body>"
    '<script src="https://gist.github.com/antonio-nicolau/'
    '29bf5c4f71c78dc84d1a0d2177bf1342.js" charset="utf-8"></script>'
    "</body></html>"
)


@pytest.mark.asyncio
async def test_iframe_payload_detects_gist_and_returns_files(monkeypatch) -> None:
    class FakeResolver:
        async def fetch(self, ref, client):
            from freedium_library.services.medium.gist_resolver import GistFile

            assert ref.user == "antonio-nicolau"
            assert ref.gist_id == "29bf5c4f71c78dc84d1a0d2177bf1342"
            return [GistFile(filename="main.dart", lang="dart", code="void main() {}\n")]

    import freedium_library.api.handlers.render as render_mod

    monkeypatch.setattr(
        render_mod, "get_resolver", lambda mode: FakeResolver(), raising=False
    )
    # get_resolver is imported inside _iframe_payload from gist_resolver —
    # patch there too since the import is function-local.
    import freedium_library.services.medium.gist_resolver as gist_mod

    monkeypatch.setattr(gist_mod, "get_resolver", lambda mode: FakeResolver())

    payload = await _iframe_payload(_GIST_HTML)
    assert payload["type"] == "gist"
    assert payload["files"][0]["filename"] == "main.dart"
    assert payload["files"][0]["lang"] == "dart"


@pytest.mark.asyncio
async def test_iframe_payload_falls_back_to_html_for_non_gist() -> None:
    payload = await _iframe_payload("<html><body><p>plain embed</p></body></html>")
    assert payload["type"] == "html"
    assert "plain embed" in payload["html"]


@pytest.mark.asyncio
async def test_iframe_payload_falls_back_to_html_when_resolver_fails(monkeypatch) -> None:
    import freedium_library.services.medium.gist_resolver as gist_mod

    class FailingResolver:
        async def fetch(self, ref, client):
            return None

    monkeypatch.setattr(gist_mod, "get_resolver", lambda mode: FailingResolver())

    payload = await _iframe_payload(_GIST_HTML)
    assert payload["type"] == "html"


@pytest.mark.asyncio
async def test_iframe_payload_cached_dedupes_and_caches(monkeypatch) -> None:
    """Caching contract: first call fetches, second is a Redis hit, and
    concurrent callers share one in-flight fetch."""
    import asyncio

    import freedium_library.services.medium.medium as medium_mod

    fetch_mock = AsyncMock(return_value=_GIST_HTML)
    monkeypatch.setattr(medium_mod.MediumService, "fetch_iframe_content", fetch_mock)

    class FakeCache:
        """Matches the real contract used by _iframe_payload_cached: get_json."""

        def __init__(self):
            self.store = {}

        async def get(self, key):
            return self.store.get(key)

        async def get_json(self, key):
            value = self.store.get(key)
            if value is None:
                return None
            # Mirror RedisTTLCache: json.loads accepts str AND bytes.
            return json.loads(value)

        async def set(self, key, value):
            self.store[key] = value

    cache = FakeCache()
    inflight: dict = {}
    iframe_id = "c" * 32

    # Concurrent callers for the same id share one fetch.
    p1, p2 = await asyncio.gather(
        _iframe_payload_cached(iframe_id, cache, inflight),
        _iframe_payload_cached(iframe_id, cache, inflight),
    )
    assert fetch_mock.await_count == 1
    assert p1 == p2

    # Subsequent call is a pure cache hit (no new fetch).
    p3 = await _iframe_payload_cached(iframe_id, cache, inflight)
    assert fetch_mock.await_count == 1
    assert p3 == p1

    # Regression: redis-py returns bytes — a bytes-cached value must decode,
    # not propagate raw into JSONResponse (json.dumps TypeError → 500).
    cache.store[iframe_id] = json.dumps(p1).encode("utf-8")
    p4 = await _iframe_payload_cached(iframe_id, cache, inflight)
    assert p4 == p1
    assert fetch_mock.await_count == 1


@pytest.mark.asyncio
async def test_load_iframe_payload_fetches_and_returns_payload(monkeypatch) -> None:
    import freedium_library.services.medium.medium as medium_mod

    fetch_mock = AsyncMock(return_value=_GIST_HTML)
    monkeypatch.setattr(medium_mod.MediumService, "fetch_iframe_content", fetch_mock)

    class FakeCache:
        def __init__(self):
            self.store = {}

        async def get(self, key):
            return self.store.get(key)

        async def set(self, key, value):
            self.store[key] = value

    payload = await _load_iframe_payload("d" * 32, FakeCache())
    assert payload["type"] in ("gist", "html")


def test_render_request_shape_unchanged() -> None:
    req = RenderRequest(content="https://medium.com/p/x", frontmatter=True)
    assert req.frontmatter is True
