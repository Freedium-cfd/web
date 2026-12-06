/**
 * Sync iframe contents with the page theme.
 *
 * Each iframe rendered by the backend is tagged with `data-iframe-id` and
 * served via `srcdoc`, which makes it same-origin to the parent page. We
 * inject (or remove) a `<style>` element directly into `iframe.contentDocument`
 * to override the upstream embed's colors when the page is in dark mode.
 *
 * No network round-trip on toggle, no srcdoc swap, no in-iframe state loss,
 * no scroll reset, no flash. Idempotent — safe to call repeatedly.
 *
 * Returns a disposer that removes any pending load listeners.
 */

const STYLE_ID = "freedium-theme-overrides";

const IFRAME_DARK_STYLES = `
body { background:#0c0c0c !important; color:#d4d4d4 !important; }
a, .gist a { color:#58a6ff !important; }
.gist,
.gist .gist-data,
.gist .gist-file,
.gist .gist-meta,
.gist .blob-wrapper,
.gist .blob-code-inner,
.gist .markdown-body,
.gist .markdown-body pre,
.gist .markdown-body code { background:#0c0c0c !important; color:#d4d4d4 !important; border-color:#2a2a2a !important; }
.gist .blob-num { background:#161616 !important; color:#6a6a6a !important; border-color:#2a2a2a !important; }
.gist .gist-meta,
.gist .gist-meta strong { color:#888 !important; }
.gist .pl-c  { color:#7a7a7a !important; }
.gist .pl-s,
.gist .pl-s1,
.gist .pl-pds { color:#a5d6a7 !important; }
.gist .pl-k,
.gist .pl-kos { color:#ff7b72 !important; }
.gist .pl-e,
.gist .pl-en { color:#d2a8ff !important; }
.gist .pl-c1,
.gist .pl-cn { color:#79c0ff !important; }
.gist .pl-v   { color:#ffa657 !important; }
`.trim();

// Set on the host <iframe> element once we've had a chance to inject (or
// confirm absent) the dark-theme overrides. Paired with a CSS rule in
// ArticlePage.css that hides un-themed iframes when dark mode is active —
// without this, the iframe paints its own light styles before our override
// lands and the user sees a FOUC flash on first load.
const THEMED_ATTR = "data-iframe-themed";

// Hydrated embeds: fetch the payload from our /api/iframe/{id} proxy.
//  - type "gist" → replace the iframe with native <pre><code> blocks (iframes
//    can't auto-resize to gist height).
//  - type "html" → set srcdoc with sandbox="allow-scripts" but WITHOUT
//    allow-same-origin — the srcdoc document gets a unique opaque origin, so
//    embed scripts (embedly, Giphy, Twitter) run while having no same-origin
//    access to the Freedium parent. Dark-theme injection can't reach opaque
//    frames, so they're marked themed immediately.
const EMBED_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox";

interface GistFilePayload {
	filename: string | null;
	lang: string;
	code: string;
}
type EmbedPayload =
	| { type: "gist"; files: GistFilePayload[] }
	| { type: "html"; html: string };

// In-flight + completed lazy loads of embed payloads per iframe id. Module-level
// so repeated mounts (SPA navigation, hydration) share one fetch.
const embedPayloadPromises = new Map<string, Promise<EmbedPayload | null>>();

function loadEmbedPayload(iframeId: string): Promise<EmbedPayload | null> {
	let p = embedPayloadPromises.get(iframeId);
	if (!p) {
		p = fetch(`/api/iframe/${iframeId}`)
			.then((res) => (res.ok ? res.json() : null))
			.catch(() => null);
		embedPayloadPromises.set(iframeId, p);
	}
	return p;
}

function escapeHtml(s: string): string {
	return s
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;");
}

// Client-side Shiki (dynamic import — the ~300KB chunk loads only on pages
// that actually contain gist embeds). Mirrors the SSR dual-theme output:
// github-light block shown in light mode, github-dark in dark mode.
let clientHighlighterPromise: Promise<{
	codeToHtml: (code: string, opts: { lang: string; theme: string }) => string;
}> | null = null;
const GIST_LANGS = new Set<string>();

function getClientHighlighter(langs: string[]) {
	if (!clientHighlighterPromise) {
		clientHighlighterPromise = (async () => {
			const { createHighlighter } = await import("shiki");
			const { createJavaScriptRegexEngine } = await import("shiki/engine/javascript");
			return createHighlighter({
				themes: ["github-light", "github-dark"],
				langs,
				engine: createJavaScriptRegexEngine({ forgiving: true }),
			});
		})();
	}
	return clientHighlighterPromise;
}

/** Upgrade plain gist <pre><code> blocks with Shiki dual-theme highlighting.
 * Text stays visible immediately; highlighting swaps in when the chunk loads. */
async function highlightGistBlocks(scope: HTMLElement): Promise<void> {
	try {
		const blocks = [...scope.querySelectorAll<HTMLElement>(".gist-block[data-lang]")];
		for (const b of blocks) GIST_LANGS.add(b.dataset.lang || "text");
		if (!GIST_LANGS.size) return;
		const highlighter = await getClientHighlighter([...GIST_LANGS]);
		for (const b of blocks) {
			if (b.dataset.highlighted) continue;
			const code = b.querySelector("code");
			if (!code) continue;
			const lang = b.dataset.lang || "text";
			const text = code.textContent || "";
			let lightHtml: string;
			let darkHtml: string;
			try {
				lightHtml = highlighter.codeToHtml(text, { lang, theme: "github-light" });
				darkHtml = highlighter.codeToHtml(text, { lang, theme: "github-dark" });
			} catch {
				b.dataset.highlighted = "fallback";
				continue;
			}
			const holder = document.createElement("div");
			holder.innerHTML =
				`<div class="dark:hidden">${lightHtml}</div>` +
				`<div class="hidden dark:block">${darkHtml}</div>`;
			code.replaceWith(holder);
			b.dataset.highlighted = "shiki";
		}
	} catch {
		// Highlighting is progressive enhancement — never break hydration.
	}
}

/** Build native code-block DOM for a gist payload and replace the iframe. */
function renderGistBlock(iframe: HTMLIFrameElement, files: GistFilePayload[]): HTMLElement {
	const wrapper = document.createElement("div");
	wrapper.className = "gist-block";
	if (files[0]?.lang) wrapper.dataset.lang = files[0].lang;
	for (const file of files) {
		const block = document.createElement("div");
		block.className = "gist-file";
		if (file.filename) {
			const header = document.createElement("div");
			header.className = "gist-file-header";
			header.textContent = file.filename;
			block.appendChild(header);
		}
		const pre = document.createElement("pre");
		const code = document.createElement("code");
		code.className = `language-${file.lang || "text"}`;
		code.textContent = file.code.replace(/\n$/, "");
		pre.appendChild(code);
		block.appendChild(pre);
		wrapper.appendChild(block);
	}
	iframe.replaceWith(wrapper);
	return wrapper;
}

async function hydrate(iframe: HTMLIFrameElement, iframeId: string): Promise<void> {
	const payload = await loadEmbedPayload(iframeId);
	iframe.removeAttribute("data-iframe-loading");
	if (!payload) {
		iframe.setAttribute("data-iframe-failed", "");
		return;
	}
	if (payload.type === "gist" && payload.files.length) {
		const block = renderGistBlock(iframe, payload.files);
		void highlightGistBlocks(block.parentElement ?? document.body);
		return;
	}
	iframe.setAttribute("sandbox", EMBED_SANDBOX);
	iframe.srcdoc = payload.html;
	// Opaque-origin srcdoc can't be themed from the parent — mark themed so
	// the dark-mode FOUC guard doesn't hide it.
	iframe.setAttribute(THEMED_ATTR, "");
}

export function applyTheme(iframe: HTMLIFrameElement, theme: "light" | "dark"): boolean {
	let doc: Document | null;
	try {
		doc = iframe.contentDocument;
	} catch {
		// Defensive: cross-origin would throw, but srcdoc iframes are same-origin.
		return false;
	}
	if (!doc?.documentElement) return false;
	// When an srcdoc iframe is first inserted the browser briefly exposes
	// an about:blank document (with an empty body) before replacing it with
	// the actual srcdoc content. If we themed that transient document the
	// subsequent srcdoc load would wipe our style. Skip empty/about:blank.
	if (!doc.body || doc.body.childNodes.length === 0) return false;
	const head = doc.head ?? doc.documentElement;
	const existing = doc.getElementById(STYLE_ID);
	if (theme === "dark") {
		if (!existing) {
			const style = doc.createElement("style");
			style.id = STYLE_ID;
			style.textContent = IFRAME_DARK_STYLES;
			head.appendChild(style);
		}
	} else if (existing) {
		existing.remove();
	}
	iframe.setAttribute(THEMED_ATTR, "");
	return true;
}

/** Hydrate all empty iframes tagged with data-iframe-id: fetch embed HTML
 * once per id and set srcdoc. Called from ArticlePage after content renders
 * (startIframeThemeSync's observer is not wired into the SvelteKit tree). */
export function hydrateIframes(rootSelector: string = ".prose"): void {
	const root = document.querySelector(rootSelector) ?? document;
	for (const iframe of root.querySelectorAll<HTMLIFrameElement>("iframe[data-iframe-id]")) {
		ensureIframeHydrated(iframe);
	}
}

function ensureIframeHydrated(iframe: HTMLIFrameElement) {
	const iframeId = iframe.getAttribute("data-iframe-id");
	if (!iframeId || iframe.getAttribute("srcdoc") || iframe.getAttribute("src")) return;
	if (iframe.hasAttribute("data-iframe-loading")) return;
	if (iframe.closest(".gist-block")) return;
	iframe.setAttribute("data-iframe-loading", "");
	void hydrate(iframe, iframeId);
}

export function startIframeThemeSync(
	getTheme: () => "light" | "dark",
	rootSelector: string = ".prose",
): () => void {
	const root = document.querySelector(rootSelector);
	if (!root) return () => {};

	const loadListeners = new Map<HTMLIFrameElement, () => void>();

	/** Apply or remove dark theme on a single iframe. If the iframe document
	 * isn't ready yet, waits for the load event (or readyState). Safe to call
	 * on already-themed iframes (idempotent). */
	function ensure(iframe: HTMLIFrameElement) {
		const iframeId = iframe.getAttribute("data-iframe-id");
		// Lazy hydration: backend emits empty iframes tagged with
		// data-iframe-id; fetch the embed HTML once and set srcdoc.
		if (iframeId && !iframe.getAttribute("srcdoc") && !iframe.getAttribute("src")) {
			if (iframe.hasAttribute("data-iframe-failed")) {
				// Previous fetch failed — don't retry on every observer tick.
				applyThemeIfReady(iframe);
				return;
			}
			if (!iframe.hasAttribute("data-iframe-loading")) {
				iframe.setAttribute("data-iframe-loading", "");
				loadEmbedHtml(iframeId).then((html) => {
					iframe.removeAttribute("data-iframe-loading");
					if (html) {
						iframe.srcdoc = html;
						applyThemeIfReady(iframe);
					} else {
						iframe.setAttribute("data-iframe-failed", "");
						iframe.setAttribute(THEMED_ATTR, "");
					}
				});
			}
			return;
		}
		applyThemeIfReady(iframe);
	}

	function applyThemeIfReady(iframe: HTMLIFrameElement) {
		const doc = iframe.contentDocument;
		// Try immediate — works when the iframe document is already parsed.
		if (doc?.documentElement) {
			applyTheme(iframe, getTheme());
			return;
		}
		// Not ready. If already loaded (readyState complete) but documentElement
		// is null, something went wrong — reveal anyway so it's not stuck hidden.
		if (doc?.readyState === "complete") {
			iframe.setAttribute(THEMED_ATTR, "");
			return;
		}
		// Still loading — register load listener.
		const onLoad = () => {
			applyTheme(iframe, getTheme());
			loadListeners.delete(iframe);
		};
		iframe.addEventListener("load", onLoad, { once: true });
		loadListeners.set(iframe, () => iframe.removeEventListener("load", onLoad));
	}

	// Re-theme ALL existing iframes (called on initial run AND on theme toggle
	// from the caller's $effect cleanup/rerun cycle, via observer).
	function themeAll() {
		for (const iframe of root!.querySelectorAll<HTMLIFrameElement>("iframe[data-iframe-id]")) {
			ensure(iframe);
		}
	}
	themeAll();

	// MutationObserver catches iframes added AFTER the initial scan — e.g.
	// when { @html content } renders them into the prose container AFTER the
	// $effect fired (a common Svelte streaming/dynamic-content race).
	const observer = new MutationObserver((mutations) => {
		for (const m of mutations) {
			for (const node of m.addedNodes) {
				if (node instanceof HTMLIFrameElement && node.hasAttribute("data-iframe-id")) {
					ensure(node);
				} else if (node instanceof Element) {
					for (const iframe of node.querySelectorAll<HTMLIFrameElement>("iframe[data-iframe-id]")) {
						ensure(iframe);
					}
				}
			}
		}
	});
	observer.observe(root, { childList: true, subtree: true });

	return () => {
		observer.disconnect();
		for (const off of loadListeners.values()) off();
		loadListeners.clear();
	};
}
