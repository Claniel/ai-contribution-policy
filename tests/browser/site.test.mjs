// Browser test of the index page: data loads, lookup, filters, mobile layout and accessibility.
// SITE is the folder with index.html and data/index.json; SHOTS gets screenshots.
import { createServer } from "node:http";
import { readFile, mkdir } from "node:fs/promises";
import { extname, join, normalize, resolve } from "node:path";
import { createRequire } from "node:module";
import { chromium } from "playwright";

const require = createRequire(import.meta.url);
const axeSource = await readFile(require.resolve("axe-core/axe.min.js"), "utf8");
const SITE = resolve(process.env.SITE || "../../_site");
const SHOTS = process.env.SHOTS ? resolve(process.env.SHOTS) : null;
const TYPES = {
  ".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
  ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".md": "text/markdown; charset=utf-8",
  ".csv": "text/csv", ".txt": "text/plain",
};

const server = createServer(async (req, res) => {
  const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
  const file = normalize(join(SITE, path.endsWith("/") ? path + "index.html" : path));
  if (!file.startsWith(SITE)) { res.writeHead(403); res.end(); return; }
  try {
    const body = await readFile(file);
    res.writeHead(200, { "content-type": TYPES[extname(file)] || "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404); res.end("not found");
  }
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const BASE = `http://127.0.0.1:${server.address().port}/`;
const index = JSON.parse(await readFile(join(SITE, "data", "index.json"), "utf8"));

let failures = 0;
async function test(name, fn) {
  try {
    await fn();
    console.log(`ok   ${name}`);
  } catch (error) {
    failures++;
    console.log(`FAIL ${name}\n     ${String(error && error.stack || error).split("\n").slice(0, 4).join("\n     ")}`);
  }
}
function assert(cond, message) { if (!cond) throw new Error(message); }

const browser = await chromium.launch();
if (SHOTS) await mkdir(SHOTS, { recursive: true });

async function open(options = {}, hash = "") {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto(BASE + hash);
  await page.waitForSelector("#rows tr");
  return { page, context, errors };
}

async function axe(page, label) {
  await page.addScriptTag({ content: axeSource });
  const result = await page.evaluate(async () => await window.axe.run(document, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"] },
  }));
  const bad = result.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  assert(!bad.length, `${label}: ` + bad.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes[0].target} ` +
    ((v.nodes[0].any[0] || v.nodes[0].all[0] || {}).message || "")).join("; "));
}

const sample = (verdict) => index.repos.find((r) => r.verdict === verdict && r.evidence && r.evidence.length);
const forbids = sample("forbids");
const disclosure = sample("disclosure");
assert(forbids && disclosure, "the test index needs a forbids and a disclosure repository");

await test("loads the index, summary and rows without errors", async () => {
  const { page, context, errors } = await open({ viewport: { width: 1280, height: 900 } });
  const summary = await page.textContent("#summary");
  assert(summary.includes(`${index.total} popular repositories`), `summary: ${summary}`);
  const rows = await page.locator("#rows tr").count();
  assert(rows === Math.min(100, index.total), `rows ${rows}`);
  const title = await page.title();
  assert(/AI/.test(title), `title ${title}`);
  assert(await page.locator('link[rel="canonical"]').count() === 1, "canonical link");
  const ld = await page.locator('script[type="application/ld+json"]').allTextContents();
  ld.forEach((t) => JSON.parse(t));
  // the templates for maintainers load from the site
  await page.waitForFunction(() => /ai-policy: no-ai/.test(document.getElementById("tpl-noai").textContent));
  if (SHOTS) await page.screenshot({ path: join(SHOTS, "desktop.png"), fullPage: false });
  assert(!errors.length, "console errors: " + errors.join(" | "));
  await context.close();
});

await test("lookup by owner/repo shows the verdict card with a link to the line", async () => {
  const { page, context } = await open();
  await page.fill("#q", forbids.repo);
  await page.waitForFunction(() => location.hash.startsWith("#repo="));
  const card = page.locator("#answer .card.v-forbids");
  await card.waitFor();
  assert(!/For example/.test(await card.textContent()), "the card is the answer, not the example");
  assert((await card.textContent()).includes(forbids.repo), "card names the repo");
  const href = await card.locator("a.ln").first().getAttribute("href");
  assert(href === forbids.evidence[0].url, `evidence link ${href}`);
  assert(page.url().endsWith("#repo=" + encodeURIComponent(forbids.repo.toLowerCase())), `hash ${page.url()}`);
  assert(await page.locator("#more").isHidden(), "no Show more button for a short list");
  const first = await page.locator("#rows tr").first().textContent();
  assert(first.includes(forbids.repo.split("/")[1]), "exact match is the first row");
  await context.close();
});

await test("lookup accepts a full GitHub URL and a deep link", async () => {
  const { page, context } = await open({}, "#repo=" + encodeURIComponent(disclosure.repo));
  await page.locator("#answer .card.v-disclosure").waitFor();
  await page.fill("#q", "https://github.com/" + forbids.repo + "/pulls?q=is%3Aopen");
  await page.locator("#answer .card.v-forbids").waitFor();
  await context.close();
});

await test("a repository that is not in the index gets the command to check it", async () => {
  const { page, context } = await open();
  await page.fill("#q", "someone-unknown/not-a-real-repo-xyz");
  await page.waitForFunction(() => /not in the index/.test(document.getElementById("answer").textContent));
  const cmd = await page.textContent("#cmd-one");
  assert(cmd.endsWith("check someone-unknown/not-a-real-repo-xyz"), cmd);
  const empty = await page.textContent("#rows");
  assert(/No repository matches/.test(empty), "empty table message");
  await context.close();
});

await test("verdict chips filter the table", async () => {
  const { page, context } = await open();
  for (const v of ["disclosure", "allowed", "agents", "unclear", "none"]) {
    await page.click(`#verdict-filters [data-verdict="${v}"]`);
  }
  assert(await page.getAttribute('#verdict-filters [data-verdict="none"]', "aria-pressed") === "false", "aria-pressed");
  const pills = await page.locator("#rows .pill").allTextContents();
  assert(pills.length === index.counts.forbids, `forbids rows ${pills.length} vs ${index.counts.forbids}`);
  assert(pills.every((p) => p === "forbids"), "only forbids: " + [...new Set(pills)].join(","));
  await page.selectOption("#sort", "name");
  const names = await page.locator("#rows td.repo a").allTextContents();
  const sorted = [...names].sort((a, b) => a.toLowerCase() < b.toLowerCase() ? -1 : 1);
  assert(JSON.stringify(names) === JSON.stringify(sorted), "sorted by name");
  await context.close();
});

await test("language filter", async () => {
  const { page, context } = await open();
  const lang = index.repos.find((r) => r.language).language;
  await page.selectOption("#lang", lang);
  const langs = await page.locator("#rows .lang").allTextContents();
  assert(langs.length && langs.every((l) => l === lang), `languages ${[...new Set(langs)]}`);
  await context.close();
});

await test("phone layout has no sideways scrolling", async () => {
  const { page, context } = await open({ viewport: { width: 375, height: 800 }, isMobile: true, hasTouch: true });
  await page.fill("#q", forbids.repo);
  await page.waitForFunction(() => location.hash.startsWith("#repo="));
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  assert(overflow <= 0, `page is ${overflow}px wider than the screen`);
  if (SHOTS) await page.screenshot({ path: join(SHOTS, "phone.png"), fullPage: false });
  await context.close();
});

for (const scheme of ["light", "dark"]) {
  await test(`accessibility (axe-core, ${scheme})`, async () => {
    const { page, context } = await open({ colorScheme: scheme, viewport: { width: 1280, height: 900 } });
    await page.fill("#q", forbids.repo);
    await page.waitForFunction(() => location.hash.startsWith("#repo="));
    await page.locator("#answer .card").waitFor();
    await page.click('#verdict-filters [data-verdict="none"]');  // a chip that is off must stay readable
    await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
    await axe(page, scheme);
    if (SHOTS) await page.screenshot({ path: join(SHOTS, `${scheme}.png`), fullPage: false });
    await context.close();
  });
}

await test("keyboard: the search box and chips are reachable and show focus", async () => {
  const { page, context } = await open();
  await page.focus("#q");
  let found = false;
  for (let i = 0; i < 40 && !found; i++) {
    await page.keyboard.press("Tab");
    found = await page.evaluate(() => document.activeElement && document.activeElement.matches("#verdict-filters .chip"));
  }
  assert(found, "a chip gets focus with Tab");
  const outline = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
  assert(outline !== "none", "focus outline is visible");
  await page.keyboard.press("Enter");
  assert(await page.evaluate(() => document.activeElement.getAttribute("aria-pressed")) === "false", "Enter toggles the chip");
  await context.close();
});

await browser.close();
server.close();
console.log(failures ? `\n${failures} failed` : "\nall passed");
process.exit(failures ? 1 : 0);
