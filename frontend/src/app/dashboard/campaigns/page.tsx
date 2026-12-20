"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Plus } from "lucide-react";
import { RecruiterNav } from "@/components/recruiter-nav";
import { campaignApi, type CampaignSummary } from "@/lib/campaign-api";

const STATUS: Record<string, string> = { draft: "Draft", launched: "Running", closed: "Closed" };
const TONE: Record<string, string> = { draft: "bg-muted text-muted-foreground", launched: "bg-emerald-500/10 text-emerald-400", closed: "bg-slate-500/10 text-slate-400" };

export default function CampaignsPage() {
  const [items, setItems] = useState<CampaignSummary[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { campaignApi.list().then(setItems).catch((e) => setError(e.message)); }, []);
  return (
    <div className="min-h-screen bg-background">
      <RecruiterNav />
      <main className="max-w-7xl mx-auto px-6 py-8 space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold">Interview campaigns</h1>
            <p className="text-sm text-muted-foreground">One campaign per job opening: candidates, invitations, AI first-round interviews and results.</p>
          </div>
          <Link href="/dashboard/campaigns/new" className="h-10 px-4 rounded-lg bg-primary text-primary-foreground text-sm font-medium inline-flex items-center gap-2"><Plus className="h-4 w-4" />Create interview campaign</Link>
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {!items ? <div className="h-40 rounded-xl bg-muted animate-pulse" /> : items.length === 0 ? (
          <div className="rounded-2xl border border-dashed p-12 text-center space-y-3">
            <p className="font-medium">No campaigns yet</p>
            <p className="text-sm text-muted-foreground">Create one, upload your candidate spreadsheet and launch the invitations.</p>
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {items.map((c) => (
              <Link key={c.id} href={c.campaign_status === "draft" && c.blueprint_status === "draft" ? `/dashboard/campaigns/new?id=${c.id}` : `/dashboard/campaigns/${c.id}`}
                className="rounded-xl border bg-card p-5 hover:border-primary/50 transition-colors space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="font-medium truncate">{c.title}</p>
                    <p className="text-xs text-muted-foreground truncate">{[c.department, c.location].filter(Boolean).join(" · ") || c.role}</p>
                  </div>
                  <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${TONE[c.campaign_status]}`}>{STATUS[c.campaign_status]}</span>
                </div>
                <div className="grid grid-cols-3 gap-2 text-center">
                  {[["Candidates", c.candidates], ["In progress", c.in_progress], ["Finished", c.completed]].map(([k, v]) => (
                    <div key={k} className="rounded-lg bg-muted/40 py-2"><p className="text-lg font-semibold tabular-nums">{v}</p><p className="text-[11px] text-muted-foreground">{k}</p></div>
                  ))}
                </div>
                <p className="text-xs text-muted-foreground">{c.deadline_at ? `Deadline ${new Date(c.deadline_at).toLocaleDateString()}` : "No deadline"}{c.awaiting_evaluation ? ` · ${c.awaiting_evaluation} awaiting evaluation` : ""}</p>
              </Link>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
