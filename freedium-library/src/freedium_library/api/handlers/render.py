import asyncio
import hmac
import json
import re
import time
from typing import Any

from beartype import beartype
from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from loguru import logger
from pydantic import BaseModel

from freedium_library.api.blocked_domains import is_blocked_domain
from freedium_library.api.config import APIConfig
from freedium_library.api.error_log import log_errored_link, log_successful_render
from freedium_library.api.metrics import (
    ARTICLE_RENDER,
    RENDERED_CACHE_HITS,
    RENDERED_CACHE_MISSES,
    track_render,
)
from freedium_library.services.exceptions import BaseServiceError
from freedium_library.services.medium import MediumService
from freedium_library.services.medium.container import MediumContainer
from freedium_library.services.medium.exceptions import InvalidMediumServicePathError
from freedium_library.services.recent_posts import RecentPostsService
from freedium_library.services.resolver import ServiceResolver, ServiceResolutionError

# How long to render inline before handing off to the TaskIQ worker.
# L1-warm renders (the common case) finish in well under this budget and
# are returned directly. Only genuinely-cold renders (L1 miss → slow Medium
# GraphQL fetch through WARP) exceed it and get dispatched to the worker.
INLINE_BUDGET = 3.0


class RenderRequest(BaseModel):
    """Request body for universal render endpoint."""

    content: str
    frontmatter: bool = False


async def _load_iframe_payload(iframe_id: str, cache: Any) -> dict[str, Any]:
    """Fetch + classify one embed payload; cache the result. Shared by all
    concurrent requests for the same id via the in-flight task map."""
    from freedium_library.services.medium.container import MediumContainer

    medium = MediumContainer().service()
    try:
        html = await asyncio.wait_for(
            medium.fetch_iframe_content(iframe_id),
            timeout=15.0,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=404, detail="Iframe content fetch timed out") from exc
    if not html:
        raise HTTPException(status_code=404, detail="Iframe content not available")

    payload = await _iframe_payload(html)
    try:
        await cache.set(iframe_id, json.dumps(payload))
    except Exception:  # noqa: BLE001
        pass
    return payload


async def _iframe_payload_cached(
    iframe_id: str,
    cache: Any,
    inflight: dict[str, Any],
) -> dict[str, Any]:
    """Redis-cache + in-flight-dedupe wrapper around _load_iframe_payload.

    Module-level so tests can exercise the caching contract without a
    FastAPI app."""
    try:
        cached = await cache.get(iframe_id)
        if cached:
            # redis-py returns bytes by default — decode before JSON parsing.
            if isinstance(cached, bytes):
                cached = cached.decode("utf-8")
            return json.loads(cached) if isinstance(cached, str) else cached
    except Exception:  # noqa: BLE001 — cache read failure is a miss
        pass

    if iframe_id in inflight:
        return await asyncio.shield(inflight[iframe_id])

    task = asyncio.ensure_future(_load_iframe_payload(iframe_id, cache))
    inflight[iframe_id] = task

    def _cleanup(_task: asyncio.Task) -> None:
        inflight.pop(iframe_id, None)

    task.add_done_callback(_cleanup)
    return await asyncio.shield(task)


async def _iframe_payload(html: str) -> dict[str, Any]:
    """Classify a fetched embed HTML payload.

    GitHub-gist embeds (detected by their
    `<script src="https://gist.github.com/{user}/{id}.js">` ref) are converted
    to native code-block file dicts so the frontend can render them as real
    <pre><code> blocks — iframes can't auto-resize to gist height. Anything
    else (Giphy, Twitter, YouTube) is returned as html for a fixed-height
    srcdoc frame."""
    from freedium_library.services.medium.gist_resolver import (
        GistRef,
        _GIST_SRC_RE,
        get_resolver,
    )

    for m in re.finditer(r"<script[^>]*\bsrc=[\"']([^\"']+)[\"'][^>]*>", html, re.I):
        matched = _GIST_SRC_RE.match(m.group(1))
        if not matched:
            continue
        ref = GistRef(user=matched.group(1), gist_id=matched.group(2))
        try:
            import httpx

            async with httpx.AsyncClient(timeout=10.0) as client:
                files = await get_resolver("rich").fetch(ref, client)
        except Exception as exc:  # noqa: BLE001 — fall back to html payload
            logger.warning(f"Gist fetch failed for {ref.user}/{ref.gist_id}: {exc!r}")
            files = None
        if not files:
            # Resolver found nothing — fall through to the html payload (the
            # srcdoc error page) rather than rendering an empty block.
            break
        return {
            "type": "gist",
            "files": [
                {"filename": f.filename, "lang": f.lang, "code": f.code}
                for f in files
            ],
        }
    return {"type": "html", "html": html}


class RenderResponse(BaseModel):
    """Response from render endpoint."""

    markdown: str = ""
    service: str = ""
    cache_status: str = "miss"
    task_id: str | None = None  # set when render is dispatched to TaskIQ (202)
    compiled: dict[str, Any] | None = None  # cached compiled {html, article} for web mode


class CompiledCacheRequest(BaseModel):
    """Internal request to attach compiled web HTML + metadata to an L2 entry."""

    content: str
    html: str
    article: dict[str, Any] | None = None


async def _record_recent(
    request: Request | None, metadata: object
) -> None:
    """Push a rendered post's metadata into the recent-posts feed.

    Best-effort: any failure (no service wired up, lock contention, etc.)
    must never break the render response — recent posts is decorative.
    The service is read off app.state because it's instantiated by the
    lifespan singleton, not the per-request DI container.
    """
    if request is None:
        return
    service: RecentPostsService | None = getattr(
        request.app.state, "recent_posts_service", None
    )
    if service is None:
        return
    try:
        await service.record(metadata)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 — defensive: never break render
        logger.warning(f"Failed to record recent post: {exc}")


@beartype
@inject
async def render_medium_post(
    post_id: str,
    include_frontmatter: bool = False,
    request: Request | None = None,
    medium_service: MediumService = Provide[MediumContainer.service],
) -> PlainTextResponse:
    """
    Render a Medium post to Markdown format.

    Args:
        post_id: The Medium post ID or URL to render
        include_frontmatter: Whether to include YAML frontmatter
        request: The HTTP request (used to access app state for recent-posts feed)
        medium_service: The Medium service instance (injected)

    Returns:
        Rendered Markdown content
    """
    with track_render(ARTICLE_RENDER) as ctx:
        try:
            # Use the *_and_metadata variants so we capture PostMetadata in the same
            # GraphQL fetch — no extra round-trip just for the recent-posts feed.
            if include_frontmatter:
                content, metadata = (
                    await medium_service.arender_with_frontmatter_and_metadata(post_id)
                )
            else:
                content, metadata = await medium_service.arender_with_metadata(post_id)

            await _record_recent(request, metadata)
            client_ua = request.headers.get("User-Agent", "") if request else ""
            log_successful_render(post_id, "inline", client_ua)
            return PlainTextResponse(content=content, media_type="text/markdown")

        except InvalidMediumServicePathError as e:
            ctx.set_outcome("parser_failure")
            client_ua = request.headers.get("User-Agent", "") if request else ""
            log_errored_link(post_id, "parser_failure", None, str(e), client_ua=client_ua)
            raise HTTPException(status_code=404, detail=str(e)) from e


@beartype
async def render_universal(
    http_request: Request,
    request: RenderRequest,
) -> RenderResponse:
    """
    Universal render endpoint that detects service and renders content.

    Args:
        http_request: The HTTP request object (contains app state)
        request: Request containing content string and options

    Returns:
        Rendered markdown and service name

    Raises:
        HTTPException 404: If no service can handle the content
        HTTPException 500: If rendering fails
    """
    # Reject sites that are definitely not paywalled articles (YouTube,
    # social, search, shopping) before burning any fetch/render work.
    # Proxies/SvelteKit collapse the // in URLs → https:/host; normalize here
    # so the L2 cache key matches the key the service stored under.
    import re as _re

    request.content = _re.sub(r"^(https?):/+", r"\1://", request.content.strip())

    if await is_blocked_domain(request.content):
        from freedium_library.api.blocked_domains import _host

        host = _host(request.content)
        if host == "wsj.com" or host.endswith(".wsj.com"):
            raise HTTPException(
                status_code=422, detail="The Wall Street Journal is not supported"
            )
        if host == "substack.com" or host.endswith(".substack.com"):
            raise HTTPException(
                status_code=422, detail="Substack is not supported"
            )
        if host == "wired.com" or host.endswith(".wired.com"):
            raise HTTPException(
                status_code=422, detail="Wired is not supported"
            )
        raise HTTPException(status_code=422, detail="unsupported_site")

    # The real browser/bot UA, forwarded by SvelteKit SSR as X-Client-UA.
    # Falls back to the direct User-Agent header (covers internal/testing
    # calls that bypass the web tier).
    client_ua = http_request.headers.get(
        "X-Client-UA", http_request.headers.get("User-Agent", "")
    )
    t0 = time.perf_counter()

    # --- L2: rendered-output cache ---
    import json as _json

    rendered_cache = getattr(http_request.app.state, "rendered_cache", None)
    if rendered_cache is not None:
        try:
            cached = await rendered_cache.apull(request.content)
            if cached is not None:
                data = _json.loads(cached.value)
                RENDERED_CACHE_HITS.inc()
                has_embedded = "data:image" in data["markdown"]
                cache_status = f"l2_hit_{'embedded' if has_embedded else 'cdn'}"
                log_successful_render(
                    request.content, cache_status, client_ua,
                    render_ms=(time.perf_counter() - t0) * 1000,
                )
                return RenderResponse(
                    markdown=data["markdown"],
                    service=data["service"],
                    cache_status=cache_status,
                    compiled=data.get("compiled"),
                )
        except Exception:
            pass  # treat L2 read failure as a miss
    RENDERED_CACHE_MISSES.inc()

    from freedium_library.tasks.cache import render_article_async

    def _is_not_found(exc: Exception) -> bool:
        try:
            if exc.code == 404:
                return True
        except AttributeError:
            pass
        try:
            if exc.response.status_code == 404:
                return True
        except AttributeError:
            pass
        try:
            if exc.status_code == 404:
                return True
        except AttributeError:
            pass
        err_str = str(exc)
        if "404" in err_str:
            return True
        return False

    def _is_unsupported(exc: Exception) -> bool:
        try:
            if exc.code == 422:
                return True
        except AttributeError:
            pass
        try:
            if exc.response.status_code == 422:
                return True
        except AttributeError:
            pass
        try:
            if exc.status_code == 422:
                return True
        except AttributeError:
            pass
        err_str = str(exc).lower()
        if "unsupported" in err_str or "422" in err_str:
            return True
        return False

    def _is_blocked(exc: Exception) -> bool:
        from freedium_library.services.exceptions import UpstreamBlockedError
        if isinstance(exc, UpstreamBlockedError):
            return True
        try:
            if exc.code in (401, 403, 502):
                return True
        except AttributeError:
            pass
        try:
            if exc.response.status_code in (401, 403, 502):
                return True
        except AttributeError:
            pass
        try:
            if exc.status_code in (401, 403, 502):
                return True
        except AttributeError:
            pass
        err_str = str(exc).lower()
        if (
            "403" in err_str
            or "forbidden" in err_str
            or "datadome" in err_str
            or "captcha" in err_str
            or "turnstile" in err_str
            or "soft-block" in err_str
            or "soft_block" in err_str
        ):
            return True
        return False

    async def _render_inline(timeout: float | None) -> RenderResponse:
        """Resolve + render the content, optionally under a time budget.

        When `timeout` is set, each render coroutine is wrapped in
        `asyncio.wait_for`; a slow (cold) render raises asyncio.TimeoutError
        which the caller turns into a worker hand-off. When `timeout` is
        None the render runs to completion (broker-down fallback path).
        """

        async def _wait(coro):
            # Cap concurrent renders per process. The acquire is inside the
            # wait_for budget, so when the cap is saturated a contended request
            # times out and offloads to the worker instead of blocking forever.
            from freedium_library.api.render_limit import render_semaphore

            async def _guarded():
                async with render_semaphore:
                    return await coro

            if timeout is None:
                return await _guarded()
            return await asyncio.wait_for(_guarded(), timeout=timeout)

        # Get resolver from app state
        resolver: ServiceResolver = http_request.app.state.service_resolver

        # Resolve the content to appropriate service
        service_name, service = await resolver.resolve(request.content)

        # Render using the resolved service. For Medium, use the *_and_metadata
        # variants so we can populate the recent-posts feed in the same GraphQL
        # fetch — no extra round-trip just for feed data. The render_semaphore
        # cap is applied inside _wait (under the INLINE_BUDGET), so a contended
        # burst offloads to the worker rather than thrashing the CPU.
        if service_name == "medium" and isinstance(service, MediumService):
            if request.frontmatter:
                markdown, metadata = await _wait(
                    service.arender_with_frontmatter_and_metadata(request.content)
                )
            else:
                markdown, metadata = await _wait(
                    service.arender_with_metadata(request.content)
                )
            await _record_recent(http_request, metadata)
        else:
            if request.frontmatter:
                markdown = await _wait(
                    service.arender_with_frontmatter(request.content)
                )
            else:
                markdown = await _wait(service.arender(request.content))

        # Write to L2 rendered cache (async via TaskIQ)
        if rendered_cache is not None:
            from freedium_library.tasks.cache import write_rendered_cache
            try:
                await write_rendered_cache.kiq(request.content, markdown, service_name)
            except Exception as exc:
                logger.warning(f"Failed to enqueue write_rendered_cache: {exc}")

        log_successful_render(
            request.content, "inline", client_ua,
            render_ms=(time.perf_counter() - t0) * 1000,
        )
        return RenderResponse(
            markdown=markdown, service=service_name, cache_status="inline"
        )

    with track_render(ARTICLE_RENDER) as ctx:
        try:
            # Render inline with a short budget. L1-warm articles return in
            # well under INLINE_BUDGET and never touch the worker queue.
            return await _render_inline(timeout=INLINE_BUDGET)

        except asyncio.TimeoutError:
            # Genuinely slow (cold / L1 miss). The wait_for already cancelled
            # the render. Hand off to the TaskIQ worker and let the frontend
            # poll for the result.
            try:
                dispatch = await render_article_async.kiq(
                    content=request.content,
                    frontmatter=request.frontmatter,
                )
            except Exception:
                # Broker unreachable — serve the article inline anyway,
                # just slowly (no budget). Preserve error handling below.
                try:
                    return await _render_inline(timeout=None)
                except (ServiceResolutionError, InvalidMediumServicePathError) as e:
                    ctx.set_outcome("parser_failure")
                    log_errored_link(request.content, "parser_failure", None, str(e), client_ua=client_ua)
                    raise HTTPException(status_code=404, detail=str(e)) from e
                except BaseServiceError as e:
                    outcome = "parser_failure" if e.status_code in (404, 422) else "network_error"
                    ctx.set_outcome(outcome)
                    log_errored_link(request.content, outcome, None, str(e), client_ua=client_ua)
                    raise HTTPException(status_code=e.status_code, detail=str(e)) from e
                except Exception as e:
                    if _is_not_found(e):
                        ctx.set_outcome("parser_failure")
                        log_errored_link(request.content, "parser_failure", None, str(e), client_ua=client_ua)
                        raise HTTPException(status_code=404, detail="Article not found") from e
                    if _is_unsupported(e):
                        ctx.set_outcome("parser_failure")
                        log_errored_link(request.content, "parser_failure", None, str(e), client_ua=client_ua)
                        raise HTTPException(status_code=422, detail=str(e)) from e
                    if _is_blocked(e):
                        ctx.set_outcome("network_error")
                        log_errored_link(request.content, "network_error", None, str(e), client_ua=client_ua)
                        raise HTTPException(status_code=502, detail=str(e)) from e
                    ctx.set_outcome("network_error")
                    log_errored_link(request.content, "network_error", None, str(e), client_ua=client_ua)
                    raise HTTPException(
                        status_code=500,
                        detail=f"Error rendering content: {str(e)}",
                    ) from e
            return RenderResponse(
                markdown="",
                service="pending",
                cache_status="pending",
                task_id=dispatch.task_id,
            )

        except (ServiceResolutionError, InvalidMediumServicePathError) as e:
            ctx.set_outcome("parser_failure")
            log_errored_link(request.content, "parser_failure", None, str(e), client_ua=client_ua)
            raise HTTPException(status_code=404, detail=str(e)) from e
        except BaseServiceError as e:
            outcome = "parser_failure" if e.status_code in (404, 422) else "network_error"
            ctx.set_outcome(outcome)
            log_errored_link(request.content, outcome, None, str(e), client_ua=client_ua)
            raise HTTPException(status_code=e.status_code, detail=str(e)) from e
        except Exception as e:
            if _is_not_found(e):
                ctx.set_outcome("parser_failure")
                log_errored_link(request.content, "parser_failure", None, str(e), client_ua=client_ua)
                raise HTTPException(status_code=404, detail="Article not found") from e
            if _is_unsupported(e):
                ctx.set_outcome("parser_failure")
                log_errored_link(request.content, "parser_failure", None, str(e), client_ua=client_ua)
                raise HTTPException(status_code=422, detail=str(e)) from e
            if _is_blocked(e):
                ctx.set_outcome("network_error")
                log_errored_link(request.content, "network_error", None, str(e), client_ua=client_ua)
                raise HTTPException(status_code=502, detail=str(e)) from e
            ctx.set_outcome("network_error")
            log_errored_link(request.content, "network_error", None, str(e), client_ua=client_ua)
            raise HTTPException(
                status_code=500,
                detail=f"Error rendering content: {str(e)}",
            ) from e


def register_render_router(router: APIRouter) -> None:
    render_router = APIRouter(prefix="/render")

    # Universal endpoint - detects service automatically
    render_router.add_api_route(
        "",
        endpoint=render_universal,
        methods=["POST"],
        summary="Render content (universal)",
        description="Render any supported content type to Markdown. Automatically detects the service.",
        tags=["render"],
        response_model=RenderResponse,
    )

    # Legacy Medium-specific endpoint (kept for backwards compatibility)
    async def _render_medium(
        request: Request,
        post_id: str,
        frontmatter: bool = Query(False, description="Include YAML frontmatter"),
    ) -> PlainTextResponse:
        return await render_medium_post(
            post_id, include_frontmatter=frontmatter, request=request
        )

    render_router.add_api_route(
        "/medium/{post_id:path}",
        endpoint=_render_medium,
        methods=["GET"],
        summary="Render Medium post",
        description="Render a Medium post to Markdown format (legacy endpoint)",
        tags=["render"],
        response_class=PlainTextResponse,
    )

    # TaskIQ render poll endpoint — the frontend calls this after
    # receiving 202 {task_id} from render_universal.
    async def _poll_render_task(task_id: str):
        from freedium_library.tasks import result_backend

        try:
            ready = await result_backend.is_result_ready(task_id)
        except Exception:
            raise HTTPException(status_code=404, detail="Task not found")

        if not ready:
            return {"status": "pending"}

        result = await result_backend.get_result(task_id)
        if result.is_err:
            err = result.error
            if isinstance(err, (ServiceResolutionError, InvalidMediumServicePathError)) or (err is not None and _is_not_found(err)):
                return {
                    "status": "error",
                    "error": "Article not found",
                    "code": "ARTICLE_NOT_FOUND",
                    "status_code": 404,
                }
            if err is not None and _is_unsupported(err):
                return {
                    "status": "error",
                    "error": str(err),
                    "code": "UNSUPPORTED_SITE",
                    "status_code": 422,
                }
            if err is not None and _is_blocked(err):
                return {
                    "status": "error",
                    "error": str(err),
                    "code": "UPSTREAM_BLOCKED",
                    "status_code": 502,
                }
            # Don't leak raw internal exception details to the frontend
            return {
                "status": "error",
                "error": "Render failed — please try again",
                "code": "RENDER_ERROR",
                "status_code": 500,
            }

        data = result.return_value  # {"markdown", "service"}
        return {"status": "done", "markdown": data["markdown"], "service": data["service"]}

    render_router.add_api_route(
        "/poll/{task_id}",
        endpoint=_poll_render_task,
        methods=["GET"],
        summary="Poll a background render task",
        description=(
            "Called by the frontend while waiting for a TaskIQ-dispatched "
            "cold-cache render. Returns {status:'pending'} until the worker "
            "finishes, then {markdown,service,status:'done'} or {status:'error'}."
        ),
        tags=["render"],
    )

    _expected_secret = APIConfig().PDF_INTERNAL_SECRET

    async def _store_compiled_html(
        req: CompiledCacheRequest,
        http_request: Request,
        x_internal_secret: str = Header(..., alias="X-Internal-Secret"),
    ):
        if not hmac.compare_digest(x_internal_secret, _expected_secret):
            raise HTTPException(status_code=403, detail="Forbidden")

        key = re.sub(r"^(https?):/+", r"\1://", req.content.strip())
        rendered_cache = getattr(http_request.app.state, "rendered_cache", None)
        if rendered_cache is None:
            return {"stored": False}

        import json as _json

        try:
            cached = await rendered_cache.apull(key)
            if cached is None:
                return {"stored": False}
            data = _json.loads(cached.value)
            if not isinstance(data, dict) or "markdown" not in data:
                return {"stored": False}
            data["compiled"] = {"html": req.html, "article": req.article}
            await rendered_cache.apush(key, data)
            return {"stored": True}
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"Failed to store compiled HTML for {key}: {exc}")
            return {"stored": False}

    render_router.add_api_route(
        "/compiled",
        endpoint=_store_compiled_html,
        methods=["POST"],
        summary="Store compiled web HTML in L2 cache (internal)",
        tags=["render"],
    )

    async def _get_iframe_content(
        iframe_id: str,
        http_request: Request,
    ):
        """Serve embed payload for a Medium media id as JSON.

        Response shape: {"type": "gist", "files": [{filename, lang, code}...]}
        for GitHub-gist embeds (rendered by the frontend as native code
        blocks — iframes can't auto-resize to gist height), or
        {"type": "html", "html": ...} for everything else (Giphy, Twitter,
        YouTube — fixed-height srcdoc frames).

        Bounded to 15s: the FlareSolverr browser fallback can take 40-90s per
        cold id, which would trip the edge's 60s timeout (504) and leave the
        browser fetch hanging. On failure we 404 quickly — the client marks
        the iframe data-iframe-failed instead of hanging."""
        from fastapi.responses import JSONResponse

        from freedium_library.utils.cache.redis_ttl import RedisTTLCache

        cache: RedisTTLCache = getattr(http_request.app.state, "iframe_html_cache", None)
        if cache is None:
            cache = RedisTTLCache(namespace="iframe_html", ttl_seconds=86400)
            http_request.app.state.iframe_html_cache = cache

        inflight: dict[str, Any] = getattr(http_request.app.state, "iframe_inflight", None)
        if inflight is None:
            inflight = {}
            http_request.app.state.iframe_inflight = inflight

        payload = await _iframe_payload_cached(iframe_id, cache, inflight)
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    render_router.add_api_route(
        "/iframe/{iframe_id}",
        endpoint=_get_iframe_content,
        methods=["GET"],
        summary="Fetch embed HTML for a Medium media id",
        description=(
            "Used by the web frontend to lazily hydrate <iframe "
            "data-iframe-id> placeholders with their embed HTML (srcdoc)."
        ),
        tags=["render"],
    )

    router.include_router(render_router)
