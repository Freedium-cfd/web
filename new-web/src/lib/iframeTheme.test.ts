/** Tests for iframe lazy hydration: gist → native code block, html → srcdoc,
 * failure → data-iframe-failed, Shiki highlight upgrade. */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { hydrateIframes } from "./iframeTheme";

// Mock the shiki dynamic import so the highlight upgrade runs without the
// real (heavy) chunk.
vi.mock("shiki", () => ({
	createHighlighter: vi.fn(async () => ({
		codeToHtml: vi.fn(
			(code: string, opts: { lang: string; theme: string }) =>
				`<pre class="shiki theme-${opts.theme}"><code>${escapeHtml(code)}</code></pre>`,
		),
	})),
}));
vi.mock("shiki/engine/javascript", () => ({
	createJavaScriptRegexEngine: vi.fn(() => ({})),
}));

function escapeHtml(s: string): string {
	return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function fixture(iframeHtml: string): HTMLElement {
	const root = document.createElement("div");
	root.className = "prose";
	root.innerHTML = iframeHtml;
	document.body.appendChild(root);
	return root;
}

beforeEach(() => {
	document.body.innerHTML = "";
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => Response.error("no fetch expected")),
	);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("hydrateIframes", () => {
	it("replaces a gist payload iframe with native code blocks", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async () =>
				Response.json({
					type: "gist",
					files: [{ filename: "main.dart", lang: "dart", code: "void main() {}\n" }],
				}),
			),
		);
		const root = fixture('<iframe data-iframe-id="' + "a".repeat(32) + '"></iframe>');

		hydrateIframes();
		// Flush the hydration promise chain (fetch + microtasks).
		await new Promise((r) => setTimeout(r, 20));

		const block = root.querySelector(".gist-block");
		expect(block).toBeTruthy();
		expect(block!.querySelector(".gist-file-header")?.textContent).toBe("main.dart");
		expect(block!.querySelector("code")?.textContent).toBe("void main() {}");
		expect(root.querySelector("iframe[data-iframe-id]")).toBeNull();
	});

	it("sets srcdoc + permissive sandbox for an html payload", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async () => Response.json({ type: "html", html: "<p>embed</p>" })),
		);
		const root = fixture('<iframe data-iframe-id="' + "b".repeat(32) + '"></iframe>');

		hydrateIframes();
		await new Promise((r) => setTimeout(r, 20));

		const iframe = root.querySelector("iframe[data-iframe-id]")!;
		expect(iframe.getAttribute("srcdoc")).toBe("<p>embed</p>");
		expect(iframe.getAttribute("sandbox")).toContain("allow-scripts");
		expect(iframe.hasAttribute("data-iframe-themed")).toBe(true);
	});

	it("marks data-iframe-failed when the payload fetch fails", async () => {
		vi.stubGlobal("fetch", vi.fn(async () => Response.error("boom")));
		const root = fixture('<iframe data-iframe-id="' + "c".repeat(32) + '"></iframe>');

		hydrateIframes();
		await new Promise((r) => setTimeout(r, 20));

		const iframe = root.querySelector("iframe[data-iframe-id]")!;
		expect(iframe.hasAttribute("data-iframe-failed")).toBe(true);
		expect(iframe.getAttribute("srcdoc")).toBeNull();
	});

	it("upgrades gist blocks with shiki dual-theme output", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async () =>
				Response.json({
					type: "gist",
					files: [{ filename: null, lang: "python", code: "print(1)\n" }],
				}),
			),
		);
		const root = fixture('<iframe data-iframe-id="' + "d".repeat(32) + '"></iframe>');

		hydrateIframes();
		// Wait for hydration + the async shiki import/upgrade.
		await new Promise((r) => setTimeout(r, 60));

		const block = root.querySelector(".gist-block")!;
		expect(block.getAttribute("data-highlighted")).toBe("shiki");
		expect(block.querySelectorAll("pre.shiki").length).toBe(2);
		expect(block.querySelectorAll(".dark\\:hidden, .hidden.dark\\:block").length).toBe(2);
	});
});
