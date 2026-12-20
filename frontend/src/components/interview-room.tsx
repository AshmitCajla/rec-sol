"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Mic, MicOff, MonitorUp, Video as VideoIcon, VideoOff, RotateCcw, Keyboard, LogOut, Circle, Loader2, Pause,
  CheckCircle2, ShieldCheck, Volume2,
} from "lucide-react";
import type { CandidateEntry, ConsentDisclosure } from "@/lib/api";
import { useVoiceInterview, type Phase } from "@/hooks/useVoiceInterview";
import { useProctoring } from "@/hooks/useProctoring";
import { useSessionRecorder } from "@/hooks/useSessionRecorder";

type Step = "welcome" | "consent" | "setup" | "interview";

const PHASE_LABEL: Record<Phase, string> = {
  waiting: "Connecting…", consent: "Consent", setup: "Getting ready", speaking: "Interviewer is speaking",
  listening: "Listening. Answer whenever you're ready", hearing: "Hearing you…", transcribing: "Transcribing your answer…",
  thinking: "Thinking…", paused: "Paused", completed: "Interview complete", withdrawn: "Interview ended",
  declined: "Interview not started",
};

function cls(...c: Array<string | false | null | undefined>) {
  return c.filter(Boolean).join(" ");
}

function Video({ stream, className, mirror = true }: { stream: MediaStream | null; className?: string; mirror?: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.srcObject = stream;
  }, [stream]);
  if (!stream) return null;
  return <video ref={ref} autoPlay playsInline muted className={cls("object-cover", mirror && "-scale-x-100", className)} />;
}

/** The AI interviewer: animated while speaking, pulsing while thinking, calm while listening. */
function AiAvatar({ phase }: { phase: Phase }) {
  const speaking = phase === "speaking" || phase === "consent";
  const thinking = phase === "thinking" || phase === "transcribing";
  const hearing = phase === "hearing";
  return (
    <div className="relative flex items-center justify-center">
      <div className={cls("absolute h-40 w-40 rounded-full transition-all duration-500",
        speaking ? "bg-sky-400/25 scale-110 animate-pulse" : hearing ? "bg-emerald-400/20 scale-105" : "bg-transparent")} />
      <div className={cls("relative h-28 w-28 rounded-full flex items-center justify-center shadow-xl transition-colors duration-500",
        speaking ? "bg-sky-500" : thinking ? "bg-violet-500" : hearing ? "bg-emerald-500" : "bg-slate-700")}>
        {thinking ? (
          <div className="flex gap-1.5">
            {[0, 150, 300].map((d) => <span key={d} className="h-2.5 w-2.5 rounded-full bg-white animate-bounce" style={{ animationDelay: `${d}ms` }} />)}
          </div>
        ) : speaking ? (
          <div className="flex items-end gap-1 h-8" aria-hidden>
            {[14, 26, 32, 22, 16].map((h, i) => (
              <span key={i} className="w-1.5 rounded-full bg-white origin-bottom animate-[rs-eq_0.9s_ease-in-out_infinite]"
                style={{ height: h, animationDelay: `${i * 120}ms` }} />
            ))}
          </div>
        ) : (
          <span className="text-white font-semibold text-2xl tracking-wide">AI</span>
        )}
      </div>
    </div>
  );
}

function LevelMeter({ level, active }: { level: number; active: boolean }) {
  const bars = 5;
  const lit = Math.min(bars, Math.round(Math.sqrt(level) * 18));
  return (
    <div className="flex items-end gap-0.5 h-4" aria-hidden>
      {Array.from({ length: bars }, (_, i) => (
        <span key={i} className={cls("w-1 rounded-sm", active && i < lit ? "bg-emerald-400" : "bg-white/25")} style={{ height: 6 + i * 2.5 }} />
      ))}
    </div>
  );
}

function StatusPill({ ok, icon, label }: { ok: boolean | null; icon: React.ReactNode; label: string }) {
  return (
    <span className={cls("inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium",
      ok === null ? "bg-white/10 text-white/60" : ok ? "bg-white/10 text-white" : "bg-amber-500/20 text-amber-200")}>
      {icon}{label}
    </span>
  );
}

function Disclosure({ d }: { d: ConsentDisclosure }) {
  return (
    <dl className="grid gap-3 text-sm">
      <div><dt className="font-medium">Who you are talking to</dt><dd className="text-muted-foreground">An AI interviewer. People on the hiring team review the interview and make every decision.</dd></div>
      <div><dt className="font-medium">What is captured</dt><dd className="text-muted-foreground">
        {d.recording_enabled ? `Recorded: ${d.recorded_streams.join(", ")}. ` : "Nothing is recorded as video. "}
        Your spoken answers are transcribed to text.</dd></div>
      <div><dt className="font-medium">Who can see it, and why</dt><dd className="text-muted-foreground">{d.access} {d.purpose}</dd></div>
      <div><dt className="font-medium">How long it is kept</dt><dd className="text-muted-foreground">
        Recordings are deleted automatically after {d.media_retention_days} days. Transcripts are kept for {d.transcript_retention_days} days.</dd></div>
      <div><dt className="font-medium">Service providers</dt><dd className="text-muted-foreground">
        {d.providers.length ? d.providers.map((p) => `${p.name} (${p.purpose})`).join("; ") : "No outside AI or speech providers are configured for this interview."}</dd></div>
      <div><dt className="font-medium">Stopping</dt><dd className="text-muted-foreground">
        You can decline now, or stop at any time by saying &ldquo;I want to end the interview&rdquo; or pressing Leave.
        {d.on_withdrawal === "delete" ? " If you stop, the recording made so far is deleted." : ` If you stop, the recording made so far is kept for ${d.media_retention_days} days.`}
        {" "}If you withdraw consent to recording, the recording is deleted and your answers are not evaluated.</dd></div>
      {d.monitoring && <div><dt className="font-medium">Monitoring</dt><dd className="text-muted-foreground">
        The page notes technical events such as leaving fullscreen or the camera stopping. They are not proof of anything, a person reviews them, and they never change your score.</dd></div>}
      <p className="text-xs text-muted-foreground">Policy version {d.policy_version}</p>
    </dl>
  );
}

function EndScreen({ title, body }: { title: string; body: string }) {
  return (
    <div className="min-h-screen flex items-center justify-center bg-background px-4">
      <div className="max-w-md text-center space-y-4">
        <CheckCircle2 className="mx-auto h-12 w-12 text-emerald-500" aria-hidden />
        <h1 className="text-2xl font-semibold">{title}</h1>
        <p className="text-muted-foreground">{body}</p>
        <p className="text-xs text-muted-foreground">You can close this tab.</p>
      </div>
    </div>
  );
}

export function InterviewRoom({ entry }: { entry: CandidateEntry }) {
  const cid = entry.candidate_id;
  const token = entry.session_token;
  const voice = useVoiceInterview(cid, token);
  const [rawStep, setStep] = useState<Step>(entry.consent_given ? "setup" : "welcome");
  // Consent given (spoken or by button) moves the candidate on to device setup.
  const step: Step = rawStep === "consent" && voice.consentGiven ? "setup" : rawStep;
  const [typing, setTyping] = useState(false);
  const [draft, setDraft] = useState("");
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const transcriptEnd = useRef<HTMLDivElement>(null);

  const { connect, loadHistory, sendSignals } = voice;
  const onSignals = useCallback((s: { camera: boolean; screen: boolean; fullscreen: boolean }) => sendSignals(s), [sendSignals]);
  const proctor = useProctoring({
    candidateId: cid, token, mode: entry.proctoring_mode, accommodated: !!entry.proctoring_accommodation,
    policy: entry.proctoring_policy, onSignals,
  });
  const ended = ["completed", "withdrawn", "declined"].includes(voice.phase);
  const recorder = useSessionRecorder({
    candidateId: cid, token, camera: proctor.camera, screen: proctor.screen,
    // Never before consent, and never after the interview ends or the candidate withdraws.
    active: step === "interview" && voice.consentGiven === true && !ended,
    interviewerAudio: voice.interviewerAudio, mic: voice.micStream, serverOffset: voice.serverOffset,
  });

  useEffect(() => {
    void loadHistory().catch(() => {});
    connect();
  }, [connect, loadHistory]);

  useEffect(() => (step === "interview" && !ended ? proctor.monitor() : undefined), [step, ended, proctor.monitor]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (ended) proctor.stop();
  }, [ended]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    transcriptEnd.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [voice.messages.length, voice.live]);

  useEffect(() => {
    if (step !== "interview" || ended || voice.phase === "paused") return;
    const t = setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [step, ended, voice.phase]);

  const begin = async () => {
    await voice.startMic();
    voice.startSession();
    setStep("consent");
  };

  const startInterview = async () => {
    if (!voice.micOn) await voice.startMic();
    voice.startInterview();
    setStep("interview");
  };

  const submitTyped = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft.trim()) return;
    voice.sendTextAnswer(draft);
    setDraft("");
  };

  const questions = useMemo(() => voice.messages.filter((m) => m.role === "interviewer" && m.kind === "question").length,
    [voice.messages]);
  const disclosure = voice.disclosure ?? entry.consent_disclosure ?? null;

  if (voice.connection === "replaced") {
    return <EndScreen title="Opened in another tab" body="This interview is now running in another tab or device. Close this one to avoid confusion." />;
  }
  if (voice.phase === "completed") {
    return <EndScreen title="Thank you" body="Your interview is complete. The hiring team will review it and contact you about next steps." />;
  }
  if (voice.phase === "declined") {
    return <EndScreen title="No problem" body="You chose not to take part, so the interview did not start and nothing was recorded. The hiring team has been told, so you don't need to do anything else." />;
  }
  if (voice.phase === "withdrawn") {
    return <EndScreen title="Interview ended"
      body={voice.termination === "consent_withdrawn"
        ? "You withdrew your consent. The interview has stopped, the recording has been deleted and your answers will not be evaluated."
        : "You ended the interview. The hiring team has been told. You don't need to do anything else."} />;
  }

  // ---- Welcome ----
  if (step === "welcome") {
    return (
      <div className="min-h-screen flex items-center justify-center bg-background px-4">
        <div className="max-w-lg w-full space-y-6">
          <div className="space-y-1">
            <p className="text-sm text-muted-foreground">{entry.company}</p>
            <h1 className="text-2xl font-semibold">{entry.title}</h1>
            <p className="text-muted-foreground">Hello {entry.candidate_name}. This is a spoken interview of about {entry.time_budget_minutes} minutes with an AI interviewer.</p>
          </div>
          <ul className="rounded-xl border bg-card p-5 space-y-2 text-sm text-muted-foreground">
            <li>The interviewer speaks, then listens. Just answer out loud; there are no buttons to press.</li>
            <li>You can ask it to repeat, explain a question, or give you a moment.</li>
            <li>Before anything is recorded, it explains what is captured and asks for your consent.</li>
            <li>You can stop at any time by saying so or pressing Leave.</li>
          </ul>
          <button onClick={begin} disabled={voice.connection !== "connected"}
            className="w-full h-11 rounded-lg bg-primary text-primary-foreground font-medium hover:bg-primary/90 disabled:opacity-50">
            {voice.connection === "connected" ? "Begin" : "Connecting…"}
          </button>
          <p className="text-xs text-muted-foreground">Your browser will ask to use the microphone so the interviewer can hear your reply. Nothing is recorded until you agree.</p>
          {voice.notice && <p className="text-sm text-amber-600">{voice.notice}</p>}
        </div>
      </div>
    );
  }

  // ---- Consent ----
  if (step === "consent") {
    return (
      <div className="min-h-screen bg-background px-4 py-10">
        <div className="max-w-2xl mx-auto space-y-6">
          <div className="flex items-center gap-4">
            <div className="scale-50 -m-8"><AiAvatar phase={voice.audioPlaying ? "speaking" : voice.phase === "hearing" ? "hearing" : "listening"} /></div>
            <div>
              <h1 className="text-xl font-semibold">Before we begin</h1>
              <p className="text-sm text-muted-foreground" role="status" aria-live="polite">
                {voice.audioPlaying ? "The interviewer is reading this aloud." : voice.micOn && !voice.muted
                  ? "Say yes to agree or no to decline, or ask a question." : "Use the buttons below to answer."}
              </p>
            </div>
          </div>
          <div className="rounded-xl border bg-card p-5">
            {disclosure ? <Disclosure d={disclosure} /> : <p className="text-sm text-muted-foreground animate-pulse">Loading…</p>}
          </div>
          <div className="rounded-lg bg-muted/60 p-3 text-xs text-muted-foreground flex gap-2">
            <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden />
            Nothing is being recorded yet. Your spoken reply to this question is transcribed only to note your decision. Silence is never taken as agreement.
          </div>
          {voice.messages.filter((m) => m.kind === "consent_question" || m.kind === "consent_unclear").slice(-1).map((m) => (
            <p key={m.id} className="text-sm rounded-lg border p-3">{m.content}</p>
          ))}
          <div className="flex flex-wrap gap-3">
            <button onClick={() => voice.consentDecision("granted")} className="h-11 px-5 rounded-lg bg-primary text-primary-foreground font-medium hover:bg-primary/90">I agree</button>
            <button onClick={() => voice.consentDecision("declined")} className="h-11 px-5 rounded-lg border font-medium hover:bg-muted">I do not agree</button>
            <button onClick={voice.replayQuestion} className="h-11 px-4 rounded-lg text-sm text-muted-foreground hover:bg-muted inline-flex items-center gap-2"><RotateCcw className="h-4 w-4" />Read it again</button>
          </div>
          <form onSubmit={submitTyped} className="flex gap-2">
            <label htmlFor="consent-q" className="sr-only">Ask a question about this</label>
            <input id="consent-q" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Or type a question or reply…"
              className="flex-1 h-10 rounded-lg border bg-background px-3 text-sm" />
            <button className="h-10 px-4 rounded-lg border text-sm hover:bg-muted">Send</button>
          </form>
          {voice.notice && <p className="text-sm text-amber-600">{voice.notice}</p>}
        </div>
      </div>
    );
  }

  // ---- Device setup ----
  if (step === "setup") {
    return (
      <div className="min-h-screen bg-background px-4 py-10">
        <div className="max-w-2xl mx-auto space-y-6">
          <h1 className="text-xl font-semibold">Get ready</h1>
          <div className="grid sm:grid-cols-2 gap-4">
            <div className="aspect-video rounded-xl bg-slate-900 overflow-hidden flex items-center justify-center">
              {proctor.camera ? <Video stream={proctor.camera} className="h-full w-full" /> :
                <span className="text-white/60 text-sm">{proctor.needsCamera ? "Camera off" : "Camera not needed"}</span>}
            </div>
            <div className="rounded-xl border bg-card p-4 space-y-3 text-sm">
              <div className="flex items-center justify-between"><span className="inline-flex items-center gap-2"><Mic className="h-4 w-4" />Microphone</span>
                <span className="inline-flex items-center gap-2 bg-slate-900 rounded px-2 py-1"><LevelMeter level={voice.level} active={voice.micOn} />
                  <span className="text-xs text-white/80">{voice.micOn ? "On" : "Off"}</span></span></div>
              {proctor.needsCamera && <div className="flex justify-between"><span className="inline-flex items-center gap-2"><VideoIcon className="h-4 w-4" />Camera</span><span className={proctor.camera ? "text-emerald-600" : "text-muted-foreground"}>{proctor.camera ? "Ready" : "Required"}</span></div>}
              {proctor.needsScreen && <div className="flex justify-between"><span className="inline-flex items-center gap-2"><MonitorUp className="h-4 w-4" />Screen share</span><span className={proctor.screen ? "text-emerald-600" : "text-muted-foreground"}>{proctor.screen ? (proctor.screenUnverified ? "Shared (surface not reported)" : "Ready") : "Required"}</span></div>}
              <p className="text-xs text-muted-foreground">Say something: the bars should move. {proctor.needsScreen && "Share your entire screen. Some browsers do not report what was shared; that is noted, not held against you."}</p>
            </div>
          </div>
          {proctor.setupError && <p className="text-sm text-destructive">{proctor.setupError}</p>}
          {voice.voiceProblem && <p className="text-sm text-amber-600">{voice.voiceProblem}</p>}
          <div className="flex flex-wrap gap-3">
            {!proctor.ready && <button onClick={proctor.setup} className="h-11 px-5 rounded-lg border font-medium hover:bg-muted">Turn on {[proctor.needsCamera && "camera", proctor.needsScreen && "screen share"].filter(Boolean).join(" and ")}</button>}
            {!voice.micOn && <button onClick={() => voice.startMic()} className="h-11 px-5 rounded-lg border font-medium hover:bg-muted">Turn on microphone</button>}
            <button onClick={startInterview} disabled={!proctor.ready}
              className="h-11 px-5 rounded-lg bg-primary text-primary-foreground font-medium hover:bg-primary/90 disabled:opacity-50">Start interview</button>
          </div>
          <p className="text-xs text-muted-foreground">Recording starts when you press Start interview{recorder.recording ? "" : ""}. A red REC badge shows whenever it is running.</p>
        </div>
      </div>
    );
  }

  // ---- Interview ----
  const mins = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const micActive = voice.micOn && !voice.muted;
  return (
    <div className="h-screen flex flex-col bg-slate-950 text-white">
      <header className="flex items-center justify-between px-4 py-3 border-b border-white/10">
        <div className="min-w-0">
          <p className="text-sm font-medium truncate">{entry.title}</p>
          <p className="text-xs text-white/50">{questions ? `Question ${questions}` : "Starting"} · {mins(elapsed)} of about {entry.time_budget_minutes}:00</p>
        </div>
        <div className="flex items-center gap-2">
          {recorder.recording && <span className="inline-flex items-center gap-1.5 rounded-full bg-red-600 px-2.5 py-1 text-xs font-semibold" aria-label="Recording"><Circle className="h-2 w-2 fill-current" />REC</span>}
          {recorder.failedChunks > 0 && <span className="text-xs text-amber-300">Some recording uploads failed</span>}
          <StatusPill ok={micActive} icon={micActive ? <Mic className="h-3 w-3" /> : <MicOff className="h-3 w-3" />} label={micActive ? "Mic on" : voice.muted ? "Muted" : "Mic off"} />
          {proctor.needsCamera && <StatusPill ok={!!proctor.camera} icon={proctor.camera ? <VideoIcon className="h-3 w-3" /> : <VideoOff className="h-3 w-3" />} label={proctor.camera ? "Camera" : "Camera off"} />}
          {proctor.needsScreen && <StatusPill ok={!!proctor.screen} icon={<MonitorUp className="h-3 w-3" />} label={proctor.screen ? "Sharing" : "Not sharing"} />}
          <span className={cls("text-xs", voice.connection === "connected" ? "text-white/40" : "text-amber-300")}>{voice.connection === "connected" ? "" : voice.connection === "reconnecting" ? "Reconnecting…" : voice.connection}</span>
        </div>
      </header>

      <div className="flex-1 min-h-0 grid lg:grid-cols-[1fr_380px]">
        <main className="relative flex flex-col items-center justify-center gap-6 p-6">
          <div className="relative w-full max-w-3xl aspect-video rounded-2xl bg-gradient-to-b from-slate-800 to-slate-900 flex flex-col items-center justify-center gap-6 overflow-hidden">
            <AiAvatar phase={voice.phase} />
            <p role="status" aria-live="polite" className="text-sm text-white/80 inline-flex items-center gap-2">
              {(voice.phase === "thinking" || voice.phase === "transcribing") && <Loader2 className="h-4 w-4 animate-spin" />}
              {voice.phase === "speaking" && <Volume2 className="h-4 w-4" />}
              {voice.phase === "listening" && !micActive ? "Your turn. Type your answer below." : PHASE_LABEL[voice.phase]}
            </p>
            {voice.live && <p className="max-w-xl px-4 text-center text-white/70 italic">&ldquo;{voice.live}&rdquo;</p>}
            <div className="absolute bottom-3 right-3 w-40 sm:w-52 aspect-video rounded-xl overflow-hidden bg-slate-700 ring-1 ring-white/20">
              {proctor.camera ? <Video stream={proctor.camera} className="h-full w-full" /> :
                <div className="h-full w-full flex items-center justify-center text-xs text-white/60">{entry.candidate_name}</div>}
              <div className="absolute bottom-1.5 left-1.5 rounded bg-black/50 px-1.5 py-0.5"><LevelMeter level={voice.level} active={micActive} /></div>
            </div>
          </div>

          {voice.phase === "paused" && (
            <div className="absolute inset-0 bg-slate-950/85 flex items-center justify-center p-6">
              <div className="max-w-sm text-center space-y-3">
                <Pause className="mx-auto h-10 w-10" aria-hidden />
                <h2 className="text-lg font-semibold">Interview paused</h2>
                <p className="text-sm text-white/70">{voice.missingSignals.length
                  ? `Turn your ${voice.missingSignals.join(" and ")} back on to continue. The clock is stopped.`
                  : "Take your time. Say \u201cI'm ready\u201d when you want to continue."}</p>
                {voice.missingSignals.length > 0 && <button onClick={proctor.restore} className="h-10 px-4 rounded-lg bg-white text-slate-900 text-sm font-medium">Turn back on</button>}
              </div>
            </div>
          )}

          {(voice.notice || proctor.lastEvent || voice.voiceProblem) && (
            <div className="text-sm text-amber-200 text-center max-w-xl space-y-1" role="alert">
              {voice.notice && <p>{voice.notice}</p>}
              {voice.voiceProblem && voice.voiceProblem !== voice.notice && <p>{voice.voiceProblem}</p>}
              {proctor.lastEvent && <p className="text-white/50 text-xs">Noted: {proctor.lastEvent}</p>}
            </div>
          )}

          <nav className="flex items-center gap-3" aria-label="Interview controls">
            <button onClick={() => (voice.micOn ? voice.setMute(!voice.muted) : voice.startMic())} aria-pressed={voice.muted}
              className={cls("h-12 w-12 rounded-full flex items-center justify-center", micActive ? "bg-white/10 hover:bg-white/20" : "bg-red-600 hover:bg-red-500")}
              aria-label={micActive ? "Mute microphone" : "Turn microphone on"} title={micActive ? "Mute" : "Unmute"}>
              {micActive ? <Mic className="h-5 w-5" /> : <MicOff className="h-5 w-5" />}
            </button>
            <button onClick={voice.replayQuestion} className="h-12 w-12 rounded-full bg-white/10 hover:bg-white/20 flex items-center justify-center" aria-label="Hear the question again" title="Hear again">
              <RotateCcw className="h-5 w-5" />
            </button>
            <button onClick={() => setTyping((t) => !t)} aria-pressed={typing} className={cls("h-12 w-12 rounded-full flex items-center justify-center", typing ? "bg-white text-slate-900" : "bg-white/10 hover:bg-white/20")} aria-label="Type an answer" title="Type">
              <Keyboard className="h-5 w-5" />
            </button>
            <button onClick={() => setConfirmLeave(true)} className="h-12 px-5 rounded-full bg-red-600 hover:bg-red-500 inline-flex items-center gap-2 font-medium">
              <LogOut className="h-4 w-4" />Leave
            </button>
          </nav>

          {(typing || !voice.micOn || voice.voiceProblem) && (
            <form onSubmit={submitTyped} className="w-full max-w-2xl flex gap-2">
              <label htmlFor="typed" className="sr-only">Your answer</label>
              <textarea id="typed" value={draft} onChange={(e) => setDraft(e.target.value)} rows={2}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) submitTyped(e); }}
                placeholder="Type your answer and press Enter" className="flex-1 rounded-lg bg-white/10 border border-white/20 px-3 py-2 text-sm placeholder:text-white/40 resize-none" />
              <button className="px-4 rounded-lg bg-white text-slate-900 text-sm font-medium disabled:opacity-50" disabled={!draft.trim() || voice.hasPendingTurn()}>Send</button>
            </form>
          )}
        </main>

        <aside className="hidden lg:flex flex-col min-h-0 border-l border-white/10">
          <h2 className="px-4 py-3 text-sm font-medium border-b border-white/10">Transcript</h2>
          <ol className="flex-1 overflow-y-auto p-4 space-y-3 text-sm" aria-live="polite">
            {voice.messages.filter((m) => !m.kind?.startsWith("consent")).map((m) => (
              <li key={m.id} className={cls("rounded-lg px-3 py-2", m.role === "interviewer" ? "bg-white/5" : "bg-sky-500/15 ml-6", m.pending && "opacity-60")}>
                <p className="text-[11px] uppercase tracking-wide text-white/40 mb-0.5">{m.role === "interviewer" ? "Interviewer (AI)" : "You"}</p>
                <p className="text-white/90 whitespace-pre-wrap">{m.content}</p>
              </li>
            ))}
            {voice.live && <li className="rounded-lg px-3 py-2 bg-sky-500/10 ml-6 italic text-white/60">{voice.live}</li>}
            <div ref={transcriptEnd} />
          </ol>
          <p className="px-4 py-3 text-xs text-white/40 border-t border-white/10">If something you said was transcribed wrongly, just say or type the correction, for example &ldquo;Correction: I meant Postgres.&rdquo;</p>
        </aside>
      </div>

      {confirmLeave && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-labelledby="leave-title">
          <div className="max-w-md w-full rounded-2xl bg-white text-slate-900 p-6 space-y-4">
            <h2 id="leave-title" className="text-lg font-semibold">End the interview?</h2>
            <p className="text-sm text-slate-600">The interview stops now and can&apos;t be restarted from this link. The hiring team will be told.</p>
            <div className="flex flex-col gap-2">
              <button autoFocus onClick={() => setConfirmLeave(false)} className="h-10 rounded-lg bg-slate-900 text-white text-sm font-medium">Keep going</button>
              <button onClick={() => { setConfirmLeave(false); voice.withdraw("candidate_requested_exit"); }} className="h-10 rounded-lg border text-sm font-medium hover:bg-slate-50">End interview</button>
              <button onClick={() => { setConfirmLeave(false); voice.withdraw("consent_withdrawn"); }} className="h-10 rounded-lg text-sm text-red-600 hover:bg-red-50">End and withdraw consent (delete my recording)</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
