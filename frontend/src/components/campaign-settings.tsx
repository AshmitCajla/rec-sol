"use client";

import { useState } from "react";
import { api, type Interview, type ReminderRules } from "@/lib/api";

const DEFAULT_RULES: ReminderRules = {
  enabled: false, first_after_hours: 48, every_hours: 72, max_reminders: 2, deadline_hours_before: 24,
  include_started: true,
};

/** A datetime-local value in the browser's time zone, from an ISO timestamp. */
function toLocalInput(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const input = "h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
}

function NumberInput({ value, onChange, min, max, disabled, label }: {
  value: number; onChange: (n: number) => void; min: number; max: number; disabled?: boolean; label: string;
}) {
  return (
    <input type="number" inputMode="numeric" aria-label={label} className={input} min={min} max={max} value={value} disabled={disabled}
      onChange={(e) => onChange(Math.max(min, Math.min(max, Number(e.target.value) || min)))} />
  );
}

/** Campaign settings: who/where/when, invitation expiry, automatic reminders and open/closed status. */
export function CampaignSettingsForm({ interview, onSaved }: { interview: Interview; onSaved: (msg: string) => void }) {
  const [f, setF] = useState({
    department: interview.department ?? "", location: interview.location ?? "", language: interview.language ?? "en-IN",
    deadline: toLocalInput(interview.expires_at), inviteDays: interview.invite_expiry_days ?? 14,
    minutes: interview.time_budget_minutes,
  });
  const [rules, setRules] = useState<ReminderRules>({ ...DEFAULT_RULES, ...(interview.reminder_rules ?? {}) });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const open = interview.status === "active";

  const save = async () => {
    setError("");
    if (f.deadline && new Date(f.deadline) <= new Date()) {
      setError("The deadline must be in the future.");
      return;
    }
    setBusy(true);
    try {
      await api.updateInterview(interview.id, {
        department: f.department.trim() || null, location: f.location.trim() || null, language: f.language,
        expires_at: f.deadline ? new Date(f.deadline).toISOString() : null, invite_expiry_days: f.inviteDays,
        time_budget_minutes: f.minutes, reminder_rules: rules,
      });
      onSaved("Campaign settings saved. Invitations sent from now on use them.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save the settings");
    } finally {
      setBusy(false);
    }
  };

  const toggleOpen = async () => {
    const msg = open
      ? "Close this campaign? Candidates who have not started can no longer start, and no reminders are sent. You can reopen it later."
      : "Reopen this campaign? Valid invitation links work again and reminders resume.";
    if (!window.confirm(msg)) return;
    setBusy(true);
    setError("");
    try {
      await api.updateInterview(interview.id, { status: open ? "archived" : "active" });
      onSaved(open ? "Campaign closed." : "Campaign reopened.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not change the status");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-4 sm:p-6 space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3">
        <div>
          <p className="text-sm font-medium">Campaign status: <span className={open ? "text-emerald-500" : "text-amber-500"}>{open ? "Open" : "Closed"}</span></p>
          <p className="text-xs text-muted-foreground">{open ? "Invited candidates can take the interview." : "Nobody can start the interview and no reminders are sent."}</p>
        </div>
        <button onClick={toggleOpen} disabled={busy} className="h-9 px-4 rounded-md border text-sm hover:bg-muted disabled:opacity-50">
          {open ? "Close campaign" : "Reopen campaign"}
        </button>
      </div>

      <section className="grid gap-4 sm:grid-cols-2">
        <Field label="Department"><input className={input} value={f.department} maxLength={120} placeholder="e.g. Platform Engineering"
          onChange={(e) => setF({ ...f, department: e.target.value })} /></Field>
        <Field label="Location"><input className={input} value={f.location} maxLength={120} placeholder="e.g. Bengaluru (hybrid)"
          onChange={(e) => setF({ ...f, location: e.target.value })} /></Field>
        <Field label="Interview language" hint="Speech recognition and the AI voice are set up and tested for English (India) only.">
          <select className={input} value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })}>
            <option value="en-IN">English (India)</option>
          </select>
        </Field>
        <Field label="Interview duration (minutes)" hint="Between 5 and 120.">
          <NumberInput label="Interview duration in minutes" value={f.minutes} min={5} max={120} onChange={(n) => setF({ ...f, minutes: n })} />
        </Field>
        <Field label="Campaign deadline" hint="After this, nobody can start the interview. Leave empty for no deadline.">
          <input type="datetime-local" className={input} value={f.deadline} onChange={(e) => setF({ ...f, deadline: e.target.value })} />
        </Field>
        <Field label="Invitation links expire after (days)" hint="Never later than the campaign deadline. Applies to invitations sent from now on.">
          <NumberInput label="Invitation expiry in days" value={f.inviteDays} min={1} max={60} onChange={(n) => setF({ ...f, inviteDays: n })} />
        </Field>
      </section>

      <section className="space-y-4">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h3 className="text-sm font-semibold">Automatic reminders</h3>
            <p className="text-xs text-muted-foreground max-w-xl">Emails candidates who have not started, or started and did not finish. Never after they complete or withdraw, or once the campaign is closed. Each reminder contains a new personal link; earlier links stop working.</p>
          </div>
          <label className="flex items-center gap-2 text-sm shrink-0">
            <input type="checkbox" checked={rules.enabled} onChange={(e) => setRules({ ...rules, enabled: e.target.checked })} />
            {rules.enabled ? "On" : "Off"}
          </label>
        </div>
        <fieldset disabled={!rules.enabled} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4 disabled:opacity-60">
          <Field label="First reminder after (hours)"><NumberInput label="First reminder after hours" value={rules.first_after_hours} min={1} max={336} onChange={(n) => setRules({ ...rules, first_after_hours: n })} /></Field>
          <Field label="Then every (hours)"><NumberInput label="Reminder interval hours" value={rules.every_hours} min={12} max={336} onChange={(n) => setRules({ ...rules, every_hours: n })} /></Field>
          <Field label="At most (per candidate)"><NumberInput label="Maximum reminders" value={rules.max_reminders} min={0} max={5} onChange={(n) => setRules({ ...rules, max_reminders: n })} /></Field>
          <Field label="Deadline nudge (hours before)" hint={f.deadline ? undefined : "Needs a campaign deadline."}>
            <NumberInput label="Deadline reminder hours before" value={rules.deadline_hours_before ?? 24} min={1} max={168} onChange={(n) => setRules({ ...rules, deadline_hours_before: n })} />
          </Field>
          <label className="flex items-center gap-2 text-sm sm:col-span-2 lg:col-span-4">
            <input type="checkbox" checked={rules.include_started} onChange={(e) => setRules({ ...rules, include_started: e.target.checked })} />
            Also remind candidates who started but did not finish
          </label>
        </fieldset>
      </section>

      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <div className="flex justify-end">
        <button onClick={save} disabled={busy} className="h-9 px-5 rounded-md bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50">
          {busy ? "Saving…" : "Save campaign settings"}
        </button>
      </div>
    </div>
  );
}
