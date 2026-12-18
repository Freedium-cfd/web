/**
 * Minimal E2E runner — no test-framework dependency.
 *
 * Usage:
 *   cd e2e && npm install
 *   BASE_URL=https://freedium-mirror.cfd node run.mjs [spec-name ...]
 *
 * Specs live in ./specs/*.spec.mjs and export `async function run({ page, BASE_URL, expect })`.
 * Uses the system chromium; override with CHROME_PATH.
 */
import { createRequire } from "node:module";
import { readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const BASE_URL = (process.env.BASE_URL || "https://freedium-mirror.cfd").replace(/\/$/, "");
const CHROME = process.env.CHROME_PATH || "/usr/bin/chromium";

let pw;
try {
	pw = require("playwright-core");
} catch {
	console.error("playwright-core not installed. Run: cd e2e && npm install");
	process.exit(2);
}

const specsDir = path.join(path.dirname(fileURLToPath(import.meta.url)), "specs");
const requested = process.argv.slice(2);
const specFiles = readdirSync(specsDir)
	.filter((f) => f.endsWith(".spec.mjs"))
	.filter((f) => requested.length === 0 || requested.some((r) => f.startsWith(r)))
	.sort();

/** Tiny assert helpers passed to specs. */
const expect = {
	truthy: (value, msg) => {
		if (!value) throw new Error(`ASSERT: ${msg}`);
	},
	eq: (actual, expected, msg) => {
		if (actual !== expected) throw new Error(`ASSERT: ${msg} (got ${JSON.stringify(actual)}, want ${JSON.stringify(expected)})`);
	},
	gt: (actual, min, msg) => {
		if (!(actual > min)) throw new Error(`ASSERT: ${msg} (got ${actual}, want > ${min})`);
	},
};

const { chromium } = pw;
const browser = await chromium.launch({ headless: true, executablePath: CHROME });
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
// Skip the first-visit support dialog so specs can interact with the page.
await context.addInitScript(() => localStorage.setItem("freedium_support_1_1m_dismissed", "1"));

let passed = 0;
const failures = [];
for (const file of specFiles) {
	const { run } = await import(path.join(specsDir, file));
	const page = await context.newPage();
	const name = file.replace(/\.spec\.mjs$/, "");
	try {
		await run({ page, BASE_URL, expect });
		passed++;
		console.log(`  ok  ${name}`);
	} catch (err) {
		failures.push({ name, err });
		console.error(`FAIL  ${name}: ${err.message}`);
	} finally {
		await page.close();
	}
}
await browser.close();

console.log(`\n${passed} passed, ${failures.length} failed (${specFiles.length} specs)`);
process.exit(failures.length ? 1 : 0);
