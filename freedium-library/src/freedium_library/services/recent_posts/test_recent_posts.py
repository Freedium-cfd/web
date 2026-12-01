"""Unit tests for RecentPostsService bounded hash+zset eviction."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from freedium_library.services.medium.renderer import PostMetadata
from freedium_library.services.recent_posts.service import (
    _HASH_KEY,
    _RECORD_LUA,
    _SORTED_SET_KEY,
    RecentPostsService,
)


@pytest.mark.asyncio
async def test_record_uses_atomic_lua_eviction(monkeypatch) -> None:
    fake_redis = AsyncMock()
    fake_redis.eval = AsyncMock(return_value=1)
    monkeypatch.setattr(
        "freedium_library.services.recent_posts.service.get_redis",
        lambda _url=None: fake_redis,
    )

    svc = RecentPostsService(max_size=200)
    meta = PostMetadata(
        post_id="abc123",
        title="Test",
        subtitle="Sub",
        preview_image_id="img1",
        creator_name="Author",
        creator_id="u1",
        creator_avatar_id="av1",
        collection_name=None,
        reading_time=3,
        first_published_at=1700000000000,
        updated_at=None,
        is_locked=True,
        medium_url="https://medium.com/p/abc123",
    )
    await svc.record(meta)

    assert fake_redis.eval.await_count == 1
    args = fake_redis.eval.await_args.args
    assert args[0] == _RECORD_LUA
    assert args[1] == 2
    assert args[2] == _SORTED_SET_KEY
    assert args[3] == _HASH_KEY
    assert args[5] == "abc123"
    assert args[7] == "200"
