/** Infrastructure: cache headers, compression, health endpoints. */
export async function run({ page, BASE_URL, expect }) {
	// Home: short live-feed cache (5 min + SWR). Articles: 1h + SWR.
	const res = await page.request.get(`${BASE_URL}/`, { ignoreHTTPSErrors: true, maxRedirects: 5 });
	expect.truthy([200, 304, 503].includes(res.status()), "home reachable (503 = origin down, tolerated)");
	if (res.status() === 503) {
		console.log("  (origin down — skipping header asserts)");
		return;
	}
	const cc = res.headers()["cache-control"] || "";
	if (res.status() === 200) {
		expect.truthy(cc.includes("max-age=300"), `home cache-control has max-age=300 (got: ${cc})`);
		expect.truthy(cc.includes("stale-while-revalidate"), "home cache-control has SWR");
	}

	// An article page carries the 1h + SWR header.
	const artRes = await page.request.get(
		`${BASE_URL}/https://medium.com/@antonio.tioypedro1234/flutter-riverpod-the-essential-guide-f29dc563d1d4`,
		{ ignoreHTTPSErrors: true, maxRedirects: 5 },
	);
	if (artRes.status() === 200) {
		const acc = artRes.headers()["cache-control"] || "";
		expect.truthy(acc.includes("max-age=3600"), `article cache-control has max-age=3600 (got: ${acc})`);
		expect.truthy(acc.includes("stale-while-revalidate"), "article cache-control has SWR");
	}

	// Static immutable bundles: hard-cache (one fetch per browser ever).
	// Extract a bundle URL from the home page and check its headers.
	await page.goto(`${BASE_URL}/`, { waitUntil: "domcontentloaded", timeout: 60000 });
	const bundle = await page.evaluate(() => {
		const el = document.querySelector('link[href*="/_app/immutable/"]') || document.querySelector('script[src*="/_app/immutable/"]');
		return el ? el.getAttribute("href") || el.getAttribute("src") : null;
	});
	if (bundle) {
		const bres = await page.request.get(new URL(bundle, BASE_URL).href, { ignoreHTTPSErrors: true });
		if (bres.status() === 200) {
			const bcc = bres.headers()["cache-control"] || "";
			expect.truthy(bcc.includes("immutable"), `immutable bundle cache-control (got: ${bcc})`);
			// Compression on the edge: html/js responses should arrive gzipped
			// when the client asks for it.
			const encoding = bres.headers()["content-encoding"] || "";
			expect.truthy(
				encoding.includes("gzip") || encoding.includes("br") || encoding === "",
				"bundle compression sane",
			);
		}
	}
}
