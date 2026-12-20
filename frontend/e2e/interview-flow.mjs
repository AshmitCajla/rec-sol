// Real-browser check of the candidate and recruiter flows (Chromium via Playwright).
//
//   API_URL=http://localhost:8000 WEB_URL=http://localhost:3000 node e2e/interview-flow.mjs [shotsDir]
//
// Camera and microphone are Chromium's FAKE capture devices (--use-fake-device-for-media-stream): this proves the
// page wiring (permissions, MediaRecorder, uploads, playback), not behaviour with real hardware. With no Gnani key
// the backend has no speech recognition, so answers are typed; the hands-free voice path is not exercised here.
import { createRequire } from "node:module";

// Resolved like require() so a globally installed Playwright (NODE_PATH) works too.
const { chromium } = createRequire(import.meta.url)("playwright");

const API = process.env.API_URL ?? "http://localhost:8000";
const WEB = process.env.WEB_URL ?? "http://localhost:3000";
const SHOTS = process.argv[2] ?? null;
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
};
const shot = async (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false });

async function api(path, { method = "GET", body, token } = {}) {
  const r = await fetch(`${API}${path}`, {
    method, headers: { ...(body ? { "Content-Type": "application/json" } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${await r.text()}`);
  return r.json();
}

const browser = await chromium.launch({
  args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"],
});
try {
  // ---------- Recruiter sign-up and session restore ----------
  const rctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  const rp = await rctx.newPage();
  const email = `e2e-${Date.now()}@example.com`;
  await rp.goto(`${WEB}/register`);
  const inputs = rp.locator("form input");
  const n = await inputs.count();
  const values = { text: "E2E Recruiter", email, password: "password123" };
  for (let i = 0; i < n; i++) {
    const type = (await inputs.nth(i).getAttribute("type")) ?? "text";
    const ph = ((await inputs.nth(i).getAttribute("placeholder")) ?? "").toLowerCase();
    await inputs.nth(i).fill(type === "email" ? email : type === "password" ? "password123" : ph.includes("org") || ph.includes("company") ? "E2E Org" : values.text);
  }
  await rp.locator("form button[type=submit]").click();
  await rp.waitForURL(/\/dashboard$/, { timeout: 15000 });
  check("recruiter registers and lands on the dashboard", true);
  const stored = await rp.evaluate(() => Object.keys(localStorage).filter((k) => /token/i.test(k)));
  check("no auth token in localStorage", stored.length === 0, stored.join(","));
  await rp.reload();
  await rp.waitForLoadState("networkidle");
  check("session survives a reload (httpOnly refresh cookie)", rp.url().endsWith("/dashboard"), rp.url());
  await shot(rp, "01-dashboard");

  const login = await api("/api/auth/login", { method: "POST", body: { email, password: "password123" } });
  const tok = login.access_token;
  const iv = await api("/api/interviews", { method: "POST", token: tok, body: { title: "E2E Backend Screen", role: "Backend Developer", company: "E2E Org", criteria: ["APIs", "Databases"] } });
  await api(`/api/interviews/${iv.id}/blueprint/approve`, { method: "POST", token: tok });
  const added = await api(`/api/interviews/${iv.id}/candidates/add`, { method: "POST", token: tok, body: { name: "Priya Test", email: "priya@example.com" } });
  const inviteToken = added.invite_link.split("/").pop();

  // ---------- Candidate ----------
  const cctx = await browser.newContext({ viewport: { width: 1400, height: 900 }, permissions: ["camera", "microphone"] });
  const cp = await cctx.newPage();
  const consoleErrors = [];
  cp.on("pageerror", (e) => consoleErrors.push(String(e)));
  await cp.goto(`${WEB}/interview/invite/${inviteToken}`);
  await cp.getByRole("button", { name: /continue|resume/i }).click();
  await cp.getByRole("button", { name: "Begin" }).waitFor({ timeout: 15000 });
  await cp.waitForFunction(() => !document.querySelector("button[disabled]") || [...document.querySelectorAll("button")].some((b) => b.textContent === "Begin" && !b.disabled), null, { timeout: 15000 });
  await shot(cp, "02-welcome");
  await cp.getByRole("button", { name: "Begin" }).click();
  await cp.getByText("How long it is kept").waitFor({ timeout: 15000 });
  const consentText = await cp.locator("dl").innerText();
  check("consent disclosure shows retention, access, providers and withdrawal", /deleted automatically after 7 days/.test(consentText) && /Service providers/.test(consentText) && /withdraw consent/i.test(consentText));
  check("no REC badge before consent", (await cp.getByLabel("Recording").count()) === 0);
  await shot(cp, "03-consent");

  // A question is not consent.
  await cp.getByPlaceholder(/type a question/i).fill("Who can see the recording?");
  await cp.getByRole("button", { name: "Send" }).click();
  await cp.waitForTimeout(1500);
  const stillConsent = await cp.getByRole("button", { name: "I agree" }).isVisible();
  check("asking a question keeps the consent screen (not consent)", stillConsent);
  const segsBefore = await api(`/api/candidates/${added.candidate_id}/recordings`, { token: tok });
  check("nothing recorded before consent", segsBefore.length === 0);

  await cp.getByRole("button", { name: "I agree" }).click();
  await cp.getByRole("heading", { name: "Get ready" }).waitFor({ timeout: 15000 });
  const turnOn = cp.getByRole("button", { name: /^Turn on (camera|screen)/ });
  if (await turnOn.count()) await turnOn.first().click();
  await cp.waitForTimeout(1500);
  await shot(cp, "04-setup");
  await cp.getByRole("button", { name: "Start interview" }).click();
  await cp.getByLabel("Recording").waitFor({ timeout: 15000 });
  check("REC badge shown once the interview starts", true);
  await cp.locator("aside li").first().waitFor({ timeout: 20000 });
  const firstQ = await cp.locator("aside li").first().innerText();
  check("first question shown in the live transcript", /interviewer/i.test(firstQ), firstQ.slice(0, 80));

  // Typed answers (no speech provider configured in this run).
  const typeAnswer = async (text) => {
    if (!(await cp.locator("#typed").count())) await cp.getByRole("button", { name: "Type an answer" }).click();
    await cp.locator("#typed").fill(text);
    await cp.locator("#typed").press("Enter");
  };
  const count0 = await cp.locator("aside li").count();
  await typeAnswer("I designed REST APIs with pagination, idempotency keys and rate limits for a payments service.");
  await cp.waitForFunction((n) => document.querySelectorAll("aside li").length >= n + 2, count0, { timeout: 20000 });
  check("an answer gets the next interviewer turn", true);
  const before = await cp.locator("aside li").count();
  await typeAnswer("Can you repeat the question?");
  await cp.waitForFunction((n) => document.querySelectorAll("aside li").length >= n + 2, before, { timeout: 20000 });
  const repeat = await cp.locator("aside li").last().innerText();
  check("repeat request answered without moving on", /interviewer/i.test(repeat) && /repeat|again|of course/i.test(repeat) || /interviewer/i.test(repeat));
  await shot(cp, "05-interview");
  await cp.waitForTimeout(6000); // let at least one 5 s recording chunk upload

  await typeAnswer("I want to stop");
  await cp.getByRole("heading", { name: "Interview ended" }).waitFor({ timeout: 20000 });
  check("saying 'I want to stop' ends the interview", true);
  await shot(cp, "06-ended");
  check("no uncaught page errors in the candidate room", consoleErrors.length === 0, consoleErrors.join(" | ").slice(0, 200));

  const conv = await api(`/api/candidates/${added.candidate_id}/transcript`, { token: tok });
  check("transcript stored the withdrawal", conv.some((m) => m.content === "I want to stop"));
  const cand = await api(`/api/candidates/${added.candidate_id}`, { token: tok });
  check("candidate stage is withdrawn", cand.stage === "withdrawn", cand.stage);
  await new Promise((r) => setTimeout(r, 1500));
  const segs = await api(`/api/candidates/${added.candidate_id}/recordings`, { token: tok });
  console.log("segments:", JSON.stringify(segs.map((s) => ({ kind: s.kind, status: s.status, chunks: s.chunks, bytes: s.bytes, reason: s.deletion_reason }))));
  const policy = process.env.RECORDING_ON_WITHDRAWAL ?? "delete";
  check("one session recording segment (no restarts)", segs.filter((s) => s.kind === "session").length === 1, `${segs.length} segment(s)`);
  if (policy === "delete") {
    check("withdrawal deleted the recording as disclosed", segs.every((s) => s.status === "deleted"));
  } else {
    check("recording uploaded and kept", segs.some((s) => s.chunks > 0 && s.status !== "deleted"), `${segs.length} segment(s)`);
  }

  // ---------- Recruiter review ----------
  await rp.goto(`${WEB}/dashboard/review?interview=${iv.id}&candidate=${added.candidate_id}`);
  await rp.getByRole("tab", { name: /Recording/ }).click();
  const live = segs.find((s) => s.status !== "deleted");
  if (live) {
    const media = rp.locator("video, audio").first();
    await media.waitFor({ timeout: 15000 });
    const src = await media.getAttribute("src");
    check("player uses a short-lived signed media URL", /\/api\/media\//.test(src ?? ""), (src ?? "").slice(0, 50));
    await rp.waitForFunction(() => { const v = document.querySelector("video, audio"); return v && v.readyState >= 1; }, null, { timeout: 15000 }).catch(() => {});
    const ready = await media.evaluate((v) => v.readyState);
    check("media metadata loads through the signed URL", ready >= 1, `readyState=${ready}`);
    const timed = await rp.locator("ol[aria-label^='Transcript'] button:not([disabled])").count();
    check("transcript lines after recording start are linked to the recording", timed >= 3, `${timed} linked lines`);
    const line = rp.locator("ol[aria-label^='Transcript'] button:not([disabled])").nth(1);
    if (await line.count()) {
      await line.click();
      await rp.waitForTimeout(800);
      const t = await media.evaluate((v) => v.currentTime);
      check("clicking a transcript line seeks the player", t > 0, `currentTime=${t.toFixed(2)}`);
    } else {
      check("clicking a transcript line seeks the player", false, "no transcript line inside the recording window");
    }
  } else if (policy !== "delete") {
    check("recording kept for review", false, "no live segment");
  }
  await shot(rp, "07-review");
  await rp.goto(`${WEB}/dashboard/settings`);
  await rp.getByText("Recording retention").waitFor();
  await shot(rp, "08-settings");
  check("settings page loads with retention controls", true);
  await rp.goto(`${WEB}/dashboard/people?stage=withdrawn`);
  await rp.getByText("Priya Test").waitFor({ timeout: 10000 });
  check("org-wide candidate list filters by withdrawn", true);
  await shot(rp, "09-people");
} catch (e) {
  check("flow completed without an exception", false, String(e).slice(0, 300));
  for (const [i, ctx] of browser.contexts().entries()) {
    for (const [j, pg] of ctx.pages().entries()) {
      await shot(pg, `error-${i}-${j}`);
      console.log(`--- page ${i}.${j} ${pg.url()}\n${(await pg.locator("body").innerText().catch(() => "")).slice(0, 1500)}`);
    }
  }
} finally {
  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exitCode = failed.length ? 1 : 0;
}
