// Draw one hero as a picture.
//
//   node scripts/hero-art.mjs <html-file> <out-dir>
//
// The page is a hero composed in HTML and CSS — the brand's fonts, colours and
// photograph — at 600 CSS pixels wide. This photographs the `#hero` element at
// two device pixels per CSS pixel, twice: once as it is (`hero.png`) and once
// with its words hidden (`bare.png`), so the caller can measure what is
// actually behind each line of type rather than guess from the photograph.
//
// Prints one JSON object: the hero's size, every line of type with its box,
// size and colour, and whether the photograph loaded.
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const where = process.env.SENDOX_PLAYWRIGHT_DIR;
const loaded = where
  ? await import(pathToFileURL(join(where, "node_modules", "playwright", "index.js")).href)
  : await import("playwright");
const chromium = loaded.chromium ?? loaded.default?.chromium;
if (!chromium) {
  console.error("playwright was found but has no chromium export");
  process.exit(2);
}

const [file, outDir] = process.argv.slice(2);
if (!file || !outDir) {
  console.error("usage: node scripts/hero-art.mjs <html-file> <out-dir>");
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({
  viewport: { width: 600, height: 900 },
  deviceScaleFactor: 2,
});
await page
  .goto("file://" + resolve(file), { waitUntil: "domcontentloaded", timeout: 20000 })
  .catch(() => {});
await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});
// A web font that has not arrived is a hero photographed in the fallback.
await page.evaluate(() => document.fonts.ready).catch(() => {});

const measured = await page.evaluate(() => {
  const hero = document.getElementById("hero");
  const frame = hero.getBoundingClientRect();
  const type = [...hero.querySelectorAll("[data-type]")].map((node) => {
    const box = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    const range = document.createRange();
    range.selectNodeContents(node);
    const lines = new Set([...range.getClientRects()].map((rect) => Math.round(rect.top)));
    return {
      kind: node.getAttribute("data-type"),
      box: [box.left - frame.left, box.top - frame.top, box.width, box.height],
      size: parseFloat(style.fontSize),
      color: style.color,
      family: style.fontFamily,
      lines: lines.size,
      over: node.getAttribute("data-over") ?? "",
    };
  });
  const photo = hero.querySelector("img[data-photo]");
  return {
    width: Math.round(frame.width),
    height: Math.round(frame.height),
    overflow: Math.max(0, hero.scrollWidth - hero.clientWidth),
    type,
    photo: photo ? photo.complete && photo.naturalWidth > 0 : null,
  };
});

const hero = page.locator("#hero");
await hero.screenshot({ path: resolve(outDir, "hero.png") });
await page.addStyleTag({ content: "[data-type], .mark { visibility: hidden !important; }" });
await hero.screenshot({ path: resolve(outDir, "bare.png") });
await browser.close();

console.log(JSON.stringify(measured));
