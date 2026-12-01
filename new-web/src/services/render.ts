import apiFetch from "@/api";

interface RenderResponse {
	markdown: string;
	service: string;
	cache_status?: string;
	// Set (truthy) ONLY when the backend dispatched a cold render to the
	// TaskIQ worker and returned {task_id, cache_status:"pending"}. On a
	// synchronous render / cache hit this is null or absent.
	task_id?: string | null;
	compiled?: { html: string; article: unknown } | null;
}

type RenderApiResponse = RenderResponse;

/**
 * Poll the backend's /render/poll/{taskId} endpoint until the
 * TaskIQ worker finishes rendering the article. Back off from
 * 1s → 2s → 4s up to 8s to avoid hammering Redis on long renders.
 */
async function pollTask(taskId: string, maxWaitMs = 180_000): Promise<RenderResponse> {
	const deadline = Date.now() + maxWaitMs;
	let interval = 1000;

	while (Date.now() < deadline) {
		await new Promise((r) => setTimeout(r, interval));
		if (interval < 8000) interval = Math.min(interval * 2, 8000);

		const poll = await apiFetch<{ markdown?: string; service?: string; status: string }>(
			`/render/poll/${taskId}`,
		);

		if (poll.status === "done") {
			return {
				markdown: poll.markdown!,
				service: poll.service!,
				cache_status: "miss",
			};
		}
		if (poll.status === "error") {
			const pollErr = poll as { error?: string; code?: string; status_code?: number };
			if (pollErr.code === "ARTICLE_NOT_FOUND" || pollErr.status_code === 404) {
				throw new Error("ARTICLE_NOT_FOUND");
			}
			if (pollErr.code === "UNSUPPORTED_SITE" || pollErr.status_code === 422) {
				const err = new Error("UPSTREAM_422") as Error & { detail?: string };
				if (pollErr.error) err.detail = pollErr.error;
				throw err;
			}
			if (pollErr.code === "UPSTREAM_BLOCKED" || pollErr.status_code === 502) {
				const err = new Error("UPSTREAM_502") as Error & { detail?: string };
				if (pollErr.error) err.detail = pollErr.error;
				throw err;
			}
			throw new Error("RENDER_ERROR");
		}
		// status === "pending" — keep polling
	}
	throw new Error("RENDER_ERROR: timed out waiting for render");
}

export async function render(
	content: string,
	frontmatter = false,
	clientUa = "",
): Promise<RenderResponse> {
	let response: RenderApiResponse | undefined;
	try {
		const headers: Record<string, string> = { "Content-Type": "application/json" };
		if (clientUa) headers["X-Client-UA"] = clientUa;
		response = await apiFetch<RenderApiResponse>("/render", {
			method: "POST",
			body: JSON.stringify({ content, frontmatter }),
			headers,
		});
	} catch (err: unknown) {
		const errObj = err as {
			status?: number;
			statusCode?: number;
			data?: { detail?: string };
			response?: { status?: number; _data?: { detail?: string } };
		};
		const status = errObj?.status ?? errObj?.statusCode ?? errObj?.response?.status;
		const detail = errObj?.data?.detail ?? errObj?.response?._data?.detail;
		if (typeof status === "number") {
			if (status === 404 || (detail && detail.includes("404"))) {
				throw new Error("ARTICLE_NOT_FOUND");
			}
			if (status === 422 || (detail && detail.toLowerCase().includes("unsupported"))) {
				const error = new Error("UPSTREAM_422") as Error & { detail?: string };
				if (detail) error.detail = detail;
				throw error;
			}
			if (status === 502 || status === 403 || (detail && (detail.toLowerCase().includes("blocked") || detail.includes("403")))) {
				const error = new Error("UPSTREAM_502") as Error & { detail?: string };
				if (detail) error.detail = detail;
				throw error;
			}
			const error = new Error(`UPSTREAM_${status}`) as Error & { detail?: string };
			if (detail) {
				error.detail = detail;
			}
			throw error;
		}
		throw err;
	}

	if (!response) throw new Error("Failed to render content");

	// Cold cache: the backend dispatched the render to the TaskIQ worker
	// and returned a task_id (with cache_status "pending"). Poll until the
	// worker's result is ready. A synchronous render / cache hit has no
	// task_id and is returned directly.
	if (response.task_id) {
		return pollTask(response.task_id);
	}

	return response;
}

export async function saveCompiledHtml(
	content: string,
	html: string,
	article: unknown,
): Promise<void> {
	const secret = process.env.PDF_SERVICE_SECRET ?? process.env.PDF_INTERNAL_SECRET ?? "";
	if (!secret) return;
	try {
		await apiFetch("/render/compiled", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Internal-Secret": secret,
			},
			body: JSON.stringify({ content, html, article }),
		});
	} catch {
		// Best-effort cache warm — never fail a render over it.
	}
}
