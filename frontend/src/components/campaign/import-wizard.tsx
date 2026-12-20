"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, FileSpreadsheet, Loader2, Upload, XCircle, Download, Paperclip } from "lucide-react";
import { campaignApi, downloadFile, templateUrl, type ImportRow, type ImportState } from "@/lib/campaign-api";

const FIELD_LABEL: Record<string, string> = {
  name: "Full name", first_name: "First name", last_name: "Last name", email: "Email", phone: "Phone",
  resume: "Resume / CV file name", experience: "Experience", college: "College / university", location: "Location",
  current_company: "Current company", notes: "Notes",
};
const REQUIRED = new Set(["email", "name"]);
const BUSY = new Set(["uploaded", "parsing", "validating", "importing"]);
const STATUS_TABS: Array<[string, string]> = [["", "All rows"], ["valid,warning", "Will import"], ["warning", "With warnings"],
  ["invalid", "Invalid"], ["duplicate", "Duplicates"]];

function Pill({ tone, children }: { tone: "ok" | "warn" | "bad" | "muted"; children: React.ReactNode }) {
  const c = { ok: "bg-emerald-500/10 text-emerald-400", warn: "bg-amber-500/10 text-amber-400", bad: "bg-red-500/10 text-red-400", muted: "bg-muted text-muted-foreground" }[tone];
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${c}`}>{children}</span>;
}

const ROW_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = { valid: "ok", warning: "warn", invalid: "bad", duplicate: "muted", imported: "ok" };

/** Upload -> column mapping -> validation preview -> confirm -> summary. Works for one campaign. */
export function ImportWizard({ campaignId, onImported, resumeImportId }: { campaignId: string; onImported?: () => void; resumeImportId?: string }) {
  const [imp, setImp] = useState<ImportState | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [resumes, setResumes] = useState<File[]>([]);
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<{ total: number; items: ImportRow[] } | null>(null);
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
  const notified = useRef(false);

  const refresh = useCallback(async (id: string) => {
    const s = await campaignApi.getImport(id);
    setImp(s);
    if (s.status === "mapping" || s.status === "ready") setMapping((m) => (Object.keys(m).length ? m : s.mapping));
    return s;
  }, []);

  useEffect(() => {
    if (!resumeImportId) return;
    campaignApi.getImport(resumeImportId).then((s) => {
      setImp(s);
      setMapping((m) => (Object.keys(m).length ? m : s.mapping));
    }).catch((e) => setError(e.message));
  }, [resumeImportId]);

  // Poll while the worker is busy.
  useEffect(() => {
    if (!imp || !BUSY.has(imp.status)) return;
    const t = setInterval(() => refresh(imp.id).catch(() => {}), 1200);
    return () => clearInterval(t);
  }, [imp, refresh]);

  useEffect(() => {
    if (!imp || !["ready", "imported"].includes(imp.status)) return;
    campaignApi.importRows(imp.id, filter || undefined, page * 50, 50).then(setRows).catch(() => setRows(null));
  }, [imp, filter, page]);

  useEffect(() => {
    if (imp?.status === "imported" && !notified.current) {
      notified.current = true;
      onImported?.();
    }
  }, [imp, onImported]);

  const run = async (fn: () => Promise<ImportState>) => {
    setBusy(true);
    setError(null);
    try {
      setImp(await fn());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  // ---------- step 1: upload ----------
  if (!imp) {
    return (
      <div className="space-y-5">
        <div className="grid gap-4 md:grid-cols-2">
          <label className="flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed p-6 text-center cursor-pointer hover:bg-muted/30 focus-within:ring-2 focus-within:ring-ring">
            <FileSpreadsheet className="h-8 w-8 text-muted-foreground" aria-hidden />
            <span className="font-medium text-sm">{file ? file.name : "Candidate list"}</span>
            <span className="text-xs text-muted-foreground">Excel (.xlsx, .xls) or CSV, up to 10 MB and 20,000 rows. Any column names and order.</span>
            <input type="file" className="sr-only" accept=".xlsx,.xls,.csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          <label className="flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed p-6 text-center cursor-pointer hover:bg-muted/30 focus-within:ring-2 focus-within:ring-ring">
            <Paperclip className="h-8 w-8 text-muted-foreground" aria-hidden />
            <span className="font-medium text-sm">{resumes.length ? `${resumes.length} file${resumes.length > 1 ? "s" : ""} selected` : "Resumes (optional)"}</span>
            <span className="text-xs text-muted-foreground">PDF or Word files, or one ZIP of them. Matched to rows by the file name in the resume column.</span>
            <input type="file" multiple className="sr-only" accept=".pdf,.docx,.zip" onChange={(e) => setResumes(Array.from(e.target.files ?? []))} />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <button disabled={!file || busy} onClick={() => file && run(() => campaignApi.createImport(campaignId, file, resumes))}
            className="h-10 px-5 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50 inline-flex items-center gap-2">
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}Upload and read columns
          </button>
          <a href={templateUrl} className="text-sm text-muted-foreground hover:text-foreground inline-flex items-center gap-1"><Download className="h-3.5 w-3.5" />Example template</a>
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        <p className="text-xs text-muted-foreground">Nothing is imported until you check the preview and confirm. The uploaded file is deleted when the import finishes (or after 48 hours if it is never confirmed).</p>
      </div>
    );
  }

  const counts = imp.counts || {};
  const Header = (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <FileSpreadsheet className="h-4 w-4 text-muted-foreground" aria-hidden />
      <span className="font-medium">{imp.filename}</span>
      {imp.sheet_name && <span className="text-muted-foreground">sheet “{imp.sheet_name}”</span>}
      {imp.headers.length > 0 && <span className="text-muted-foreground">header on row {imp.header_row} · {imp.total_rows} data rows</span>}
    </div>
  );
  const warnings = imp.warnings.length > 0 && (
    <ul className="text-xs text-amber-400 space-y-0.5">{imp.warnings.map((w) => <li key={w} className="flex gap-1.5"><AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />{w}</li>)}</ul>
  );

  if (BUSY.has(imp.status)) {
    const label = { uploaded: "Reading the file…", parsing: "Reading the file…", validating: "Checking every row…", importing: "Creating candidates and attaching resumes…" }[imp.status as string];
    return (
      <div className="space-y-3">{Header}
        <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" />{label}</p>
        <p className="text-xs text-muted-foreground">Large lists are processed in the background. You can leave this page; progress is kept.</p>
      </div>
    );
  }

  if (imp.status === "failed" || imp.status === "cancelled" || imp.status === "expired") {
    return (
      <div className="space-y-3">{Header}
        <p role="alert" className="flex items-start gap-2 text-sm text-red-400"><XCircle className="h-4 w-4 mt-0.5" />
          {imp.status === "failed" ? imp.error || "The file could not be read." : imp.status === "expired" ? "This import was not confirmed in time and its file was deleted." : "Import cancelled. Nothing was imported."}</p>
        <button onClick={() => { setImp(null); setFile(null); setResumes([]); setMapping({}); }} className="h-9 px-4 rounded-lg border text-sm">Upload another file</button>
      </div>
    );
  }

  // ---------- step 2: mapping ----------
  if (imp.status === "mapping") {
    const used = new Map(Object.entries(mapping).map(([f, c]) => [c, f]));
    const sample = (counts.sample as unknown as string[][]) || [];
    const setField = (field: string, col: number | null) => {
      setMapping((m) => {
        const next = { ...m };
        for (const [f, c] of Object.entries(next)) if (c === col) delete next[f];
        if (col === null) delete next[field]; else next[field] = col;
        return next;
      });
    };
    const missing = ["email"].filter((f) => mapping[f] === undefined).concat(mapping.name === undefined && mapping.first_name === undefined ? ["name"] : []);
    return (
      <div className="space-y-5">
        {Header}{warnings}
        <div>
          <h4 className="font-medium text-sm">Match your columns</h4>
          <p className="text-xs text-muted-foreground mt-0.5">We detected these from the column names and the values. Check each one; unmatched columns are ignored.</p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {imp.fields.map((f) => (
            <label key={f} className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2 text-sm">
              <span>{FIELD_LABEL[f] ?? f}{REQUIRED.has(f) && <span className="text-red-400"> *</span>}
                {imp.detected_mapping[f] !== undefined && mapping[f] === imp.detected_mapping[f] && <span className="ml-2 text-[11px] text-emerald-400">detected</span>}</span>
              <select value={mapping[f] ?? ""} onChange={(e) => setField(f, e.target.value === "" ? null : Number(e.target.value))}
                className="h-8 max-w-[55%] rounded-md border bg-background px-2 text-sm" aria-label={`Column for ${FIELD_LABEL[f] ?? f}`}>
                <option value="">Not in my file</option>
                {imp.headers.map((h, i) => <option key={i} value={i}>{h}{used.get(i) && used.get(i) !== f ? ` (used for ${FIELD_LABEL[used.get(i)!] ?? used.get(i)})` : ""}</option>)}
              </select>
            </label>
          ))}
        </div>
        {sample.length > 0 && (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-xs">
              <thead className="bg-muted/40"><tr>{imp.headers.map((h, i) => (
                <th key={i} className="text-left px-2 py-1.5 font-medium whitespace-nowrap">{h}{used.get(i) && <span className="block text-[10px] font-normal text-primary">→ {FIELD_LABEL[used.get(i)!]}</span>}</th>))}</tr></thead>
              <tbody>{sample.slice(0, 5).map((r, i) => <tr key={i} className="border-t">{imp.headers.map((_, j) => <td key={j} className="px-2 py-1.5 whitespace-nowrap max-w-48 truncate">{r[j]}</td>)}</tr>)}</tbody>
            </table>
          </div>
        )}
        {missing.length > 0 && <p className="text-xs text-amber-400">Still needed: {missing.map((m) => FIELD_LABEL[m]).join(", ")}.</p>}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        <div className="flex gap-3">
          <button disabled={busy || missing.length > 0} onClick={() => run(() => campaignApi.setMapping(imp.id, mapping))}
            className="h-10 px-5 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50">Check all rows</button>
          <button onClick={() => run(() => campaignApi.cancelImport(imp.id))} className="h-10 px-4 rounded-lg border text-sm">Cancel</button>
        </div>
      </div>
    );
  }

  // ---------- step 3 / 4: preview and result ----------
  const done = imp.status === "imported";
  const pages = rows ? Math.ceil(rows.total / 50) : 0;
  return (
    <div className="space-y-5">
      {Header}{warnings}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
        {(done
          ? [["Imported", counts.imported, "ok"], ["Duplicates skipped", counts.duplicate, "muted"], ["Invalid skipped", counts.invalid, "bad"], ["Resumes matched", counts.resumes_matched, "ok"], ["Without resume", counts.missing_resume, "warn"]]
          : [["Ready to import", counts.valid, "ok"], ["With warnings", counts.warning, "warn"], ["Invalid", counts.invalid, "bad"], ["Duplicates", counts.duplicate, "muted"], ["Resumes matched", `${counts.resumes_matched ?? 0} / ${counts.attachments ?? 0}`, "ok"]]
        ).map(([label, value, tone]) => (
          <div key={label as string} className="rounded-lg border px-3 py-2">
            <p className="text-[11px] text-muted-foreground">{label}</p>
            <p className={`text-xl font-semibold tabular-nums ${tone === "bad" && Number(value) ? "text-red-400" : tone === "warn" && Number(value) ? "text-amber-400" : ""}`}>{value ?? 0}</p>
          </div>
        ))}
      </div>
      {done ? (
        <p className="flex items-center gap-2 text-sm text-emerald-400"><CheckCircle2 className="h-4 w-4" />Import finished. Resumes are being read in the background; invalid and duplicate rows were skipped and listed below. Existing candidates were not changed.</p>
      ) : (
        <p className="text-xs text-muted-foreground">Rows with warnings are imported (for example without a resume). Invalid rows and duplicates are skipped, never merged into existing candidates.</p>
      )}
      <div className="flex flex-wrap gap-1 border-b">
        {STATUS_TABS.map(([v, label]) => (
          <button key={label} onClick={() => { setFilter(v); setPage(0); }} aria-pressed={filter === v}
            className={`px-3 py-1.5 text-xs -mb-px border-b-2 ${filter === v ? "border-primary font-medium" : "border-transparent text-muted-foreground"}`}>{label}</button>
        ))}
      </div>
      {rows && (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-xs">
            <thead className="bg-muted/40"><tr>{["Row", "Status", "Name", "Email", "Phone", "Experience", "Resume", "Details"].map((h) => <th key={h} className="text-left px-2 py-1.5 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {rows.items.length === 0 && <tr><td colSpan={8} className="px-2 py-6 text-center text-muted-foreground">No rows in this view.</td></tr>}
              {rows.items.map((r) => (
                <tr key={r.row} className="border-t align-top">
                  <td className="px-2 py-1.5 tabular-nums text-muted-foreground">{r.row}</td>
                  <td className="px-2 py-1.5"><Pill tone={ROW_TONE[r.status] ?? "muted"}>{r.status}</Pill></td>
                  <td className="px-2 py-1.5">{String(r.values.name ?? "")}</td>
                  <td className="px-2 py-1.5">{String(r.values.email ?? "")}</td>
                  <td className="px-2 py-1.5 whitespace-nowrap">{String(r.values.phone ?? "")}</td>
                  <td className="px-2 py-1.5">{String(r.values.experience ?? "")}</td>
                  <td className="px-2 py-1.5 max-w-32 truncate" title={r.resume_ref ?? ""}>{r.resume_ref}</td>
                  <td className="px-2 py-1.5 space-y-0.5">
                    {r.errors.map((e) => <p key={e} className="text-red-400">{e}</p>)}
                    {r.duplicate_of && <p className="text-muted-foreground">Duplicate of {r.duplicate_of}</p>}
                    {r.warnings.map((w) => <p key={w} className="text-amber-400">{w}</p>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {pages > 1 && (
        <div className="flex items-center gap-2 text-xs">
          <button disabled={page === 0} onClick={() => setPage(page - 1)} className="px-2 py-1 rounded border disabled:opacity-40">Previous</button>
          <span className="text-muted-foreground">Page {page + 1} of {pages}</span>
          <button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)} className="px-2 py-1 rounded border disabled:opacity-40">Next</button>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex flex-wrap gap-3">
        {!done && <>
          <button disabled={busy || !counts.importable} onClick={() => run(() => campaignApi.confirmImport(imp.id))}
            className="h-10 px-5 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50">
            Import {counts.importable ?? 0} candidate{counts.importable === 1 ? "" : "s"}</button>
          <button onClick={() => setImp({ ...imp, status: "mapping" })} className="h-10 px-4 rounded-lg border text-sm">Change mapping</button>
          <label className="h-10 px-4 rounded-lg border text-sm inline-flex items-center gap-2 cursor-pointer">
            <Paperclip className="h-4 w-4" />Add resumes
            <input type="file" multiple className="sr-only" accept=".pdf,.docx,.zip" onChange={(e) => { const f = Array.from(e.target.files ?? []); if (f.length) run(() => campaignApi.addResumes(imp.id, f)); }} />
          </label>
          <button onClick={() => run(() => campaignApi.cancelImport(imp.id))} className="h-10 px-4 rounded-lg text-sm text-muted-foreground hover:text-foreground">Cancel import</button>
        </>}
        <button onClick={() => downloadFile(`/api/imports/${imp.id}/report.csv`, "import-report.csv").catch((e) => setError(e.message))}
          className="h-10 px-4 rounded-lg border text-sm inline-flex items-center gap-2"><Download className="h-4 w-4" />Row report (CSV)</button>
        {done && <button onClick={() => { setImp(null); setFile(null); setResumes([]); setMapping({}); notified.current = false; }} className="h-10 px-4 rounded-lg border text-sm">Import another file</button>}
      </div>
    </div>
  );
}
