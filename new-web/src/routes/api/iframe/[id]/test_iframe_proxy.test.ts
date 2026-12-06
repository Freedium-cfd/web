/** Tests for the /api/iframe/[id] same-origin proxy route. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { GET } from "./+server";

const VALID_ID = "a".repeat(32);

function fakeEvent(id: string) {
	return { params: { id } } as unknown as Parameters<typeof GET>[0];
}

beforeEach(() => {
	vi.restoreAllMocks();
});

describe("GET /api/iframe/[id]", () => {
	it("rejects non-32-hex ids with 400", async () => {
		await expect(GET(fakeEvent("short"))).rejects.toMatchObject({ status: 400 });
		await expect(GET(fakeEvent("z".repeat(32)))).rejects.toMatchObject({ status: 400 });
	});

	it("proxies backend HTML with hard cache headers", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async () => new Response("<p>embed</p>", { status: 200 })),
		);
		const res = await GET(fakeEvent(VALID_ID));
		expect(res.status).toBe(200);
		expect(res.headers.get("content-type")).toContain("text/html");
		expect(res.headers.get("cache-control")).toBe("public, max-age=86400");
		expect(await res.text()).toBe("<p>embed</p>");
	});

	it("propagates backend 404 as SvelteKit error", async () => {
		vi.stubGlobal("fetch", vi.fn(async () => new Response("nope", { status: 404 })));
		await expect(GET(fakeEvent(VALID_ID))).rejects.toMatchObject({ status: 404 });
	});
});
