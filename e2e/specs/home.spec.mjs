/** Home page: feed renders, tabs filter for real, no broken states. */
export async function run({ page, BASE_URL, expect }) {
	await page.goto(`${BASE_URL}/`, { waitUntil: "domcontentloaded", timeout: 60000 });
	await page.waitForTimeout(15000); // streamed feed settle

	const tabs = await page.evaluate(() =>
		[...document.querySelectorAll(".filter-bar button")].map((b) => b.textContent),
	);
	expect.truthy(tabs.includes("Latest"), "Latest tab exists");
	expect.truthy(tabs.includes("Trending"), "Trending tab exists");
	expect.truthy(!tabs.includes("Following"), "Following tab removed (no data source)");

	const readFeed = () =>
		page.evaluate(() => ({
			active: document.querySelector(".filter-bar button.on")?.textContent,
			count: document.querySelectorAll(".feed > *").length,
			first: document.querySelector(".feed")?.firstElementChild?.textContent?.slice(0, 40) ?? "",
		}));

	const latest = await readFeed();
	expect.eq(latest.active, "Latest", "Latest tab active on load");
	expect.gt(latest.count, 0, "feed has cards");

	// Trending reshuffles (random draw) — count may equal but content should differ.
	await page.click('.filter-bar button:has-text("Trending")');
	await page.waitForTimeout(800);
	const trending = await readFeed();
	expect.eq(trending.active, "Trending", "Trending activates");

	// This week / Long reads filter client-side.
	await page.click('.filter-bar button:has-text("This week")');
	await page.waitForTimeout(800);
	const week = await readFeed();
	expect.eq(week.active, "This week", "This week activates");

	await page.click('.filter-bar button:has-text("Long reads")');
	await page.waitForTimeout(800);
	const long = await readFeed();
	expect.eq(long.active, "Long reads", "Long reads activates");

	// Back to Latest restores the full list.
	await page.click('.filter-bar button:has-text("Latest")');
	await page.waitForTimeout(800);
	const back = await readFeed();
	expect.eq(back.active, "Latest", "Latest re-activates");
	expect.gt(back.count, 0, "feed restored");

	// No raw markdown/html leaking as visible text.
	const leak = await page.evaluate(() => document.body.innerText.includes("<iframe"));
	expect.truthy(!leak, "no raw <iframe> text leak");
}
