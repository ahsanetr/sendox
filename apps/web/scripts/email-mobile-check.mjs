// Open every rendered email at phone width and fail on anything that only
// looks right at 600px.
//
//   node scripts/email-mobile-check.mjs <dir-of-html-files>
//
// Two checks, both of which were real:
//
//   Buttons whose label wraps. A product grid that keeps its columns side by
//   side on a phone leaves a 50% column about 167px wide, and `HANDLE NÅ` set
//   at 13px with 2px of letter-spacing does not fit — so it breaks one letter
//   per line. Measuring line count catches that whatever the cause, including
//   a label nobody thought would be long.
//
//   Horizontal overflow, which is how a column that refused to stack shows up
//   even when nothing inside it happens to wrap.
import { chromium } from "playwright";
import { readdirSync } from "node:fs";
import { resolve } from "node:path";

const dir = process.argv[2];
if (!dir) {
  console.error("usage: node scripts/email-mobile-check.mjs <dir>");
  process.exit(2);
}

const WIDTH = 375;
const files = readdirSync(dir).filter((f) => f.endsWith(".html")).sort();
if (files.length === 0) {
  console.error(`no .html files in ${dir}`);
  process.exit(2);
}

const browser = await chromium.launch();
const failures = [];

for (const file of files) {
  const page = await browser.newPage({ viewport: { width: WIDTH, height: 900 } });
  await page.goto("file://" + resolve(dir, file), { waitUntil: "load" });
  await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});

  const result = await page.evaluate(() => {
    const wrapped = [];
    for (const a of document.querySelectorAll("a")) {
      const text = (a.textContent ?? "").trim();
      if (!text) continue;
      // A button is an anchor the renderer gave a background to. Footer and
      // in-copy links are not buttons and are allowed to wrap.
      const bg = getComputedStyle(a).backgroundColor;
      const painted = bg && bg !== "transparent" && !/rgba\(0, 0, 0, 0\)/.test(bg);
      if (!painted) continue;

      const lineHeight = parseFloat(getComputedStyle(a).lineHeight) || 0;
      const range = document.createRange();
      range.selectNodeContents(a);
      // Distinct line tops, not boxes: a label held on one line by a span
      // has a box for the link and a box for the span, on the same line.
      const lines = new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size;
      wrapped.push({ text, lines, lineHeight });
    }
    return {
      buttons: wrapped,
      scrollWidth: document.documentElement.scrollWidth,
    };
  });

  for (const b of result.buttons) {
    if (b.lines > 1) {
      failures.push(`${file}: button "${b.text}" wraps to ${b.lines} lines at ${WIDTH}px`);
    }
  }
  if (result.scrollWidth > WIDTH + 1) {
    failures.push(
      `${file}: page is ${result.scrollWidth}px wide at ${WIDTH}px — something did not stack`,
    );
  }
  const n = result.buttons.length;
  console.log(`  ${file.padEnd(34)} ${String(n).padStart(2)} buttons, ${result.scrollWidth}px wide`);
  await page.close();
}

await browser.close();

if (failures.length) {
  console.error("\nFAIL");
  for (const f of failures) console.error("  " + f);
  process.exit(1);
}
console.log(`\nOK — ${files.length} emails, no wrapped buttons, nothing overflowing ${WIDTH}px`);
