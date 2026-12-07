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
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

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
  await page.goto("file://" + resolve(file), { waitUntil: "load" });
  // Pictures are the point of the photograph, so wait for them — but not
  // forever: a CDN that will not answer must not hang the pipeline.
  await page.waitForLoadState("networkidle", { timeout: 20000 }).catch(() => {});

  const measured = await page.evaluate(() => {
    const doc = document.documentElement;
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
      buttons.push({ text, lines: range.getClientRects().length });
    }

    // Vertical gaps between one visible band and the next. An email that
    // looks unfinished usually has one of these in it.
    const bands = [...document.querySelectorAll("table[role='presentation'] > tbody > tr > td")]
      .map((cell) => cell.getBoundingClientRect())
      .filter((box) => box.height > 8 && box.width > 40)
      .sort((one, two) => one.top - two.top);
    const gaps = [];
    for (let index = 1; index < bands.length; index += 1) {
      const gap = Math.round(bands[index].top - bands[index - 1].bottom);
      if (gap >= 60) gaps.push({ after: index, pixels: gap });
    }

    const images = [...document.querySelectorAll("img")].map((img) => ({
      alt: img.getAttribute("alt") ?? "",
      natural: [img.naturalWidth, img.naturalHeight],
      shown: [Math.round(img.clientWidth), Math.round(img.clientHeight)],
      loaded: img.complete && img.naturalWidth > 0,
    }));

    return {
      height: doc.scrollHeight,
      overflow: Math.max(0, doc.scrollWidth - doc.clientWidth),
      buttons,
      gaps,
      images,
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
