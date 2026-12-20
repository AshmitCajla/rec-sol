// Real-browser check of the campaign workflow (Chromium via Playwright):
// create campaign -> assessment plan -> questions -> spreadsheet import with messy headers -> launch ->
// invitation email (file backend) -> candidate opens link -> recruiter dashboard, table, export, report tab.
//
//   API_URL=http://localhost:8000 WEB_URL=http://localhost:3000 OUTBOX=../backend/var/outbox \
//     node e2e/campaign-flow.mjs [shotsDir]
//
// Needs the API and the jobs worker running (REDIS_URL set) with EMAIL_BACKEND=file. Without an LLM key the
// assessment plan comes from the job fields and the question drafts from the mock provider; this checks the
// wiring, not model quality. No email leaves the machine: "sent" here means the .eml file was written.
import { createRequire } from "node:module";
import { mkdtempSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const { chromium } = createRequire(import.meta.url)("playwright");
const API = process.env.API_URL ?? "http://localhost:8000";
const WEB = process.env.WEB_URL ?? "http://localhost:3000";
const OUTBOX = process.env.OUTBOX ?? "../backend/var/outbox";
const SHOTS = process.argv[2] ?? null;
const results = [];
const step = (s) => console.log(`.. ${s}`);
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
};
const shot = async (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
const btn = (page, name) => page.getByRole("button", { name });

const stamp = Date.now();
const dir = mkdtempSync(join(tmpdir(), "campaign-e2e-"));
const sheet = join(dir, "applicants.csv");
// Headers deliberately not in any fixed format; one bad email, one duplicate, one formula-looking name.
writeFileSync(sheet, [
  "Sr No,Applicant Name,E-mail ID,Mobile No.,College / University,Total Exp",
  `1,Asha Rao,asha.${stamp}@example.com,+91 98450 12345,IIT Delhi,3-5 years`,
  `2,Ravi Kumar,ravi.${stamp}@example.com,9845012346,NIT Trichy,2 yrs`,
  `3,Broken Email,not-an-email,9845012347,BITS,1`,
  `4,Asha Again,ASHA.${stamp}@EXAMPLE.COM,9845012348,IIT Delhi,4`,
  `5,=cmd|' /C calc'!A0,mallory.${stamp}@example.com,9845012349,X,2`,
].join("\n"));

const browser = await chromium.launch({ args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] });
try {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 }, acceptDownloads: true });
  const p = await ctx.newPage();
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));

  // Register a recruiter through the UI.
  const email = `campaign-${stamp}@example.com`;
  await p.goto(`${WEB}/register`);
  const inputs = p.locator("form input");
  for (let i = 0; i < await inputs.count(); i++) {
    const type = (await inputs.nth(i).getAttribute("type")) ?? "text";
    const ph = ((await inputs.nth(i).getAttribute("placeholder")) ?? "").toLowerCase();
    await inputs.nth(i).fill(type === "email" ? email : type === "password" ? "password123" : ph.includes("org") || ph.includes("company") ? "E2E Org" : "E2E Recruiter");
  }
  await p.locator("form button[type=submit]").click();
  await p.waitForURL(/\/dashboard$/, { timeout: 15000 });

  // Campaigns link in the nav.
  await p.getByRole("link", { name: "Campaigns" }).first().click();
  await p.waitForURL(/\/dashboard\/campaigns$/);
  check("campaigns list reachable from the nav", true);
  await p.goto(`${WEB}/dashboard/campaigns/new`);

  // Step 1: job details.
  await p.getByPlaceholder("Backend Engineer").fill("Backend Engineer");
  await p.getByPlaceholder("Engineering").fill("Platform");
  await p.getByPlaceholder("Bengaluru / Remote").fill("Remote");
  await p.locator("textarea#jd").fill("We build payment APIs in Python with PostgreSQL. You will design REST services, write tests and debug production incidents.");
  await p.getByPlaceholder("Python, PostgreSQL, REST APIs").fill("Python, PostgreSQL, REST APIs");
  const deadline = new Date(Date.now() + 5 * 86400e3);
  const local = new Date(deadline.getTime() - deadline.getTimezoneOffset() * 60e3).toISOString().slice(0, 16);
  await p.locator('input[type="datetime-local"]').fill(local);
  await p.getByPlaceholder("talent@company.com").fill("talent@example.com");
  await shot(p, "c01-job");
  await btn(p, "Save and continue").click();

  // Step 2: plan, questions, approval.
  await btn(p, /Generate from job description/).click();
  await btn(p, "Regenerate").waitFor({ timeout: 30000 });
  check("assessment plan generated and shown for editing", true);
  await btn(p, /Draft questions from the plan/).click();
  await btn(p, "Approve rubric").waitFor({ timeout: 60000 });
  await p.waitForFunction(() => [...document.querySelectorAll("button")].some((b) => b.textContent === "Approve rubric" && !b.disabled), null, { timeout: 60000 });
  await shot(p, "c02-plan");
  await btn(p, "Approve rubric").click();
  await p.getByText(/Approved: version/).waitFor({ timeout: 20000 });
  check("questions drafted and rubric approved", true);
  await btn(p, "Continue").click();

  // Step 3: import.
  await p.locator('input[type="file"][accept*=".csv"]').setInputFiles(sheet);
  await btn(p, /Upload and read columns/).click();
  await btn(p, "Check all rows").waitFor({ timeout: 30000 });
  const mappingText = await p.locator("body").innerText();
  check("columns detected from unfamiliar headers", /Applicant Name/.test(mappingText) && /E-mail ID/.test(mappingText));
  await shot(p, "c03-mapping");
  await btn(p, "Check all rows").click();
  const importBtn = btn(p, /^Import \d+ candidates?$/);
  await importBtn.waitFor({ timeout: 30000 });
  const label = await importBtn.innerText();
  const previewText = await p.locator("body").innerText();
  check("preview counts: 3 importable, invalid email and duplicate reported", label.includes("3"), label);
  check("invalid and duplicate rows listed with reasons", /invalid/i.test(previewText) && /duplicate/i.test(previewText));
  await shot(p, "c04-preview");
  await importBtn.click();
  await btn(p, "Continue to launch").waitFor({ timeout: 30000 });
  check("import committed", true);
  await btn(p, "Continue to launch").click();

  // Step 4: launch.
  const launch = btn(p, /Launch and invite 3 candidates/);
  await launch.waitFor({ timeout: 15000 });
  await shot(p, "c05-launch");
  const before = Date.now();
  await launch.click();
  await p.waitForURL(/\/dashboard\/campaigns\/[0-9a-f-]+$/, { timeout: 20000 });
  const campaignId = p.url().split("/").pop();
  check("campaign launched and dashboard opened", true);

  // Invitations written by the file email backend.
  let emls = [];
  for (let i = 0; i < 40 && emls.length < 3; i++) {
    await new Promise((r) => setTimeout(r, 500));
    emls = readdirSync(OUTBOX).filter((f) => f.endsWith(".eml")).map((f) => join(OUTBOX, f))
      .filter((f) => statSync(f).mtimeMs >= before - 1000)
      .map((f) => readFileSync(f, "utf8")).filter((t) => t.includes(String(stamp)));
  }
  check("3 invitation emails written (file backend, not a real delivery)", emls.length === 3, `${emls.length}`);
  const asha = emls.find((t) => t.includes(`asha.${stamp}`)) ?? "";
  check("invitation is multipart with an HTML part", /text\/html/i.test(asha));
  const link = (asha.replace(/=\r?\n/g, "").match(/https?:\/\/[^\s"<>]+\/interview\/invite\/[A-Za-z0-9_\-=.]+/) ?? [])[0]?.replace(/=3D/g, "=");
  check("invitation carries a personal link", !!link, link ? "found" : "missing");

  // Dashboard.
  await p.getByText(/Invited|Invitations/).first().waitFor({ timeout: 15000 });
  await p.reload();
  await p.waitForLoadState("networkidle");
  await shot(p, "c06-dashboard");
  await p.getByRole("tab", { name: /Candidates/ }).click();
  await p.getByText("Asha Rao").first().waitFor({ timeout: 15000 });
  const tableText = await p.locator("body").innerText();
  check("candidate table lists imported candidates", tableText.includes("Asha Rao") && tableText.includes("Ravi Kumar"));
  await shot(p, "c07-candidates");
  const dl = p.waitForEvent("download", { timeout: 15000 });
  await btn(p, /CSV/).first().click();
  const file = await (await dl).path();
  const csv = readFileSync(file, "utf8");
  check("CSV export downloads and neutralises formula cells", csv.includes("Asha Rao") && !/\n=cmd/.test(csv) && csv.includes("'=cmd"));

  // Candidate opens the invitation.
  if (link) {
    const cctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    const cp = await cctx.newPage();
    await cp.goto(link.replace(/^https?:\/\/[^/]+/, WEB));
    await cp.waitForLoadState("networkidle");
    await cp.waitForTimeout(1500);
    const ct = await cp.locator("body").innerText();
    check("candidate invitation page loads for the campaign", /Backend Engineer/.test(ct), ct.slice(0, 80).replace(/\n/g, " "));
    await shot(cp, "c08-candidate-invite");
    await cctx.close();
    const login = await (await fetch(`${API}/api/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password: "password123" }) })).json();
    const rows = await (await fetch(`${API}/api/campaigns/${campaignId}/candidates?q=asha`, { headers: { Authorization: `Bearer ${login.access_token}` } })).json();
    check("opening the link is tracked", rows.items?.some((r) => r.link_opened_at), JSON.stringify(rows).slice(0, 120));
  }

  // Reports tab preview renders.
  await p.getByRole("tab", { name: /Summary reports/ }).click();
  await p.getByText(/Send report now|Preview|No reports/i).first().waitFor({ timeout: 15000 });
  check("summary report tab renders", true);
  await shot(p, "c09-reports");
  check("no uncaught page errors", errors.length === 0, errors.slice(0, 2).join(" | "));
} catch (e) {
  for (const c of browser.contexts()) for (const pg of c.pages()) await shot(pg, `fail-${c.pages().indexOf(pg)}`).catch(() => {});
  console.log(e.stack.split("\n").slice(0, 4).join("\n"));
  check("flow completed without exceptions", false, e.message.split("\n")[0]);
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
