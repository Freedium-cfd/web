import { error } from "@sveltejs/kit";
import type { RequestHandler } from "./$types";
import config from "@/config";

const IFRAME_ID_RE = /^[a-f0-9]{32}$/i;

/** Proxy the backend's embed-HTML endpoint so the browser can lazily
 * hydrate <iframe data-iframe-id> placeholders same-origin. */
export const GET: RequestHandler = async ({ params }) => {
	const id = params.id ?? "";
	if (!IFRAME_ID_RE.test(id)) {
		throw error(400, "Invalid iframe id");
	}

	const backendUrl = `${config.API_URL}/render/iframe/${id}`;
	const res = await fetch(backendUrl, {
		headers: { accept: "text/html" },
	});
	if (!res.ok) {
		throw error(res.status, `Backend returned ${res.status}`);
	}

	const body = await res.text();
	return new Response(body, {
		status: 200,
		headers: {
			"content-type": "text/html; charset=utf-8",
			// Embed HTML is immutable per media id (Medium's stored embedly
			// payload) — cache hard at the edge and in the browser.
			"cache-control": "public, max-age=86400",
		},
	});
};
