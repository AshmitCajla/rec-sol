// Screenshots of the main screens at 1440 / 768 / 375 px and a horizontal-overflow check on each.
//   API_URL=... WEB_URL=... E2E_EMAIL=... E2E_PASSWORD=... node e2e/responsive.mjs shotsDir [interviewId candidateId]
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const WEB = process.env.WEB_URL ?? "http://localhost:3000";
const [SHOTS, IV, CAND] = process.argv.slice(2);
const pages = [
  ["landing", "/"], ["dashboard", "/dashboard"], ["people", "/dashboard/people"], ["templates", "/dashboard/templates"],
  ["settings", "/dashboard/settings"],
  ...(IV ? [["job", `/dashboard/interviews/${IV}`], ["manage", `/dashboard/candidates?interview=${IV}`],
            ["review", `/dashboard/review?interview=${IV}${CAND ? `&candidate=${CAND}` : ""}`]] : []),
  ["architecture", "/architecture"],
];
const browser = await chromium.launch();
let bad = 0;
for (const width of [1440, 768, 375]) {
  const ctx = await browser.newContext({ viewport: { width, height: width === 375 ? 812 : 900 }, isMobile: width === 375, hasTouch: width === 375 });
  const p = await ctx.newPage();
  await p.goto(`${WEB}/login`);
  await p.waitForLoadState("networkidle");
  await p.locator("input[type=email]").fill(process.env.E2E_EMAIL);
  await p.locator("input[type=password]").fill(process.env.E2E_PASSWORD);
  await p.locator("form button[type=submit]").click();
  await p.waitForURL(/\/dashboard/, { timeout: 15000 });
  for (const [name, path] of pages) {
    await p.goto(`${WEB}${path}`);
    await p.waitForLoadState("networkidle");
    await p.waitForTimeout(400);
    const o = await p.evaluate(() => {
      const w = document.documentElement.clientWidth;
      const wide = [...document.querySelectorAll("body *")].filter((e) => {
        const r = e.getBoundingClientRect();
        if (r.width === 0 || r.right <= w + 1) return false;
        for (let a = e.parentElement; a; a = a.parentElement) {
          const s = getComputedStyle(a);
          if (/(auto|scroll|hidden)/.test(s.overflowX)) return false; // inside a scroll container: intended
        }
        return true;
      });
      return { scroll: document.documentElement.scrollWidth - w, el: wide.slice(0, 2).map((e) => `${e.tagName.toLowerCase()}.${String(e.className).slice(0, 40)}`) };
    });
    const ok = o.scroll <= 1;
    if (!ok) bad++;
    console.log(`${ok ? "OK  " : "WIDE"} ${width} ${name}${ok ? "" : ` +${o.scroll}px ${o.el.join(" ")}`}`);
    await p.screenshot({ path: `${SHOTS}/${width}-${name}.png`, fullPage: false });
  }
  await ctx.close();
}
await browser.close();
console.log(bad ? `${bad} page(s) scroll sideways` : "no page scrolls sideways");
