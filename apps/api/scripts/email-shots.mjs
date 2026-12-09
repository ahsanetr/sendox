// Photograph a rendered email the way a reader meets it, and measure what a
// person would notice before they read a word.
//
//   node scripts/email-shots.mjs <html-file> <out-dir>
//
// Writes `desktop.png` (600px, the width every email client lays an email out
// at) and `mobile.png` (375px, a phone), and prints one JSON object on stdout
// describing both.
//
// The measurements are here rather than in the critique because a browser can
// answer them exactly and a model can only guess at them: how tall the email
// is, whether anything overflows sideways, whether a button's label wraps, and
// where the large empty gaps are. A critic told "there is a 220px gap below
// section 4" writes a useful instruction; one left to infer it from a picture
// invents one.
// Playwright is resolved from wherever it is installed, which is not always
// beside this script: the worker image installs it in `scripts/node_modules`
// next door, and a developer's checkout already has it in the web workspace
// for the mobile check. Node resolves a bare import from the *script's* tree
// and not from the working directory, so the location is passed in rather
// than guessed at — otherwise the same file works in one layout and not the
// other.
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
  console.error("usage: node scripts/email-shots.mjs <html-file> <out-dir>");
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch();

async function shoot(width, name) {
  const page = await browser.newPage({
    viewport: { width, height: 900 },
    // One device pixel per CSS pixel. A retina copy of a 3000px-tall email is
    // three megabytes, which is slow to store and no clearer to a critic
    // that downscales it anyway.
    deviceScaleFactor: 1,
  });
  // `load` waits for every subresource, so one slow image on somebody's CDN
  // takes the whole review down with it — which is what happened: a thirty
  // second timeout on an email whose pictures were fine except one.
  //
  // So: wait for the document, then give the pictures a bounded moment, then
  // photograph whatever is there. An image that never arrived shows up in
  // the measurements as one that did not load, which is a finding rather
  // than a failure.
  await page
    .goto("file://" + resolve(file), { waitUntil: "domcontentloaded", timeout: 20000 })
    .catch(() => {});
  await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});

  const measured = await page.evaluate(() => {
    const doc = document.documentElement;

    // Which band of the email an element belongs to. The renderer writes
    // `sx-<n>` on every stripe a band is drawn as, so a measurement can name
    // the band a repair has to be aimed at instead of a number counted off a
    // photograph.
    const bandOf = (node) => {
      for (let at = node; at && at !== document.body; at = at.parentElement) {
        const found = /(?:^|\s)sx-(\d+)(?:\s|$)/.exec(at.className?.baseVal ?? at.className ?? "");
        if (found) return Number(found[1]);
      }
      return 0;
    };
    const box = (rect) => [
      Math.round(rect.left),
      Math.round(rect.top + window.scrollY),
      Math.round(rect.width),
      Math.round(rect.height),
    ];

    const buttons = [];
    for (const anchor of document.querySelectorAll("a")) {
      const text = (anchor.textContent ?? "").trim();
      if (!text) continue;
      const background = getComputedStyle(anchor).backgroundColor;
      const painted =
        background &&
        background !== "transparent" &&
        !/rgba\(0, 0, 0, 0\)/.test(background);
      if (!painted) continue;
      const range = document.createRange();
      range.selectNodeContents(anchor);
      // Lines, not boxes. A label inside a span has two boxes on one line,
      // and counting boxes reported every such button as wrapped.
      const tops = new Set();
      for (const rect of range.getClientRects()) {
        if (rect.width > 1 && rect.height > 1) tops.add(Math.round(rect.top / 4));
      }
      buttons.push({ text, lines: Math.max(tops.size, 1), band: bandOf(anchor) });
    }

    // Each band: where it starts and how tall it is, over every stripe of it.
    const spans = new Map();
    for (const node of document.querySelectorAll("[class*='sx-']")) {
      const band = bandOf(node);
      const rect = node.getBoundingClientRect();
      if (!band || rect.height < 1) continue;
      const top = rect.top + window.scrollY;
      const seen = spans.get(band) ?? { top, bottom: top + rect.height };
      seen.top = Math.min(seen.top, top);
      seen.bottom = Math.max(seen.bottom, top + rect.height);
      spans.set(band, seen);
    }
    const sections = [...spans.entries()]
      .sort((one, two) => one[0] - two[0])
      .map(([band, span]) => ({
        band,
        top: Math.round(span.top),
        height: Math.round(span.bottom - span.top),
      }));

    // Vertical gaps between one visible band and the next. An email that
    // looks unfinished usually has one of these in it.
    const cells = [...document.querySelectorAll("table[role='presentation'] > tbody > tr > td")]
      .map((cell) => cell.getBoundingClientRect())
      .filter((rect) => rect.height > 8 && rect.width > 40)
      .sort((one, two) => one.top - two.top);
    const gaps = [];
    for (let index = 1; index < cells.length; index += 1) {
      const gap = Math.round(cells[index].top - cells[index - 1].bottom);
      if (gap >= 60) gaps.push({ after: index, pixels: gap });
    }

    const images = [...document.querySelectorAll("img")].map((img) => ({
      alt: img.getAttribute("alt") ?? "",
      src: img.getAttribute("src") ?? "",
      natural: [img.naturalWidth, img.naturalHeight],
      shown: [Math.round(img.clientWidth), Math.round(img.clientHeight)],
      loaded: img.complete && img.naturalWidth > 0,
      band: bandOf(img),
      box: box(img.getBoundingClientRect()),
      product: Boolean(img.closest(".product-img")),
    }));

    // Type against the flat colour behind it. Only where "behind it" is a
    // colour: type over a picture is measured where the picture is made.
    const channel = (value) => {
      const part = value / 255;
      return part <= 0.03928 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
    };
    const luminance = (rgb) => 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2]);
    const parsed = (colour) => {
      const found = /rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?/.exec(colour ?? "");
      return found ? { rgb: [+found[1], +found[2], +found[3]], alpha: found[4] === undefined ? 1 : +found[4] } : null;
    };
    const behind = (node) => {
      for (let at = node; at; at = at.parentElement) {
        const style = getComputedStyle(at);
        if (style.backgroundImage && style.backgroundImage !== "none") return null;
        const colour = parsed(style.backgroundColor);
        if (colour && colour.alpha > 0.95) return colour.rgb;
      }
      return [255, 255, 255];
    };
    const faint = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const judged = new Set();
    while (walker.nextNode()) {
      const text = walker.currentNode.textContent.trim();
      const parent = walker.currentNode.parentElement;
      if (text.length < 3 || !parent || judged.has(parent)) continue;
      judged.add(parent);
      const style = getComputedStyle(parent);
      const rect = parent.getBoundingClientRect();
      if (style.visibility === "hidden" || style.display === "none" || rect.width < 2 || rect.height < 2) continue;
      const ink = parsed(style.color);
      const ground = behind(parent);
      if (!ink || ink.alpha < 0.5 || !ground) continue;
      const one = luminance(ink.rgb);
      const two = luminance(ground);
      const ratio = (Math.max(one, two) + 0.05) / (Math.min(one, two) + 0.05);
      const size = parseFloat(style.fontSize);
      const large = size >= 24 || (size >= 18.5 && Number(style.fontWeight) >= 600);
      if (ratio < (large ? 3 : 4.5)) {
        faint.push({ text: text.slice(0, 60), ratio: Math.round(ratio * 10) / 10, size, band: bandOf(parent) });
      }
    }

    const firstProduct = images.find((image) => image.product && image.loaded);

    return {
      height: doc.scrollHeight,
      overflow: Math.max(0, doc.scrollWidth - doc.clientWidth),
      buttons,
      gaps,
      images,
      sections,
      faint: faint.slice(0, 12),
      firstProduct: firstProduct ? firstProduct.box[1] : null,
    };
  });

  await page.screenshot({ path: resolve(outDir, `${name}.png`), fullPage: true });
  await page.close();
  return { width, ...measured };
}

const desktop = await shoot(600, "desktop");
const mobile = await shoot(375, "mobile");
await browser.close();

console.log(JSON.stringify({ desktop, mobile }));
