/** Article page: rendered prose, no error card, embeds hydrated. */
export async function run({ page, BASE_URL, expect }) {
	// A known-good Medium article with gist embeds (Flutter Riverpod guide).
	const url = `${BASE_URL}/https://medium.com/@antonio.tioypedro1234/flutter-riverpod-the-essential-guide-f29dc563d1d4`;
	await page.goto(url, { waitUntil: "domcontentloaded", timeout: 90000 });
	await page.waitForTimeout(40000); // hydration + lazy embed fetch settle

	// Full article renders.
	expect.gt(await page.evaluate(() => document.querySelectorAll(".prose").length), 0, "prose container present");

	// No error card / upstream block UI.
	expect.eq(await page.evaluate(() => document.querySelectorAll(".error-card").length), 0, "no error-card");
	// No raw html / placeholder leaks.
	expect.truthy(
		!(await page.evaluate(() => document.body.innerText.includes("Embedded content"))),
		"no 'Embedded content' placeholder",
	);
	expect.truthy(
		!(await page.evaluate(() => document.body.innerText.includes("<iframe"))),
		"no raw <iframe> text leak",
	);

	// Gist embeds convert to native code blocks (auto-height, highlighted).
	const gists = await page.evaluate(() => document.querySelectorAll(".prose .gist-block").length);
	expect.gt(gists, 0, "gist blocks rendered as native code blocks");
	const highlighted = await page.evaluate(
		() => document.querySelectorAll('.prose .gist-block[data-highlighted="shiki"]').length,
	);
	expect.gt(highlighted, 0, "gist blocks Shiki-highlighted");

	// Remaining embeds are hydrated srcdoc frames (not empty placeholders).
	const emptyIframes = await page.evaluate(() =>
		[...document.querySelectorAll("iframe[data-iframe-id]")].filter(
			(f) => !f.getAttribute("srcdoc") && !f.hasAttribute("data-iframe-failed"),
		).length,
	);
	expect.eq(emptyIframes, 0, "no unhydrated embed iframes");
}
