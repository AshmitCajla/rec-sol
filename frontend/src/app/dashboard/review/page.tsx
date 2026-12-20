"use client";

import { useCallback, useEffect, useRef, useState, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { api, type Candidate, type Evaluation, type Interview, type RecordingSegment } from "@/lib/api";

type Comparison = Awaited<ReturnType<typeof api.getComparison>>;
type Review = Awaited<ReturnType<typeof api.listReviews>>[number];
type Turn = Awaited<ReturnType<typeof api.getTranscript>>[number];
type Timeline = Awaited<ReturnType<typeof api.getTimeline>>;
type Resume = Awaited<ReturnType<typeof api.resumePreview>>;

const REC: Record<string, { label: string; style: string }> = {
  strong_advance: { label: "Strong advance", style: "bg-green-500/10 text-green-500 border-green-500/20" },
  advance: { label: "Advance", style: "bg-blue-500/10 text-blue-500 border-blue-500/20" },
  borderline: { label: "Borderline", style: "bg-yellow-500/10 text-yellow-500 border-yellow-500/20" },
  reject: { label: "Reject", style: "bg-red-500/10 text-red-500 border-red-500/20" },
  insufficient_data: { label: "Insufficient evidence", style: "bg-muted text-muted-foreground border-border" },
};

const pretty = (s: string) => s.replace(/_/g, " ");
const RESTORED = new Set(["tab_visible", "fullscreen_restored", "camera_restored", "screen_share_restored"]);

export default function ReviewPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <ReviewContent />
    </Suspense>
  );
}

type Tab = "assessment" | "transcript" | "recording" | "questions" | "profile" | "integrity";
const TABS: Array<[Tab, string]> = [
  ["assessment", "Assessment"], ["transcript", "Transcript"], ["recording", "Recording & transcript"], ["questions", "Question history"],
  ["profile", "Profile & resume"], ["integrity", "Integrity timeline"],
];

function OverrideForm({ onSubmit }: { onSubmit: (score: number, reason: string) => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [score, setScore] = useState(3);
  const [reason, setReason] = useState("");
  if (!open) return <button onClick={() => setOpen(true)} className="text-xs text-primary hover:underline">Override score</button>;
  return (
    <div className="mt-3 rounded-md border p-3 space-y-2">
      <div className="flex items-center gap-2 text-xs">
        <label htmlFor="ov-score">Your score</label>
        <select id="ov-score" value={score} onChange={(e) => setScore(Number(e.target.value))} className="h-7 rounded border bg-background px-2">
          {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </div>
      <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2} aria-label="Reason for override"
        placeholder="Reason (required, recorded in the audit log)" className="w-full rounded-md border bg-background px-2 py-1 text-sm" />
      <div className="flex gap-2">
        <button disabled={reason.trim().length < 10} onClick={() => onSubmit(score, reason.trim()).then(() => setOpen(false))}
          className="h-7 px-3 rounded-md bg-primary text-primary-foreground text-xs disabled:opacity-50">Save override</button>
        <button onClick={() => setOpen(false)} className="h-7 px-3 rounded-md border text-xs">Cancel</button>
      </div>
    </div>
  );
}

const SEGMENT_LABEL = (s: RecordingSegment) =>
  s.kind === "screen" ? "Shared screen" : s.mime.startsWith("video") ? "Camera and conversation" : "Conversation audio";

/** Meet-style review: the recording next to the transcript. Clicking a line jumps the player to that moment. */
function RecordingPanel({ candidateId, transcript, events }: { candidateId: string; transcript: Turn[]; events: Timeline["events"] }) {
  const [segments, setSegments] = useState<RecordingSegment[] | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const [src, setSrc] = useState<{ id: string; url: string; expires: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(0);
  const videoRef = useRef<HTMLVideoElement & HTMLAudioElement>(null);
  const resumeAt = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.listRecordings(candidateId).then((list) => {
      if (cancelled) return;
      setSegments(list);
      const first = list.find((s) => s.status !== "deleted" && s.kind === "session") ?? list.find((s) => s.status !== "deleted");
      setActive(first?.id ?? null);
    }).catch(() => !cancelled && setSegments([]));
    return () => { cancelled = true; };
  }, [candidateId]);

  // Signed URLs live for minutes: ask for a fresh one when switching segments or after it expires.
  const load = useCallback(async (id: string, at?: number) => {
    try {
      const r = await api.recordingPlayback(candidateId, id);
      setError(null);
      resumeAt.current = at ?? null;
      setSrc({ id, url: r.url, expires: new Date(r.expires_at).getTime() });
    } catch (e) {
      setError(e instanceof Error ? e.message : "The recording could not be loaded.");
    }
  }, [candidateId]);

  useEffect(() => {
    if (!active) return;
    const t = setTimeout(() => void load(active), 0); // fresh signed URL per segment
    return () => clearTimeout(t);
  }, [active, load]);

  const seg = segments?.find((s) => s.id === active) ?? null;
  const startMs = seg?.started_at ? new Date(seg.started_at).getTime() : null;
  const offsetOf = (iso: string | null) => (iso && startMs !== null ? (new Date(iso).getTime() - startMs) / 1000 : null);

  const seek = useCallback((seconds: number | null) => {
    const v = videoRef.current;
    if (!v || seconds === null || seconds < 0) return;
    if (src && new Date().getTime() > src.expires - 5000) return void load(src.id, seconds);
    v.currentTime = seconds;
    void v.play().catch(() => {});
  }, [src, load]);

  if (segments === null) return <p className="text-sm text-muted-foreground">Loading recordings…</p>;
  if (!segments.length) return <p className="text-sm text-muted-foreground">No recording for this interview. A recording exists only when the candidate consented and recording was enabled.</p>;
  const isVideo = seg?.mime.startsWith("video");
  const lines = transcript.map((m) => ({ ...m, offset: offsetOf(m.timestamp) }));
  const playingIdx = lines.reduce((best, l, i) => (l.offset !== null && l.offset <= now ? i : best), -1);
  const marks = events.filter((e) => e.kind === "proctoring").map((e) => ({ ...e, offset: offsetOf(e.at) }));
  const duration = seg?.duration_seconds ?? null;

  return (
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Recording parts">
        {segments.map((s) => (
          <button key={s.id} role="tab" aria-selected={s.id === active} disabled={s.status === "deleted"} onClick={() => setActive(s.id)}
            className={`rounded-md border px-3 py-1.5 text-xs ${s.id === active ? "bg-primary text-primary-foreground" : "hover:bg-muted"} disabled:opacity-50`}>
            {SEGMENT_LABEL(s)} · {s.started_at ? new Date(s.started_at).toLocaleTimeString() : "?"}
            {s.status === "partial" && " · partial"}{s.status === "deleted" && ` · deleted (${pretty(s.deletion_reason ?? "")})`}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_360px] gap-4">
        <div className="space-y-2">
          {error && <p className="text-xs text-destructive">{error}</p>}
          {!src || src.id !== active ? <div className="aspect-video rounded-lg bg-muted animate-pulse" /> : isVideo ? (
            <video key={src.url} ref={videoRef} src={src.url} controls preload="metadata" className="w-full rounded-lg bg-black aspect-video"
              onLoadedMetadata={(e) => { if (resumeAt.current !== null) { e.currentTarget.currentTime = resumeAt.current; resumeAt.current = null; } }}
              onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
              onError={() => active && load(active, videoRef.current?.currentTime)} />
          ) : (
            <audio key={src.url} ref={videoRef} src={src.url} controls className="w-full"
              onLoadedMetadata={(e) => { if (resumeAt.current !== null) { e.currentTarget.currentTime = resumeAt.current; resumeAt.current = null; } }}
              onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
              onError={() => active && load(active, videoRef.current?.currentTime)} />
          )}
          {duration !== null && marks.some((m) => m.offset !== null) && (
            <div className="relative h-6 rounded bg-muted" aria-label="Integrity events on the timeline">
              {marks.filter((m) => m.offset !== null && m.offset >= 0 && m.offset <= duration).map((m, i) => (
                <button key={i} title={`${pretty(m.type)}${m.details ? `: ${m.details}` : ""}`} onClick={() => seek(m.offset)}
                  className={`absolute top-1 h-4 w-1.5 rounded ${RESTORED.has(m.type) ? "bg-emerald-500" : "bg-amber-500"}`}
                  style={{ left: `${(m.offset! / duration) * 100}%` }} aria-label={`Jump to ${pretty(m.type)}`} />
              ))}
            </div>
          )}
          {seg?.status === "partial" && <p className="text-xs text-amber-600">Part of this recording did not upload (network loss or a closed tab). Playback stops at the first gap.</p>}
          {seg && <p className="text-xs text-muted-foreground">Kept for {seg.retention_days} days; deleted automatically on {new Date(seg.expires_at).toLocaleDateString()}. The link to this video expires after a few minutes and is refreshed when needed.</p>}
          <p className="text-xs text-muted-foreground">Integrity markers (amber) are technical events such as a tab switch. They are not proof of anything and are never used in the AI score.</p>
        </div>
        <ol className="max-h-[32rem] overflow-y-auto rounded-lg border divide-y" aria-label="Transcript, click a line to play from there">
          {lines.map((m, i) => (
            <li key={i}>
              <button onClick={() => seek(m.offset)} disabled={m.offset === null || m.offset < 0}
                className={`w-full text-left px-3 py-2 hover:bg-muted/60 disabled:cursor-default ${i === playingIdx ? "bg-primary/5 border-l-2 border-primary" : ""}`}>
                <span className="flex justify-between text-[11px] text-muted-foreground">
                  <span>{m.role === "candidate" ? "Candidate" : "AI interviewer"}{m.kind && m.kind !== "answer" && m.kind !== "question" ? ` · ${pretty(m.kind)}` : ""}</span>
                  {m.offset !== null && m.offset >= 0 && <span>{Math.floor(m.offset / 60)}:{String(Math.floor(m.offset % 60)).padStart(2, "0")}</span>}
                </span>
                <span className="block mt-0.5">{m.content}</span>
              </button>
            </li>
          ))}
          {!lines.length && <li className="p-3 text-muted-foreground">No transcript.</li>}
        </ol>
      </div>
    </div>
  );
}

function CandidateDetail({ candidateId }: { candidateId: string }) {
  const [evaluation, setEvaluation] = useState<Evaluation | null | undefined>(undefined);
  const [candidate, setCandidate] = useState<Candidate | null>(null);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [transcript, setTranscript] = useState<Turn[]>([]);
  const [timeline, setTimeline] = useState<Timeline | null>(null);
  const [resume, setResume] = useState<Resume | null>(null);
  const [tab, setTab] = useState<Tab>("assessment");
  const [decision, setDecision] = useState("");
  const [feedback, setFeedback] = useState("");
  const [recOverride, setRecOverride] = useState("");
  const [recReason, setRecReason] = useState("");
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(() =>
    Promise.all([
      api.getEvaluation(candidateId).catch(() => null),
      api.getTranscript(candidateId).catch(() => []),
      api.getTimeline(candidateId).catch(() => null),
      api.getCandidate(candidateId).catch(() => null),
    ]).then(([ev, tr, tl, cand]) => {
      setEvaluation(ev);
      setTranscript(tr);
      setTimeline(tl);
      setCandidate(cand);
      if (ev) api.listReviews(ev.id).then(setReviews).catch(() => setReviews([]));
    }), [candidateId]);

  useEffect(() => {
    load();
  }, [load]);

  const openTab = (t: Tab) => {
    setTab(t);
    if (t === "profile" && !resume) api.resumePreview(candidateId).then(setResume).catch(() => setResume(null));
  };

  const submit = async () => {
    if (!evaluation || !feedback.trim()) return;
    try {
      await api.addReview(evaluation.id, { feedback: feedback.trim(), ...(decision ? { decision } : {}) });
      setFeedback("");
      setDecision("");
      setNote(decision ? "Decision recorded." : "Note added.");
      load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Failed to save");
    }
  };

  const override = async (data: { competency?: string; score?: number; recommendation?: string; reason: string }) => {
    if (!evaluation) return;
    try {
      setEvaluation(await api.overrideAssessment(evaluation.id, data));
      setNote("Override saved and audited. The AI assessment is kept unchanged alongside it.");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Failed to save override");
      throw e;
    }
  };

  const reevaluate = async () => {
    try {
      await api.requestEvaluation(candidateId);
      setNote("Re-evaluation queued. Refresh in a minute; previous versions are kept.");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Failed");
    }
  };

  if (evaluation === undefined) return <p className="py-16 text-center text-muted-foreground">Loading…</p>;

  const adjusted = evaluation?.adjusted;
  const coveragePct = Math.round((evaluation?.coverage ?? 0) * 100);
  const questions = transcript.filter((m) => m.role !== "candidate");
  const unassessed = evaluation?.evidence.filter((e) => e.status !== "assessed") ?? [];

  return (
    <div className="space-y-6">
      {candidate && (
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h2 className="text-xl font-bold">{candidate.name}</h2>
          {candidate.email && <span className="text-sm text-muted-foreground">{candidate.email}</span>}
          <span className="text-xs rounded-full bg-muted px-2 py-0.5 capitalize">{pretty(candidate.stage)}</span>
          {candidate.profile_verified_at ? <span className="text-xs text-green-600">Profile verified</span> : <span className="text-xs text-amber-600">Profile not verified</span>}
        </div>
      )}

      {!evaluation ? (
        <div className="rounded-lg border p-6 text-center text-sm text-muted-foreground space-y-3">
          <p>No evaluation yet. It is generated in the background after the interview ends.</p>
          <button onClick={reevaluate} className="text-primary hover:underline">Queue evaluation</button>
        </div>
      ) : (
        <div className="flex items-start justify-between gap-6">
          <div>
            <h3 className="text-lg font-semibold">AI evaluation <span className="text-sm font-normal text-muted-foreground">v{evaluation.version}</span></h3>
            <p className="text-xs text-muted-foreground mt-1">
              {evaluation.model_provider}/{evaluation.model_name} · prompt {evaluation.prompt_version} · rubric {evaluation.rubric_version}
            </p>
            {evaluation.summary && <p className="text-sm mt-3 max-w-2xl">{evaluation.summary}</p>}
            <p className="text-xs text-muted-foreground mt-2">
              Decision support only. Scores rest on quotes verified against the transcript; competencies without evidence have no score.
            </p>
            {evaluation.flags?.includes("candidate_text_contained_instructions") && (
              <p role="alert" className="mt-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-400">
                Some answers contained text addressed to the evaluator (for example asking for a high score). That text was not accepted as evidence. Please read the transcript.
              </p>
            )}
          </div>
          <div className="text-right shrink-0">
            <span className={`inline-flex rounded-full border px-3 py-1 text-sm font-medium ${REC[evaluation.overall_recommendation]?.style || ""}`}>
              AI: {REC[evaluation.overall_recommendation]?.label || evaluation.overall_recommendation}
            </span>
            <div className="text-2xl font-bold mt-1">{evaluation.overall_score != null ? `${evaluation.overall_score.toFixed(1)}/5` : "—"}</div>
            <div className={`text-xs ${evaluation.assessment_complete ? "text-muted-foreground" : "text-amber-600"}`}>
              {evaluation.assessment_complete ? "Covers every competency" : `Partial score: covers ${coveragePct}% of the blueprint weight`}
            </div>
            {adjusted && (
              <div className="mt-2 text-xs rounded-md border px-2 py-1">
                <div>With your overrides: <strong>{adjusted.overall_score != null ? `${adjusted.overall_score.toFixed(1)}/5` : "—"}</strong> · {Math.round(adjusted.coverage * 100)}% covered</div>
                {adjusted.recommendation && <div>Your recommendation: <strong>{REC[adjusted.recommendation]?.label || adjusted.recommendation}</strong></div>}
              </div>
            )}
            <button onClick={reevaluate} className="text-xs text-primary hover:underline mt-1">Re-run evaluation</button>
          </div>
        </div>
      )}

      {note && <div role="status" className="rounded-md border bg-muted px-3 py-2 text-sm">{note}</div>}

      <div className="flex gap-4 border-b text-sm overflow-x-auto" role="tablist">
        {TABS.map(([t, label]) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => openTab(t)}
            className={`pb-2 whitespace-nowrap ${tab === t ? "border-b-2 border-primary font-medium" : "text-muted-foreground"}`}>
            {label}{t === "integrity" && timeline?.events.some((e) => e.kind === "proctoring") ? ` (${timeline.events.filter((e) => e.kind === "proctoring").length})` : ""}
          </button>
        ))}
      </div>

      {tab === "assessment" && evaluation && (
        <div className="space-y-4">
          {unassessed.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Without a score: {unassessed.map((e) => `${pretty(e.competency)} (${e.status === "not_assessed" ? "never asked or answered" : "answered, needs your review"})`).join(", ")}.
            </p>
          )}
          {evaluation.evidence.map((ev) => {
            const adj = adjusted?.competencies[ev.competency];
            return (
              <div key={ev.competency} className={`rounded-lg border bg-card p-5 ${ev.status === "not_assessed" ? "opacity-70" : ev.status === "attempted_unscored" ? "border-amber-500/40" : ""}`}>
                <div className="flex items-center justify-between mb-2">
                  <div>
                    <h4 className="font-semibold capitalize">{pretty(ev.competency)}</h4>
                    <p className="text-xs text-muted-foreground">
                      Weight {Math.round(ev.weight * 100)}%{typeof ev.attempts === "number" ? ` · ${ev.attempts} answer${ev.attempts === 1 ? "" : "s"}` : ""}
                    </p>
                  </div>
                  {ev.status === "not_assessed" ? (
                    <span className="text-xs rounded-full bg-muted px-2 py-0.5">Not assessed (never asked or answered)</span>
                  ) : ev.status === "attempted_unscored" && !adj?.overridden ? (
                    <span className="text-xs rounded-full bg-amber-500/10 text-amber-600 px-2 py-0.5">Answered, not scored: needs your review</span>
                  ) : (
                    <div className="flex items-center gap-3">
                      {ev.status === "assessed" && <span className="text-xs text-muted-foreground">{ev.confidence} confidence</span>}
                      {adj?.overridden ? (
                        <span className="text-xl font-bold">{adj.score}/5 <span className="text-xs font-normal text-muted-foreground">yours · AI {ev.score ?? "—"}</span></span>
                      ) : (
                        <span className="text-xl font-bold">{ev.score}/5</span>
                      )}
                    </div>
                  )}
                </div>
                {adj?.overridden && <p className="text-xs text-primary mb-2">Override reason: {adj.reason}</p>}
                {ev.explanation && <p className="text-sm text-muted-foreground mb-2">{ev.explanation}</p>}
                {(ev.evidence_sources?.length ? ev.evidence_sources : ev.evidence_quotes.map((q) => ({ quote: q, question: null, sequence_number: null }))).map((src, i) => (
                  <figure key={i} className="my-2">
                    <blockquote className="border-l-2 border-primary/30 pl-3 py-1 text-sm italic">&ldquo;{src.quote}&rdquo;</blockquote>
                    {src.question && <figcaption className="pl-3 text-[11px] text-muted-foreground">Answer #{src.sequence_number} to: {src.question}</figcaption>}
                  </figure>
                ))}
                {ev.missing_concepts.length > 0 && <p className="text-xs text-muted-foreground mt-2">Not demonstrated: {ev.missing_concepts.join(", ")}</p>}
                {!!ev.rubric_criteria?.length && (
                  <details className="mt-2 text-xs text-muted-foreground">
                    <summary className="cursor-pointer">Rubric applied</summary>
                    <ul className="list-disc pl-5 mt-1 space-y-0.5">{ev.rubric_criteria.map((r, i) => <li key={i}>{r}</li>)}</ul>
                  </details>
                )}
                <div className="mt-2">
                  {ev.status === "not_assessed"
                    ? <p className="text-[11px] text-muted-foreground">No evidence to score. Request another interview to assess this.</p>
                    : <OverrideForm onSubmit={(score, reason) => override({ competency: ev.competency, score, reason })} />}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {tab === "transcript" && (
        <div className="space-y-2 text-sm">
          {transcript.map((m, i) => (
            <div key={i} className={`rounded-md px-3 py-2 ${m.role === "candidate" ? "bg-primary/5 ml-8" : "bg-muted mr-8"}`}>
              <div className="text-[10px] uppercase tracking-wide text-muted-foreground mb-0.5">
                {m.role}{m.kind ? ` · ${m.kind}` : ""}{m.competency ? ` · ${pretty(m.competency)}` : ""}
              </div>
              {m.content}
            </div>
          ))}
          {transcript.length === 0 && <p className="text-muted-foreground">No transcript.</p>}
        </div>
      )}

      {tab === "recording" && <RecordingPanel candidateId={candidateId} transcript={transcript} events={timeline?.events ?? []} />}

      {tab === "questions" && (
        <ol className="space-y-2 text-sm list-decimal pl-5">
          {questions.map((m, i) => (
            <li key={i}>
              <span className="text-[10px] uppercase tracking-wide text-muted-foreground mr-2">
                {pretty(m.kind || "question")}{m.competency ? ` · ${pretty(m.competency)}` : ""}
              </span>
              {m.content}
            </li>
          ))}
          {questions.length === 0 && <p className="text-muted-foreground">No questions asked yet.</p>}
        </ol>
      )}

      {tab === "profile" && (
        <div className="space-y-4 text-sm">
          {candidate?.resume_skills?.length ? <p><span className="text-muted-foreground">Skills:</span> {candidate.resume_skills.join(", ")}</p> : null}
          {resume?.profile.projects?.length ? (
            <div>
              <h4 className="font-semibold mb-1">Projects</h4>
              <ul className="space-y-1">{resume.profile.projects.map((p, i) => <li key={i}><strong>{p.name}</strong>{p.description ? `: ${p.description}` : ""}</li>)}</ul>
            </div>
          ) : null}
          <p className="text-xs text-muted-foreground">The resume is shown for context only. It is never given to the evaluator and is not evidence for any score.</p>
          {resume?.text ? <pre className="whitespace-pre-wrap rounded-md border bg-muted/30 p-3 text-xs max-h-[28rem] overflow-y-auto">{resume.text}</pre>
            : <p className="text-muted-foreground">{resume === null ? "Loading or no resume on file." : "No resume text."}</p>}
        </div>
      )}

      {tab === "integrity" && (
        <div className="space-y-2 text-sm">
          <p className="text-xs text-muted-foreground">Browser signals and connection events. They can have innocent causes (notifications, accessibility tools, network drops) and are context for you, never part of the score or proof of misconduct.</p>
          {timeline?.policy && (
            <p className="text-xs">
              Mode: <strong className="capitalize">{timeline.policy.mode}</strong>
              {timeline.policy.accommodated && <span className="ml-2 rounded bg-blue-500/10 text-blue-600 px-1.5 py-0.5">Accommodation granted: device requirements and in-page blocking off</span>}
              {!!timeline.paused_seconds && <span className="ml-2 text-muted-foreground">Paused {Math.round(timeline.paused_seconds / 60)} min in total (not counted against the time budget, up to 10 min)</span>}
            </p>
          )}
          {timeline?.events.map((e, i) => (
            <div key={i} className="flex gap-3">
              <span className="text-xs text-muted-foreground w-20 shrink-0">{e.at ? new Date(e.at).toLocaleTimeString() : "—"}</span>
              <span className={`text-xs rounded px-2 py-0.5 ${e.kind === "proctoring" && !RESTORED.has(e.type) ? "bg-amber-500/10 text-amber-700 dark:text-amber-400" : RESTORED.has(e.type) ? "bg-green-500/10 text-green-700 dark:text-green-400" : "bg-muted"}`}>{e.kind === "state" ? `interview ${pretty(e.type)}` : pretty(e.type)}</span>
              <span className="text-muted-foreground flex-1">{e.details}</span>
            </div>
          ))}
          {!timeline?.events.length && <p className="text-muted-foreground">No events.</p>}
          {timeline?.state_log_truncated && <p className="text-xs text-muted-foreground">Only the most recent 50 state changes are kept.</p>}
        </div>
      )}

      {evaluation && (
        <div className="rounded-lg border bg-card p-5 space-y-3">
          <h3 className="font-semibold">Notes and final decision</h3>
          {reviews.length > 0 && (
            <div className="space-y-2 text-sm">
              {reviews.map((r) => (
                <div key={r.id} className="rounded-md bg-muted/40 px-3 py-2">
                  <span className="text-xs text-muted-foreground">{new Date(r.created_at).toLocaleString()}</span>
                  <span className="ml-2 text-xs font-medium uppercase">{r.decision || "note"}</span>
                  <p>{r.feedback}</p>
                </div>
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            {[["advance", "Advance"], ["hold", "Hold"], ["reject", "Reject"], ["reinterview", "Request another interview"]].map(([d, label]) => (
              <button key={d} onClick={() => setDecision(decision === d ? "" : d)} aria-pressed={decision === d}
                className={`h-8 px-3 rounded-md border text-xs ${decision === d ? "bg-primary text-primary-foreground" : "hover:bg-muted"}`}>{label}</button>
            ))}
          </div>
          <textarea value={feedback} onChange={(e) => setFeedback(e.target.value)} rows={3} aria-label="Notes or reasoning"
            className="flex w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
            placeholder="Notes or reasoning (required). Pick a decision above, or leave none to add a note." />
          <button onClick={submit} disabled={!feedback.trim()} className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">
            {decision ? "Record decision" : "Add note"}
          </button>

          <details className="pt-2 border-t">
            <summary className="cursor-pointer text-sm font-medium">Override the AI recommendation</summary>
            <div className="mt-2 space-y-2">
              <select value={recOverride} onChange={(e) => setRecOverride(e.target.value)} aria-label="Your recommendation"
                className="h-8 rounded-md border bg-background px-2 text-sm">
                <option value="">Choose…</option>
                {Object.entries(REC).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
              <textarea value={recReason} onChange={(e) => setRecReason(e.target.value)} rows={2} aria-label="Reason for recommendation override"
                placeholder="Reason (required, audited)" className="w-full rounded-md border bg-background px-3 py-2 text-sm" />
              <button disabled={!recOverride || recReason.trim().length < 10}
                onClick={() => override({ recommendation: recOverride, reason: recReason.trim() }).then(() => { setRecOverride(""); setRecReason(""); }).catch(() => {})}
                className="h-8 px-3 rounded-md border text-xs disabled:opacity-50">Save override</button>
            </div>
          </details>
        </div>
      )}
    </div>
  );
}

function ReviewContent() {
  const params = useSearchParams();
  const interviewId = params.get("interview") || "";
  const [interview, setInterview] = useState<Interview | null>(null);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [selected, setSelected] = useState<string | null>(params.get("candidate"));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!interviewId) return;
    Promise.all([api.getInterview(interviewId), api.listCandidates(interviewId), api.getComparison(interviewId)])
      .then(([iv, cands, cmp]) => {
        setInterview(iv);
        setCandidates(cands);
        setComparison(cmp);
      })
      .catch((e) => setError(e.message));
  }, [interviewId]);

  if (!interviewId) return <p className="p-8 text-muted-foreground">No interview selected. <Link href="/dashboard" className="text-primary">Back to dashboard</Link></p>;
  if (error) return <p className="p-8 text-destructive">{error}</p>;

  const competencies = Object.keys(comparison?.competencies || {});

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center gap-4 text-sm">
          <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">&larr; Dashboard</Link>
          <span className="text-muted-foreground">/</span>
          <Link href={`/dashboard/interviews/${interviewId}`} className="text-muted-foreground hover:text-foreground">{interview?.title || "Interview"}</Link>
          <span className="text-muted-foreground">/</span>
          <span className="font-medium">Review</span>
        </div>
      </nav>

      <div className="max-w-7xl mx-auto px-6 py-8 space-y-8">
        {comparison && comparison.candidates.length > 0 && (
          <section className="rounded-lg border bg-card overflow-x-auto">
            <div className="p-4 border-b">
              <h2 className="font-semibold">Comparison</h2>
              <p className="text-xs text-muted-foreground">
                Listed alphabetically, not ranked. Every candidate on the same blueprint version was asked the same core questions. — means not assessed.
              </p>
            </div>
            {comparison.warnings.map((w) => (
              <div key={w.code} role="alert" className="mx-4 mt-3 rounded-md border border-yellow-500/30 bg-yellow-500/10 px-3 py-2 text-xs text-yellow-700 dark:text-yellow-400">
                {w.message}{w.code === "mixed_rubric_versions" ? " Rows marked “older version” used a different blueprint." : ""}
              </div>
            ))}
            <table className="w-full text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr className="border-b">
                  <th className="text-left p-3">Candidate</th>
                  {competencies.map((c) => <th key={c} className="p-3 capitalize">{pretty(c)}</th>)}
                  <th className="p-3">Overall</th>
                  <th className="p-3">Coverage</th>
                  <th className="p-3 text-left">Strengths</th>
                  <th className="p-3 text-left">Weak (1–2)</th>
                  <th className="p-3 text-left">No evidence for</th>
                  <th className="p-3">AI</th>
                  <th className="p-3">Decision</th>
                </tr>
              </thead>
              <tbody>
                {comparison.candidates.flatMap((row) => [
                  <tr key={row.candidate_id} onClick={() => setSelected(row.candidate_id)}
                    className={`border-b cursor-pointer hover:bg-muted/40 ${selected === row.candidate_id ? "bg-primary/5" : ""}`}>
                    <td className="p-3 font-medium">
                      {row.name}
                      {row.blueprint_version != null && <span className="ml-2 text-[10px] text-muted-foreground">v{row.blueprint_version}</span>}
                      {!row.current_rubric && <span className="ml-2 rounded border px-1.5 py-0.5 text-[10px] text-yellow-600">older version</span>}
                      {row.flags?.length ? <span className="ml-2 rounded border border-amber-500/40 px-1.5 py-0.5 text-[10px] text-amber-600">check transcript</span> : null}
                    </td>
                    {competencies.map((c) => {
                      const s = row.scores[c];
                      const shown = s?.adjusted_score ?? s?.score;
                      return (
                        <td key={c} className="p-3 text-center" title={s ? `${s.status.replace(/_/g, " ")} · ${s.confidence} confidence · ${s.verified_quotes ?? 0} verified quote(s)` : "not in this version"}>
                          {shown ?? (s?.status === "attempted_unscored" ? <span className="text-amber-600">?</span> : "—")}
                          {s?.adjusted_score != null && <span className="text-[10px] text-primary">*</span>}
                          {s && s.score != null && <div className="text-[10px] text-muted-foreground">{s.confidence[0]} · {s.verified_quotes ?? 0}q</div>}
                        </td>
                      );
                    })}
                    <td className="p-3 text-center font-semibold">
                      {row.overall_score?.toFixed(1) ?? "—"}
                      {row.adjusted_overall_score != null && <div className="text-[10px] font-normal text-primary">yours {row.adjusted_overall_score.toFixed(1)}</div>}
                    </td>
                    <td className={`p-3 text-center ${row.assessment_complete ? "" : "text-amber-600"}`}>{Math.round((row.coverage ?? 0) * 100)}%</td>
                    <td className="p-3 text-xs capitalize">{row.strengths?.map(pretty).join(", ") || "—"}</td>
                    <td className="p-3 text-xs capitalize">{row.weaknesses?.map(pretty).join(", ") || "—"}</td>
                    <td className="p-3 text-xs capitalize text-muted-foreground">{row.missing_evidence?.map(pretty).join(", ") || "—"}</td>
                    <td className="p-3 text-center text-xs">{REC[row.recruiter_recommendation || row.recommendation || ""]?.label || "—"}{row.recruiter_recommendation ? " *" : ""}</td>
                    <td className="p-3 text-center text-xs capitalize">{row.decision || "—"}</td>
                  </tr>,
                  ...(selected === row.candidate_id ? [
                  <tr key={`${row.candidate_id}-evidence`} className="border-b bg-primary/5">
                    <td colSpan={competencies.length + 8} className="px-3 pb-3">
                      <p className="text-[11px] font-medium text-muted-foreground mb-1">Evidence behind {row.name}&apos;s scores (the candidate&apos;s own words)</p>
                      <ul className="grid gap-1 sm:grid-cols-2 text-xs">
                        {competencies.map((c) => {
                          const s = row.scores[c];
                          return (
                            <li key={c}><span className="capitalize font-medium">{pretty(c)}:</span>{" "}
                              {s?.evidence_quote ? <q className="italic">{s.evidence_quote}</q>
                                : <span className="text-muted-foreground">{s?.status === "not_assessed" || !s ? "not assessed: no score given" : "no verified quote"}</span>}
                              {s?.missing_concepts?.length ? <span className="text-muted-foreground"> · missing: {s.missing_concepts.slice(0, 3).join(", ")}</span> : null}
                            </li>
                          );
                        })}
                      </ul>
                    </td>
                  </tr>] : []),
                ])}
              </tbody>
            </table>
            <p className="px-4 py-2 text-[11px] text-muted-foreground">
              Cells show score, then confidence (h/m/l) and verified quotes. ? = answered but not scored. * = changed by a recruiter. Strengths are competencies scored 4 or 5 with verified evidence.
            </p>
          </section>
        )}

        <div className="flex flex-col md:flex-row gap-6 md:gap-8">
          <aside className="w-full md:w-60 shrink-0 space-y-1">
            <h3 className="text-sm font-semibold mb-2">All candidates</h3>
            {candidates.map((c) => (
              <button key={c.id} onClick={() => setSelected(c.id)}
                className={`w-full text-left rounded-md px-3 py-2 text-sm ${selected === c.id ? "bg-primary/10 text-primary" : "hover:bg-muted"}`}>
                <div className="font-medium">{c.name}</div>
                <div className="text-xs text-muted-foreground">{pretty(c.status)}</div>
              </button>
            ))}
            {candidates.length === 0 && <p className="text-sm text-muted-foreground">No candidates yet.</p>}
          </aside>
          <main className="flex-1 min-w-0">
            {selected ? <CandidateDetail key={selected} candidateId={selected} /> : <p className="py-16 text-center text-muted-foreground">Select a candidate.</p>}
          </main>
        </div>
      </div>
    </div>
  );
}
