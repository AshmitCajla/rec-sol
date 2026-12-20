// Recruiter session in Chromium, Firefox and WebKit (Safari's engine):
//   API_URL=http://127.0.0.1:8001 WEB_URL=http://localhost:3002 node e2e/auth-session.mjs
// Sign-in goes through the site's own origin (/api/auth proxy), so the httpOnly refresh cookie is first-party.
// Checks: login, reload, internal navigation, a second tab, browser restart (saved cookies), logout, and that a
// cookie copied before logout no longer works. Uses a throwaway account on a local or test deployment only.
import { createRequire } from "node:module";
const pw = createRequire(import.meta.url)("playwright");

const API = process.env.API_URL ?? "http://localhost:8000";
const WEB = process.env.WEB_URL ?? "http://localhost:3000";
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
};

// A throwaway account, or E2E_EMAIL / E2E_PASSWORD of an existing test account (registration is rate limited).
const email = process.env.E2E_EMAIL ?? `e2e-auth-${Date.now()}@example.com`;
const password = process.env.E2E_PASSWORD ?? `pw-${Math.random().toString(36).slice(2)}-${Date.now()}`;
if (!process.env.E2E_EMAIL) {
  const reg = await fetch(`${API}/api/auth/register`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, name: "E2E Recruiter", password, organization_name: "E2E Org" }),
  });
  if (!reg.ok) throw new Error(`register: ${reg.status} ${await reg.text()}`);
}

const onDashboard = async (page) => {
  await page.waitForLoadState("networkidle").catch(() => {});
  const signedIn = await page.getByRole("button", { name: "Sign out" }).first()
    .waitFor({ state: "visible", timeout: 15000 }).then(() => true, () => false);
  return /\/dashboard/.test(page.url()) && signedIn;
};

for (const engine of (process.env.ENGINES ?? "chromium,firefox,webkit").split(",")) {
  const tag = (s) => `${engine}: ${s}`;
  let browser;
  try {
    browser = await pw[engine].launch();
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    await page.goto(`${WEB}/login`);
    await page.waitForLoadState("networkidle"); // typing before hydration would be reset by React
    await page.getByPlaceholder("you@company.com").fill(email);
    if ((await page.getByPlaceholder("you@company.com").inputValue()) !== email) await page.getByPlaceholder("you@company.com").fill(email);
    await page.getByPlaceholder("Enter your password").fill(password);
    await page.getByRole("button", { name: /sign in/i }).click();
    await page.waitForURL(/\/dashboard/, { timeout: 20000 });
    check(tag("login lands on the dashboard"), await onDashboard(page));
    const cookies = await ctx.cookies();
    const rc = cookies.find((c) => c.name === "rs_refresh");
    check(tag("refresh cookie is first-party and httpOnly"), !!rc && rc.httpOnly && new URL(WEB).hostname === rc.domain.replace(/^\./, ""), rc ? rc.domain : "missing");
    check(tag("no token in localStorage"), !(await page.evaluate(() => JSON.stringify(localStorage))).match(/eyJ/));
    await page.reload();
    check(tag("still signed in after reload"), await onDashboard(page));
    await page.goto(`${WEB}/dashboard/people`);
    check(tag("internal navigation keeps the session"), await onDashboard(page));
    const tab2 = await ctx.newPage();
    await Promise.all([tab2.goto(`${WEB}/dashboard`), page.reload()]); // two tabs refresh at the same moment
    check(tag("two tabs at once both stay signed in"), (await onDashboard(tab2)) && (await onDashboard(page)));
    const saved = await ctx.storageState();
    await ctx.close();
    const ctx2 = await browser.newContext({ storageState: saved }); // browser restart with persisted cookies
    const p2 = await ctx2.newPage();
    await p2.goto(`${WEB}/dashboard`);
    check(tag("still signed in after a browser restart"), await onDashboard(p2));
    const beforeLogout = await ctx2.storageState();
    await p2.getByRole("button", { name: "Sign out" }).click();
    await p2.waitForURL(/\/login/, { timeout: 15000 });
    await p2.goto(`${WEB}/dashboard`);
    await p2.waitForURL(/\/login/, { timeout: 15000 }).catch(() => {});
    check(tag("signed out stays signed out"), /\/login/.test(p2.url()));
    await ctx2.close();
    const ctx3 = await browser.newContext({ storageState: beforeLogout }); // cookie copied before sign-out
    const p3 = await ctx3.newPage();
    await p3.goto(`${WEB}/dashboard`);
    await p3.waitForURL(/\/login/, { timeout: 15000 }).catch(() => {});
    check(tag("a cookie copied before sign-out is refused"), /\/login/.test(p3.url()));
    await ctx3.close();
  } catch (e) {
    check(tag(`unexpected error: ${String(e).slice(0, 160)}`), false);
  } finally {
    await browser?.close();
  }
}
const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
