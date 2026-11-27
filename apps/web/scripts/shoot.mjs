// Screenshot the app for visual review. Signs in first, because every page
// behind the shell is useless to look at while signed out.
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const LABEL = process.argv[2] ?? "shot";
const OUT = resolve(dirname(fileURLToPath(import.meta.url)), "../../../docs/screenshots");
mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

const email = `shot-${Date.now()}@example.com`;
await page.goto("http://localhost:3000/", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(2500);
await page.screenshot({ path: `${OUT}/${LABEL}-signin.png` });

// The sign-in screen opens on the Create account tab, which is the one these
// fields belong to.
await page.fill("#signin-name", "Ahsan Ali");
await page.fill("#signin-email", email);
await page.fill("#signin-password", "Northwind2026");
await page.fill("#signin-workspace", "Northwind Supply");
await page.click('button[type="submit"]');
await page.waitForSelector("text=Confirm email address", { timeout: 20000 });
await page.screenshot({ path: `${OUT}/${LABEL}-verify.png` });
await page.click("text=Confirm email address");
await page.waitForSelector("text=Waiting on you", { timeout: 20000 });

for (const [route, name] of [
  ["/", "home"],
  ["/brand", "brand"],
  ["/contacts", "contacts"],
  ["/campaigns", "campaigns"],
  ["/flows", "flows"],
  ["/settings", "settings"],
  ["/dev", "system"],
]) {
  await page.goto(`http://localhost:3000${route}`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${OUT}/${LABEL}-${name}.png`, fullPage: true });
}

// The workspace switcher is the one piece of rail chrome that opens, so it gets
// a frame of its own rather than being reviewed only in its closed state.
await page.goto("http://localhost:3000/", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(2000);
await page.click('aside button[aria-expanded]');
await page.waitForTimeout(400);
await page.screenshot({ path: `${OUT}/${LABEL}-switcher.png` });
await page.keyboard.press("Escape");

// What font is the browser actually using, and did the design's measurements
// survive the build? The whole reason for this script.
const report = await page.evaluate(() => {
  const aside = document.querySelector("aside");
  const style = getComputedStyle(document.documentElement);
  return {
    font: getComputedStyle(document.body).fontFamily,
    baseSize: getComputedStyle(document.body).fontSize,
    canvas: style.getPropertyValue("--canvas").trim(),
    primary: style.getPropertyValue("--primary").trim(),
    railWidth: aside ? Math.round(aside.getBoundingClientRect().width) : 0,
    docHeight: document.documentElement.scrollHeight,
  };
});
console.log(JSON.stringify(report, null, 2));
await browser.close();
