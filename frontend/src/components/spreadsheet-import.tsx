"use client";

import { useRef, useState } from "react";
import { api, type ImportField, type ImportMapping, type ImportPreview } from "@/lib/api";

const LABELS: Record<ImportField, string> = {
  name: "Full name", first_name: "First name", last_name: "Last name", email: "Email", phone: "Phone",
  experience: "Experience", college: "College / university", resume: "Resume link", location: "Location",
  current_company: "Current company", linkedin: "LinkedIn",
};

const STATUS: Record<string, { label: string; cls: string }> = {
  valid: { label: "Ready", cls: "bg-green-500/15 text-green-500" },
  warning: { label: "Warning", cls: "bg-amber-500/15 text-amber-500" },
  duplicate: { label: "Duplicate", cls: "bg-zinc-500/15 text-zinc-400" },
  invalid: { label: "Invalid", cls: "bg-red-500/15 text-red-400" },
};

type Filter = "all" | "valid" | "warning" | "duplicate" | "invalid";

function errText(e: unknown, fallback: string) {
  return e instanceof Error && e.message ? e.message : fallback;
}

export function SpreadsheetImport({ interviewId, onImported }: { interviewId: string; onImported: (batchId: string, created: number) => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<ImportMapping>({});
  const [includeWarnings, setIncludeWarnings] = useState(true);
  const [filter, setFilter] = useState<Filter>("all");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [skipped, setSkipped] = useState<Array<{ row: number; name: string; status: string; reasons: string[] }>>([]);

  const load = async (f: File, m?: ImportMapping) => {
    setBusy(true);
    setError(null);
    try {
      const p = await api.previewImport(interviewId, f, m);
      setPreview(p);
      setMapping(p.mapping);
    } catch (e) {
      setError(errText(e, "Could not read the file"));
      setPreview(null);
    } finally {
      setBusy(false);
    }
  };

  const choose = (f: File | undefined) => {
    if (!f) return;
    setFile(f);
    setResult(null);
    setSkipped([]);
    setFilter("all");
    void load(f);
  };

  const remap = (field: ImportField, value: string) => {
    const next = { ...mapping, [field]: value === "" ? null : Number(value) };
    setMapping(next);
    if (file) void load(file, next);
  };

  const commit = async () => {
    if (!file || !preview) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.commitImport(interviewId, file, mapping, includeWarnings);
      setResult(`Imported ${r.created} candidate${r.created === 1 ? "" : "s"}.${r.skipped.length ? ` ${r.skipped.length} row${r.skipped.length === 1 ? " was" : "s were"} not imported:` : ""}`);
      setSkipped(r.skipped);
      onImported(r.batch_id, r.created);
      setPreview(null);
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
    } catch (e) {
      setError(errText(e, "Import failed"));
    } finally {
      setBusy(false);
    }
  };

  const rows = preview?.rows.filter((r) => filter === "all" || r.status === filter) ?? [];
  const importing = preview ? preview.counts.valid + (includeWarnings ? preview.counts.warning : 0) : 0;
  const nameMapped = mapping.name != null || mapping.first_name != null;

  return (
    <div className="rounded-lg border bg-card p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="font-semibold">Import from a spreadsheet</h2>
          <p className="text-xs text-muted-foreground mt-0.5">CSV or Excel (.xlsx). Columns are detected automatically; you can change the mapping. Nothing is imported until you confirm.</p>
        </div>
        <button onClick={() => fileRef.current?.click()} disabled={busy} className="h-9 px-4 rounded-md border text-sm hover:bg-muted disabled:opacity-50">
          {file ? "Choose another file" : "Choose file"}
        </button>
        <input ref={fileRef} type="file" accept=".csv,.xlsx,.xlsm,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          className="hidden" onChange={(e) => choose(e.target.files?.[0])} aria-label="Spreadsheet file" />
      </div>

      {busy && <p className="text-sm text-muted-foreground animate-pulse">Reading {file?.name}…</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {result && (
        <div role="status" className="rounded-md bg-green-500/10 px-3 py-2 text-sm space-y-1">
          <p className="text-green-500">{result}</p>
          {skipped.map((s) => (
            <p key={s.row} className="text-xs text-muted-foreground">Row {s.row}{s.name ? ` (${s.name})` : ""}: {s.reasons.join("; ") || s.status}</p>
          ))}
        </div>
      )}

      {preview && !busy && (
        <>
          <div>
            <p className="text-xs font-medium mb-2">Column mapping <span className="text-muted-foreground font-normal">({file?.name}, {preview.counts.total} rows)</span></p>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
              {preview.fields.map((f) => (
                <label key={f} className="text-xs space-y-1">
                  <span className="text-muted-foreground">{LABELS[f]}{f === "name" ? " *" : ""}</span>
                  <select value={mapping[f] ?? ""} onChange={(e) => remap(f, e.target.value)}
                    className="h-8 w-full rounded border bg-background px-2 text-xs">
                    <option value="">Not in file</option>
                    {preview.headers.map((h, i) => <option key={i} value={i}>{h}</option>)}
                  </select>
                </label>
              ))}
            </div>
            {!nameMapped && <p className="text-xs text-destructive mt-2">Map a name column (full name, or first and last name) to import.</p>}
          </div>

          <div className="flex flex-wrap gap-2 text-xs">
            {(["all", "valid", "warning", "duplicate", "invalid"] as Filter[]).map((f) => {
              const n = f === "all" ? preview.counts.total : preview.counts[f];
              return (
                <button key={f} onClick={() => setFilter(f)}
                  className={`px-2.5 py-1 rounded-full border ${filter === f ? "bg-muted text-foreground" : "text-muted-foreground"}`}>
                  {f === "all" ? "All" : STATUS[f].label} · {n}
                </button>
              );
            })}
          </div>

          <div className="max-h-80 overflow-auto rounded border">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-card">
                <tr className="text-left text-muted-foreground border-b">
                  <th className="px-3 py-2 font-medium">Row</th><th className="px-3 py-2 font-medium">Name</th>
                  <th className="px-3 py-2 font-medium">Email</th><th className="px-3 py-2 font-medium">Phone</th>
                  <th className="px-3 py-2 font-medium">Exp.</th><th className="px-3 py-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {rows.map((r) => (
                  <tr key={r.row} className="align-top">
                    <td className="px-3 py-2 text-muted-foreground tabular-nums">{r.row}</td>
                    <td className="px-3 py-2">{r.values.name || <span className="text-muted-foreground">—</span>}</td>
                    <td className="px-3 py-2">{r.values.email || <span className="text-muted-foreground">—</span>}</td>
                    <td className="px-3 py-2">{r.values.phone}</td>
                    <td className="px-3 py-2">{r.values.experience_years != null ? `${r.values.experience_years} y` : r.values.experience}</td>
                    <td className="px-3 py-2">
                      <span className={`inline-flex rounded-full px-2 py-0.5 font-medium ${STATUS[r.status].cls}`}>{STATUS[r.status].label}</span>
                      {r.issues.map((i) => <p key={i} className="text-muted-foreground mt-1">{i}</p>)}
                    </td>
                  </tr>
                ))}
                {rows.length === 0 && <tr><td colSpan={6} className="px-3 py-4 text-center text-muted-foreground">No rows in this view.</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={includeWarnings} onChange={(e) => setIncludeWarnings(e.target.checked)} />
              Include rows with warnings ({preview.counts.warning})
            </label>
            <button onClick={commit} disabled={!nameMapped || importing === 0}
              className="ml-auto h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">
              Import {importing} candidate{importing === 1 ? "" : "s"}
            </button>
          </div>
          <p className="text-[11px] text-muted-foreground">Duplicates and invalid rows are never imported, and existing candidates are never changed. Imported candidates are marked reviewed and can be invited right away.</p>
        </>
      )}
    </div>
  );
}
