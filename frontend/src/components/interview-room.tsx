"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, type CandidateEntry } from "@/lib/api";
import { useVoiceInterview } from "@/hooks/useVoiceInterview";
import { useProctoring } from "@/hooks/useProctoring";

type Step = "consent" | "setup" | "interview";

const BAR_HEIGHTS = [10, 18, 24, 16, 12];

function Avatar({ speaking, thinking }: { speaking: boolean; thinking: boolean }) {
  return (
    <div className="flex flex-col items-center gap-3">
      <div className={`relative h-20 w-20 rounded-full flex items-center justify-center transition-colors duration-500 ${
        speaking ? "bg-blue-500 shadow-lg shadow-blue-500/30" : thinking ? "bg-purple-500 shadow-lg shadow-purple-500/30" : "bg-primary"
      }`}>
        {speaking && <span className="absolute inset-0 rounded-full bg-blue-500/30 animate-ping" />}
        {thinking ? (
          <div className="flex gap-1">
            {[0, 150, 300].map((d) => <span key={d} className="h-2 w-2 rounded-full bg-white animate-bounce" style={{ animationDelay: `${d}ms` }} />)}
          </div>
        ) : speaking ? (
          <div className="flex items-end gap-0.5 h-6">
            {BAR_HEIGHTS.map((h, i) => (
              <span key={i} className="w-1 rounded-full bg-white animate-pulse" style={{ height: h, animationDelay: `${i * 100}ms` }} />
            ))}
          </div>
        ) : (
          <span className="text-primary-foreground font-bold text-xl">AI</span>
        )}
      </div>
      <span className="text-xs text-muted-foreground">{thinking ? "Thinking…" : speaking ? "Speaking" : "Waiting for your answer"}</span>
    </div>
  );
}

function Video({ stream, className }: { stream: MediaStream | null; className?: string }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.srcObject = stream;
  }, [stream]);
  if (!stream) return null;
  return <video ref={ref} autoPlay playsInline muted className={`object-cover -scale-x-100 ${className || ""}`} />;
}

function Check({ ok, label, hint }: { ok: boolean; label: string; hint: string }) {
  return (
    <div className="flex items-center gap-3">
      <span className={`h-5 w-5 rounded-full flex items-center justify-center text-xs ${ok ? "bg-green-500 text-white" : "bg-muted"}`}>{ok ? "✓" : ""}</span>
      <span className="text-sm font-medium flex-1">{label}</span>
      <span className={`text-xs ${ok ? "text-green-500" : "text-muted-foreground"}`}>{ok ? "Ready" : hint}</span>
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return <div className="flex min-h-screen items-center justify-center bg-background px-4"><div className="max-w-lg w-full space-y-6">{children}</div></div>;
}

export function InterviewRoom({ entry }: { entry: CandidateEntry }) {
  const [step, setStep] = useState<Step>("consent");
  const [consentError, setConsentError] = useState<string | null>(null);
  const [textMode, setTextMode] = useState(false);
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  const accommodated = !!entry.proctoring_accommodation;
  const voice = useVoiceInterview(entry.candidate_id, entry.session_token);
  const { sendSignals } = voice;
  const onSignals = useCallback((s: { camera: boolean; screen: boolean; fullscreen: boolean }) => sendSignals(s), [sendSignals]);
  const proctor = useProctoring({
    candidateId: entry.candidate_id, token: entry.session_token, mode: entry.proctoring_mode, accommodated, onSignals,
  });
  const { monitor, stop } = proctor;

  const inInterview = step === "interview";
  const completed = voice.phase === "completed";

  useEffect(() => (inInterview && !completed ? monitor() : undefined), [inInterview, completed, monitor]);
  useEffect(() => {
    if (completed) stop();
  }, [completed, stop]);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [voice.messages]);

  const consent = async () => {
    try {
      await api.giveConsent(entry.candidate_id, entry.session_token);
      setStep(proctor.needsCamera || proctor.needsScreen ? "setup" : "interview");
      if (!(proctor.needsCamera || proctor.needsScreen)) {
        await voice.loadHistory();
        voice.connect();
      }
    } catch (e) {
      setConsentError(e instanceof Error ? e.message : "Could not record consent");
    }
  };

  const begin = async () => {
    setStep("interview");
    await voice.loadHistory();
    voice.connect();
  };

  if (step === "consent") {
    return (
      <Centered>
        <div className="text-center">
          <h1 className="text-2xl font-bold">{entry.title}</h1>
          <p className="text-muted-foreground mt-1">{entry.role}{entry.company ? ` at ${entry.company}` : ""} · about {entry.time_budget_minutes} minutes</p>
          <p className="mt-3">Hi <strong>{entry.candidate_name}</strong>.</p>
        </div>
        <div className="rounded-lg border bg-card p-5 space-y-3 text-sm">
          <h2 className="font-semibold">Before you start</h2>
          <ul className="space-y-2 text-muted-foreground list-disc pl-5">
            <li>An <strong className="text-foreground">AI interviewer</strong> asks the questions. Your answers are transcribed and stored.</li>
            <li>An AI evaluation is produced from the transcript; <strong className="text-foreground">a person on the hiring team makes every decision</strong>.</li>
            {proctor.needsCamera && <li>Your camera must stay on. The video is shown only to you and is <strong className="text-foreground">not recorded or uploaded</strong>.</li>}
            {proctor.needsScreen && <li>You will share your entire screen. It is <strong className="text-foreground">not recorded</strong>; only whether sharing is active is checked.</li>}
            {entry.proctoring_mode !== "off" && <li>Switching tabs, leaving fullscreen, and copy/paste are <strong className="text-foreground">detected and logged</strong> for the hiring team. They are not blocked.</li>}
            {(proctor.needsCamera || proctor.needsScreen) && <li>If a required device stops, the interview pauses until you turn it back on. Nothing is lost.</li>}
            {accommodated && <li>An accommodation is on for you: camera and screen sharing are not required.</li>}
          </ul>
          <p className="text-xs text-muted-foreground">Need an accommodation? Contact the recruiter who invited you before starting.</p>
        </div>
        {consentError && <p className="text-sm text-destructive text-center">{consentError}</p>}
        <button onClick={consent} className="w-full h-11 rounded-md bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90">
          I understand and consent
        </button>
      </Centered>
    );
  }

  if (step === "setup") {
    return (
      <Centered>
        <div className="text-center">
          <h2 className="text-xl font-bold">Device check</h2>
          <p className="text-sm text-muted-foreground mt-1">Turn on what this interview requires.</p>
        </div>
        <div className="rounded-lg border bg-card p-5 space-y-4">
          {proctor.needsCamera && <Check ok={!!proctor.camera} label="Camera" hint="Required" />}
          {proctor.needsScreen && <Check ok={!!proctor.screen} label="Entire screen share" hint="Required" />}
          <Check ok={proctor.fullscreen || !!document.fullscreenElement} label="Fullscreen" hint="Recommended" />
          {proctor.screenUnverified && (
            <p className="text-xs text-amber-500">Your browser does not report whether the whole screen is shared. Please make sure you selected the entire screen.</p>
          )}
          <Video stream={proctor.camera} className="rounded-lg w-full max-w-[280px] mx-auto aspect-video bg-black" />
          {proctor.setupError && <p className="text-sm text-destructive">{proctor.setupError}</p>}
        </div>
        {!proctor.ready ? (
          <button onClick={proctor.setup} className="w-full h-11 rounded-md bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90">
            {proctor.setupError ? "Try again" : "Turn on devices"}
          </button>
        ) : (
          <button onClick={begin} className="w-full h-11 rounded-md bg-green-600 text-white text-sm font-medium hover:bg-green-700">
            Start interview
          </button>
        )}
      </Centered>
    );
  }

  if (voice.connection === "replaced") {
    return <Centered><p className="text-center">This interview was opened in another window. Continue there, or refresh to continue here.</p></Centered>;
  }

  if (completed) {
    return (
      <Centered>
        <div className="text-center space-y-3">
          <div className="h-14 w-14 rounded-full bg-green-500/10 text-green-500 flex items-center justify-center mx-auto text-2xl">✓</div>
          <h2 className="text-xl font-bold">Interview complete</h2>
          <p className="text-muted-foreground">Thank you, {entry.candidate_name}. The hiring team will review your interview and contact you about next steps.</p>
        </div>
      </Centered>
    );
  }

  const useText = textMode || !voice.voice.stt;
  const busy = voice.phase === "processing" || voice.phase === "paused" || voice.connection !== "connected";
  const lastQuestion = [...voice.messages].reverse().find((m) => m.role === "interviewer");

  const submitText = () => {
    if (!draft.trim() || busy) return;
    voice.sendTextAnswer(draft.trim());
    setDraft("");
  };

  return (
    <div className="flex flex-col h-screen bg-background">
      {voice.phase === "paused" && (
        <div className="bg-amber-500 text-black px-6 py-3 flex items-center justify-between text-sm">
          <span>Interview paused: {voice.missingSignals.length ? `${voice.missingSignals.join(" and ")} must be on to continue.` : "reconnecting…"}</span>
          {voice.missingSignals.length > 0 && <button onClick={proctor.restore} className="rounded bg-black/80 text-white px-3 py-1">Turn back on</button>}
        </div>
      )}
      {(voice.notice || proctor.lastEvent) && (
        <div className="bg-muted px-6 py-2 text-center text-sm">{voice.notice || `Logged: ${proctor.lastEvent}`}</div>
      )}
      <header className="border-b px-6 py-3 flex items-center justify-between">
        <span className="font-medium text-sm">{entry.title}</span>
        <div className="flex items-center gap-3 text-xs">
          {voice.connection !== "connected" && <span className="text-amber-500">{voice.connection === "reconnecting" ? "Reconnecting…" : "Connecting…"}</span>}
          {proctor.eventCount > 0 && <span className="text-muted-foreground">{proctor.eventCount} event{proctor.eventCount === 1 ? "" : "s"} logged</span>}
          {voice.voice.stt && (
            <button onClick={() => setTextMode(!textMode)} className="px-2 py-1 rounded hover:bg-muted">{textMode ? "Use voice" : "Use text"}</button>
          )}
          <button
            onClick={() => window.confirm("End the interview now? You cannot resume afterwards.") && voice.endInterview()}
            className="px-2 py-1 rounded text-destructive hover:bg-destructive/10"
          >End interview</button>
        </div>
      </header>

      <div className="flex-1 flex overflow-hidden">
        <aside className="w-72 shrink-0 border-r flex flex-col items-center p-6 gap-6">
          <Avatar speaking={voice.audioPlaying} thinking={voice.phase === "processing"} />
          <p className="text-sm text-center leading-relaxed line-clamp-[8]">{lastQuestion?.content || "Connecting to your interviewer…"}</p>
          <div className="mt-auto relative">
            <Video stream={proctor.camera} className="rounded-xl w-44 h-32 bg-black" />
            {proctor.camera && <span className="absolute top-2 left-2 text-[10px] bg-black/60 text-white rounded px-1.5">Camera on · not recorded</span>}
          </div>
        </aside>

        <main className="flex-1 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3">
            {voice.messages.map((m, i) => (
              <div key={i} className={`flex ${m.role === "candidate" ? "justify-end" : "justify-start"}`}>
                <div className={`max-w-[80%] rounded-2xl px-4 py-2.5 text-sm ${m.role === "candidate" ? "bg-primary text-primary-foreground" : "bg-muted"}`}>
                  {m.content}
                </div>
              </div>
            ))}
            <div ref={endRef} />
          </div>
          <div className="border-t px-6 py-4">
            {useText ? (
              <div className="flex gap-2">
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submitText(); } }}
                  rows={2}
                  maxLength={8000}
                  placeholder={busy ? "Please wait…" : "Type your answer (Enter to send, Shift+Enter for a new line)"}
                  className="flex-1 resize-none rounded-lg border bg-background px-4 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
                <button onClick={submitText} disabled={busy || !draft.trim()} className="px-5 rounded-lg bg-primary text-primary-foreground text-sm disabled:opacity-50">Send</button>
              </div>
            ) : (
              <div className="flex items-center justify-center gap-4">
                <button
                  onClick={voice.isRecording ? voice.stopRecording : voice.startRecording}
                  disabled={busy && !voice.isRecording}
                  className={`h-14 w-14 rounded-full text-white text-xs font-medium disabled:opacity-50 ${voice.isRecording ? "bg-destructive animate-pulse" : "bg-primary"}`}
                >{voice.isRecording ? "Stop" : "Speak"}</button>
                <span className="text-xs text-muted-foreground">{voice.isRecording ? "Recording… click Stop when you finish." : "Click Speak and answer out loud."}</span>
              </div>
            )}
            {!voice.voice.stt && <p className="text-[11px] text-muted-foreground mt-2">Voice answers are not available on this server, so answers are typed. Questions are read aloud by your browser.</p>}
          </div>
        </main>
      </div>
    </div>
  );
}
