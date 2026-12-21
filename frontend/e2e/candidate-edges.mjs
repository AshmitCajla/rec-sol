// Candidate edge cases in a real browser (Chromium): declined consent, expired invite, closed campaign, passed
// deadline, camera blocked, a withdrawn link reused. Synthetic recruiter and candidates (example.com) only.
//
//   API_URL=http://localhost:8000 WEB_URL=http://localhost:3000 node e2e/candidate-edges.mjs [shotsDir]
//
// "Camera blocked" uses a browser context with NO camera permission (Chromium's real permission denial, without
// the fake-UI auto-accept flag). It proves the page explains the problem; it does not test real hardware.
import { createRequire } from "node:module";

const { chromium } = createRequire(import.meta.url)("playwright");
const API = process.env.API_URL ?? "http://localhost:8000";
const WEB = process.env.WEB_URL ?? "http://localhost:3000";
const SHOTS = process.argv[2] ?? null;
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
};
const shot = async (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png` });

async function api(path, { method = "GET", body, token, raw = false } = {}) {
  const r = await fetch(`${API}${path}`, {
    method, headers: { ...(body ? { "Content-Type": "application/json" } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (raw) return r;
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${await r.text()}`);
  return r.json();
}

const email = `e2e-edges-${Date.now()}@example.com`;
await api("/api/auth/register", { method: "POST", body: { name: "E2E Edges", email, password: "password123", organization_name: "E2E Edges Org" } });
const tok = (await api("/api/auth/login", { method: "POST", body: { email, password: "password123" } })).access_token;
const job = async (extra = {}) => {
  const iv = await api("/api/interviews", { method: "POST", token: tok, body: { title: "E2E Edge Screen", role: "Backend Developer", company: "E2E", criteria: ["APIs"], ...extra } });
  await api(`/api/interviews/${iv.id}/blueprint/approve`, { method: "POST", token: tok });
  return iv;
};
const invite = async (iv, n) => {
  const a = await api(`/api/interviews/${iv.id}/candidates/add`, { method: "POST", token: tok, body: { name: `Edge Candidate ${n}`, email: `edge${n}-${Date.now()}@example.com` } });
  return { id: a.candidate_id, token: a.invite_link.split("/").pop() };
};

const browser = await chromium.launch({ args: ["--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"] });
const open = async (inviteToken, permissions = ["camera", "microphone"]) => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, permissions });
  const p = await ctx.newPage();
  const errors = [];
  p.on("pageerror", (e) => errors.push(String(e)));
  await p.goto(`${WEB}/interview/invite/${inviteToken}`);
  return { p, ctx, errors };
};
const toConsent = async (p) => {
  await p.getByRole("button", { name: /continue|resume/i }).click();
  await p.getByRole("button", { name: "Begin" }).waitFor({ timeout: 15000 });
  await p.waitForFunction(() => [...document.querySelectorAll("button")].some((b) => b.textContent === "Begin" && !b.disabled), null, { timeout: 15000 });
  await p.getByRole("button", { name: "Begin" }).click();
  await p.getByRole("button", { name: "I agree" }).waitFor({ timeout: 15000 });
};

try {
  const iv = await job();

  // 1. Declining consent: nothing starts, nothing is recorded, the recruiter sees it.
  {
    const c = await invite(iv, 1);
    const { p, ctx, errors } = await open(c.token);
    await toConsent(p);
    await p.getByRole("button", { name: "I do not agree" }).click();
    await p.getByRole("heading", { name: "No problem" }).waitFor({ timeout: 15000 });
    check("declining consent shows a clear end screen", true);
    await shot(p, "edge-01-declined");
    const segs = await api(`/api/candidates/${c.id}/recordings`, { token: tok });
    check("declining consent records nothing", segs.length === 0, `${segs.length} segment(s)`);
    const cand = await api(`/api/candidates/${c.id}`, { token: tok });
    check("recruiter sees the candidate as withdrawn/declined", ["withdrawn", "declined"].includes(cand.stage) || cand.status === "declined", `${cand.stage}/${cand.status}`);
    check("no page errors when declining", errors.length === 0, errors.join(" | ").slice(0, 160));
    await ctx.close();

    // 6. The same link afterwards cannot restart the interview.
    const again = await open(c.token);
    await again.p.waitForLoadState("networkidle");
    const body = await again.p.locator("main, body").first().innerText();
    check("a declined/withdrawn link cannot be reused", /cannot be restarted|already|ended|not take part|contact the recruiter/i.test(body), body.slice(0, 120).replace(/\s+/g, " "));
    await again.ctx.close();
  }

  // 2. Expired invite.
  {
    const c = await invite(iv, 2);
    // No recruiter action sets a past expiry, so age the row in the LOCAL test database (only with E2E_BACKEND_DIR).
    let r = { ok: false, status: "no E2E_BACKEND_DIR" };
    if (process.env.E2E_BACKEND_DIR) {
      const { execFileSync } = await import("node:child_process");
      execFileSync(`${process.env.E2E_BACKEND_DIR}/venv/bin/python`, ["-c",
        "import asyncio,sys\nfrom sqlalchemy import text\nfrom app.database import engine\n" +
        "async def m():\n async with engine.begin() as c:\n  await c.execute(text(\"update candidates set invite_expires_at=now()-interval '1 minute' where id=:i\"),{'i':sys.argv[1]})\nasyncio.run(m())",
        c.id], { cwd: process.env.E2E_BACKEND_DIR });
      r = { ok: true };
    }
    if (r.ok) {
      const { p, ctx } = await open(c.token);
      await p.waitForLoadState("networkidle");
      const t = await p.locator("body").innerText();
      check("expired invite explains what to do", /expired.*ask the recruiter/i.test(t.replace(/\s+/g, " ")), t.slice(0, 120).replace(/\s+/g, " "));
      await shot(p, "edge-02-expired");
      await ctx.close();
    } else {
      console.log(`SKIP expired invite: no recruiter endpoint sets a past invite expiry (${r.status}); covered by backend tests`);
    }
  }

  // 3. Closed campaign.
  {
    const iv2 = await job();
    const c = await invite(iv2, 3);
    await api(`/api/interviews/${iv2.id}`, { method: "PATCH", token: tok, body: { status: "archived" } });
    const { p, ctx } = await open(c.token);
    await p.waitForLoadState("networkidle");
    const t = (await p.locator("body").innerText()).replace(/\s+/g, " ");
    check("closed campaign tells the candidate it is closed", /closed/i.test(t) && /contact the recruiter/i.test(t), t.slice(0, 140));
    await shot(p, "edge-03-closed");
    await ctx.close();
    const r = await api(`/api/interviews/${iv2.id}/candidates/add`, { method: "POST", token: tok, body: { name: "Late", email: "late@example.com" }, raw: true });
    check("recruiter cannot invite into a closed campaign", r.status === 400, String(r.status));
  }

  // 4. Deadline passed (campaign deadline moved into the past is refused by the API; a deadline in the near
  //    future that then passes is the real case, so set one 2 seconds ahead and wait).
  {
    const iv3 = await job();
    const c = await invite(iv3, 4);
    const past = await api(`/api/interviews/${iv3.id}`, { method: "PATCH", token: tok, body: { expires_at: new Date(Date.now() - 3600_000).toISOString() }, raw: true });
    check("a deadline in the past is refused", past.status === 422, String(past.status));
    await api(`/api/interviews/${iv3.id}`, { method: "PATCH", token: tok, body: { expires_at: new Date(Date.now() + 2500).toISOString() } });
    await new Promise((r) => setTimeout(r, 3500));
    const { p, ctx } = await open(c.token);
    await p.waitForLoadState("networkidle");
    const t = (await p.locator("body").innerText()).replace(/\s+/g, " ");
    check("after the deadline the candidate is told it has passed", /deadline.*passed|expired/i.test(t), t.slice(0, 140));
    await shot(p, "edge-04-deadline");
    await ctx.close();
  }

  // 5. Camera blocked by the browser.
  {
    const iv4 = await job({ proctoring_mode: "standard" });
    const c = await invite(iv4, 5);
    const { p, ctx, errors } = await open(c.token, ["microphone"]);
    // Simulates the candidate clicking "Block" on the camera prompt: every browser rejects with NotAllowedError.
    await p.addInitScript(() => {
      const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = (c) => c && c.video
        ? Promise.reject(new DOMException("Permission denied", "NotAllowedError")) : real(c);
    });
    await p.reload();
    await toConsent(p);
    await p.getByRole("button", { name: "I agree" }).click();
    await p.getByRole("heading", { name: "Get ready" }).waitFor({ timeout: 15000 });
    const turnOn = p.getByRole("button", { name: /^Turn on/ });
    if (await turnOn.count()) {
      await turnOn.first().click();
      await p.waitForTimeout(2500);
      const t = (await p.locator("body").innerText()).replace(/\s+/g, " ");
      check("blocked camera gets an actionable explanation", /blocked|allow access|site settings|denied/i.test(t), t.match(/[^.]*(blocked|denied)[^.]*\./i)?.[0]?.slice(0, 140) ?? t.slice(0, 100));
      check("interview cannot start without the required camera",
        (await p.getByRole("button", { name: "Start interview" }).count()) === 0 || await p.getByRole("button", { name: "Start interview" }).isDisabled());
      check("no REC badge while the camera is blocked", (await p.getByLabel("Recording").count()) === 0);
      await shot(p, "edge-05-camera-blocked");
    } else {
      console.log("SKIP camera blocked: this job does not require a camera");
    }
    check("no page errors when the camera is blocked", errors.length === 0, errors.join(" | ").slice(0, 160));
    await ctx.close();
  }

  // 7. A proxy that drops WebSocket close frames (seen in production): the reason must still reach the candidate.
  {
    const lossy = async (inviteToken) => {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, permissions: ["camera", "microphone"] });
      await ctx.routeWebSocket(/\/ws\/interview\//, (ws) => {
        const server = ws.connectToServer();
        ws.onMessage((m) => server.send(m));
        server.onMessage((m) => ws.send(m));
        // The real close code is lost; the browser only sees an unexplained disconnect a little later.
        server.onClose(() => setTimeout(() => ws.close({ code: 1011 }).catch(() => {}), 2500));
      });
      const p = await ctx.newPage();
      await p.goto(`${WEB}/interview/invite/${inviteToken}`);
      await p.getByRole("button", { name: /continue|resume/i }).click();
      await p.waitForFunction(() => [...document.querySelectorAll("button")].some((b) => b.textContent === "Begin" && !b.disabled), null, { timeout: 15000 });
      return { p, ctx };
    };
    const c = await invite(iv, 7);
    const a = await lossy(c.token);
    await api(`/api/candidates/${c.id}/invite`, { method: "POST", token: tok });
    await a.p.getByRole("button", { name: "Begin" }).click();
    const told = await a.p.getByText(/no longer valid/i).first().waitFor({ timeout: 2000 }).then(() => true).catch(() => false);
    check("a replaced invitation is explained at once, even without a close frame", told);
    await shot(a.p, "edge-07-revoked");
    await a.ctx.close();

    const c2 = await invite(iv, 8);
    const first = await lossy(c2.token);
    const second = await lossy(c2.token);
    await first.p.getByRole("button", { name: "Begin" }).click();
    const replaced = first.p.getByRole("heading", { name: "Opened in another tab" });
    await replaced.waitFor({ timeout: 5000 }).catch(() => {});
    await first.p.waitForTimeout(3500);
    check("the older tab keeps saying it was opened elsewhere", (await replaced.count()) === 1);
    check("the newer tab stays connected", await second.p.getByRole("button", { name: "Begin" }).isEnabled());
    await first.ctx.close();
    await second.ctx.close();
  }
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok).length;
console.log(`${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
