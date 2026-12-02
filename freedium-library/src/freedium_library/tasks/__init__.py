"""TaskIQ broker + background tasks for Freedium.

The broker connects to Redis and dispatches async tasks to worker
processes. Tasks here are designed to be fire-and-forget from the
request handler — failures are logged but never propagate to the user.

A RedisAsyncResultBackend is configured so callers can wait for results
via task.wait_result() or poll via result_backend.get_result(task_id).
"""
from collections.abc import AsyncGenerator
import asyncio
import os

from loguru import logger
from redis.asyncio import Redis
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
    TimeoutError as RedisTimeoutError,
)
from taskiq import TaskiqScheduler
from taskiq_redis import ListQueueBroker, RedisAsyncResultBackend

from freedium_library.tasks.schedule_source import BrokerScheduleSource


class ResilientListQueueBroker(ListQueueBroker):
    """ListQueueBroker with bounded brpop + TimeoutError recovery.

    Upstream ListQueueBroker calls brpop(timeout=0) and only catches
    ConnectionError; in redis-py, TimeoutError inherits from RedisError,
    so any socket read timeout crashes TaskIQ's prefetcher and kills workers.
    """

    async def listen(self) -> AsyncGenerator[bytes, None]:
        while True:
            try:
                async with Redis(connection_pool=self.connection_pool) as redis_conn:
                    brpop_result = await redis_conn.brpop([self.queue_name], timeout=30)  # type: ignore[misc]
                    if brpop_result is None:
                        continue
                    yield brpop_result[1]
            except (OSError, RedisConnectionError, RedisTimeoutError) as exc:
                logger.warning(f"Redis broker listen error ({type(exc).__name__}): {exc}")
                await asyncio.sleep(1)


REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

result_backend = RedisAsyncResultBackend(
    redis_url=REDIS_URL,
    keep_results=True,
    result_ex_time=300,
    socket_timeout=15,
    socket_keepalive=True,
    health_check_interval=30,
)

broker = ResilientListQueueBroker(
    url=REDIS_URL,
    socket_timeout=40,
    socket_keepalive=True,
    health_check_interval=30,
).with_result_backend(result_backend)

# BrokerScheduleSource reads scheduled tasks directly from the broker's
# in-memory registry (where @broker.task(schedule=[...]) stores them in
# labels). The deprecated RedisScheduleSource tried to write schedules
# via async add_schedule, which was never awaited at import time →
# schedules silently never landed.
scheduler = TaskiqScheduler(
    broker=broker,
    sources=[BrokerScheduleSource(broker)],
)

# Import task submodules so they register with the broker on worker startup.
# This must come AFTER broker is defined (tasks reference it).
from freedium_library.tasks import cache as _cache  # noqa: E402, F401
from freedium_library.tasks import random_posts as _random_posts  # noqa: E402, F401
from freedium_library.tasks import article_count as _article_count  # noqa: E402, F401
#from freedium_library.tasks import image_converter as _image_converter  # noqa: E402, F401

