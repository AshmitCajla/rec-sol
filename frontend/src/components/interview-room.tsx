"use client";

import { useSessionRecorder } from "@/hooks/useSessionRecorder";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type CandidateEntry } from "@/lib/api";
import { useVoiceInterview } from "@/hooks/useVoiceInterview";
import { useProctoring } from "@/hooks/useProctoring";

type Step = "consent" | "setup" | "interview";
type Activity = "connecting" | "paused" | "recording" | "transcribing" | "thinking" | "speaking" | "waiting";

// Listening -> Transcribing -> Thinking -> Speaking -> Waiting, as the candidate sees it.
const ACTIVITY_LABEL: Record<Activity, string> = {
  connecting: "Connecting…",
  paused: "Paused",
  recording: "Listening to you",
  transcribing: "Transcribing your answer…",
  thinking: "Thinking…",
  speaking: "Speaking",
  waiting: "Waiting for your answer",
};

const BAR_HEIGHTS = [10, 18, 24, 16, 12];

function Avatar({ activity }: { activity: Activity }) {
  const speaking = activity === "speaking";
  const thinking = activity === "thinking" || activity === "transcribing";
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
      <span role="status" aria-live="polite" className={`text-xs font-medium ${activity === "recording" ? "text-destructive" : "text-muted-foreground"}`}>
        {activity === "recording" && <span className="inline-block h-2 w-2 rounded-full bg-destructive mr-1.5 animate-pulse" />}
        {ACTIVITY_LABEL[activity]}
      </span>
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

// Speaker and microphone check before the interview. The microphone is optional: text answers always work.
function SoundCheck() {
  const [speaker, setSpeaker] = useState<"untested" | "playing" | "done">("untested");
  const [mic, setMic] = useState<"untested" | "testing" | "ok" | "silent" | "blocked" | "missing">("untested");
  const [level, setLevel] = useState(0);

  const testSpeaker = () => {
    if (!window.speechSynthesis) return setSpeaker("done");
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance("This is a sound check. If you can hear this, your speakers are working.");
    u.onend = () => setSpeaker("done");
    u.onerror = () => setSpeaker("done");
    setSpeaker("playing");
    window.speechSynthesis.speak(u);
  };

  const testMic = async () => {
    setMic("testing");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      return setMic(e instanceof DOMException && e.name === "NotFoundError" ? "missing" : "blocked");
    }
    const ctx = new AudioContext();
    const analyser = ctx.createAnalyser();
    ctx.createMediaStreamSource(stream).connect(analyser);
    const buf = new Uint8Array(analyser.fftSize);
    let peak = 0;
    const started = performance.now();
    const tick = () => {
      analyser.getByteTimeDomainData(buf);
      const v = buf.reduce((m, x) => Math.max(m, Math.abs(x - 128)), 0) / 128;
      peak = Math.max(peak, v);
      setLevel(v);
      if (performance.now() - started < 3000) return void requestAnimationFrame(tick);
      stream.getTracks().forEach((t) => t.stop());
      void ctx.close();
      setLevel(0);
      setMic(peak > 0.05 ? "ok" : "silent");
    };
    requestAnimationFrame(tick);
  };

  const micText = {
    untested: "Optional", testing: "Say something…", ok: "Working", silent: "We heard nothing. Check your input device.",
    blocked: "Blocked. Allow the microphone in site settings, or answer in text.", missing: "No microphone found. You can answer in text.",
  }[mic];

  return (
    <div className="rounded-lg border bg-card p-5 space-y-3 text-sm">
      <h2 className="font-semibold">Sound check</h2>
      <div className="flex items-center gap-3">
        <button onClick={testSpeaker} disabled={speaker === "playing"} className="h-8 px-3 rounded-md border text-xs hover:bg-muted disabled:opacity-50">
          {speaker === "playing" ? "Playing…" : "Test speakers"}
        </button>
        <span className="text-xs text-muted-foreground">{speaker === "done" ? "Did you hear it? If not, check your volume. Questions are also shown as text." : "Questions are spoken and shown as text."}</span>
      </div>
      <div className="flex items-center gap-3">
        <button onClick={testMic} disabled={mic === "testing"} className="h-8 px-3 rounded-md border text-xs hover:bg-muted disabled:opacity-50">Test microphone</button>
        {mic === "testing" ? (
          <div className="h-2 flex-1 rounded bg-muted overflow-hidden" aria-label="Microphone level">
            <div className="h-full bg-green-500 transition-[width]" style={{ width: `${Math.min(100, level * 250)}%` }} />
          </div>
        ) : (
          <span className={`text-xs ${mic === "ok" ? "text-green-500" : mic === "untested" ? "text-muted-foreground" : "text-amber-500"}`}>{micText}</span>
        )}
      </div>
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
  const policy = entry.proctoring_policy;
  const voice = useVoiceInterview(entry.candidate_id, entry.session_token);
  const { sendSignals } = voice;
  const onSignals = useCallback((s: { camera: boolean; screen: boolean; fullscreen: boolean }) => sendSignals(s), [sendSignals]);
  const proctor = useProctoring({
    candidateId: entry.candidate_id, token: entry.session_token, mode: entry.proctoring_mode, accommodated,
    policy: entry.proctoring_policy, onSignals,
  });
  const { monitor, stop } = proctor;
  const recorder = useSessionRecorder({
    candidateId: entry.candidate_id, token: entry.session_token,
    active: step === "interview" && voice.phase !== "completed" && !!policy?.recorded?.length,
    camera: proctor.camera, screen: proctor.screen, interviewerAudio: voice.interviewerAudio,
  });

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
      setStep("setup");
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
            {!!policy?.recorded?.length && <li>The interview is <strong className="text-foreground">recorded</strong>{proctor.needsCamera ? " (camera and audio" + (proctor.needsScreen ? ", plus your shared screen)" : ")") : " (audio)"} for the hiring team to review.</li>}
            <li>An AI evaluation is produced from the transcript; <strong className="text-foreground">a person on the hiring team makes every decision</strong>.</li>
            {proctor.needsCamera && <li>Your camera must be on{policy?.required.includes("camera") ? " and stay on" : ""}.</li>}
            {proctor.needsScreen && <li>You will share your entire screen.</li>}
            {policy && policy.monitored.length > 0 && (
              <li>
                This page notes when it is hidden, loses focus or leaves fullscreen{policy.required.length ? ", and when a required device stops" : ""}.
                {" "}{policy.blocks_copy_paste_in_page ? "Copy and paste are blocked inside this page and attempts are logged." : "Copy and paste are allowed and logged."}
                {" "}These are <strong className="text-foreground">signals for a person to review, not proof of anything</strong>, and they do not affect your score.
              </li>
            )}
            {policy?.pauses_on_signal_loss && <li>If a required device stops, the interview pauses until you turn it back on. Nothing is lost, and paused time does not count against you (up to 10 minutes in total).</li>}
            {accommodated && <li>An accommodation is on for you: camera and screen sharing are not required.</li>}
          </ul>
          {policy && (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer text-foreground">What is sent, what is recorded, and what cannot be detected</summary>
              <div className="mt-2 space-y-2">
                <p className="font-medium text-foreground">Sent to the hiring team&apos;s system</p>
                <ul className="list-disc pl-5 space-y-0.5">{policy.transmitted.map((t) => <li key={t}>{t}</li>)}</ul>
                {!!policy.recorded?.length && <>
                  <p className="font-medium text-foreground">Recorded</p>
                  <ul className="list-disc pl-5 space-y-0.5">{policy.recorded.map((t) => <li key={t}>{t}</li>)}</ul>
                </>}
                {policy.not_recorded.length > 0 && <p className="font-medium text-foreground">Not recorded</p>}
                <ul className="list-disc pl-5 space-y-0.5">{policy.not_recorded.map((t) => <li key={t}>{t}</li>)}</ul>
                {policy.monitored.length > 0 && <>
                  <p className="font-medium text-foreground">What a browser cannot see or block</p>
                  <ul className="list-disc pl-5 space-y-0.5">{policy.cannot_detect.map((t) => <li key={t}>{t}</li>)}</ul>
                </>}
              </div>
            </details>
          )}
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
          <p className="text-sm text-muted-foreground mt-1">{proctor.needsCamera || proctor.needsScreen ? "Turn on what this interview requires." : "Check your sound, then start."}</p>
        </div>
        <SoundCheck />
        {(proctor.needsCamera || proctor.needsScreen) && <div className="rounded-lg border bg-card p-5 space-y-4">
          {proctor.needsCamera && <Check ok={!!proctor.camera} label="Camera" hint="Required" />}
          {proctor.needsScreen && <Check ok={!!proctor.screen} label="Entire screen share" hint="Required" />}
          <Check ok={proctor.fullscreen || !!document.fullscreenElement} label="Fullscreen" hint="Recommended" />
          {proctor.screenUnverified && (
            <p className="text-xs text-amber-500">Your browser does not report whether the whole screen is shared. Please make sure you selected the entire screen.</p>
          )}
          <Video stream={proctor.camera} className="rounded-lg w-full max-w-[280px] mx-auto aspect-video bg-black" />
          {proctor.setupError && <p className="text-sm text-destructive">{proctor.setupError}</p>}
        </div>}
        {!proctor.ready && (proctor.needsCamera || proctor.needsScreen) ? (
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

  const useText = textMode || !voice.voice.stt || !!voice.voiceProblem;
  const working = voice.phase === "transcribing" || voice.phase === "thinking";
  const busy = working || voice.phase === "paused" || voice.connection !== "connected";
  const activity: Activity = voice.connection !== "connected" ? "connecting"
    : voice.phase === "paused" ? "paused"
    : voice.isRecording ? "recording"
    : voice.phase === "transcribing" ? "transcribing"
    : voice.phase === "thinking" ? "thinking"
    : voice.audioPlaying ? "speaking" : "waiting";
  const lastQuestion = [...voice.messages].reverse().find((m) => m.role === "interviewer");

  const submitText = () => {
    if (!draft.trim() || busy) return;
    voice.sendTextAnswer(draft.trim());
    setDraft("");
  };

  return (
    <div className="flex flex-col h-screen bg-background">
      {voice.phase === "paused" && (
        <div role="alert" className="bg-amber-500 text-black px-6 py-3 flex items-center justify-between gap-4 text-sm">
          <span>
            <strong>Interview paused.</strong>{" "}
            {voice.missingSignals.length
              ? `Your ${voice.missingSignals.map((m) => (m === "screen" ? "screen share" : m)).join(" and ")} stopped, and this interview requires it. Turn it back on to continue.`
              : "Reconnecting…"}
            {" "}Your answers are saved, the clock is stopped, and this is not treated as misconduct.
          </span>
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
          {recorder.recording && <span className="inline-flex items-center gap-1.5 text-red-400"><span className="h-2 w-2 rounded-full bg-red-500 animate-pulse" />Recording</span>}
          {proctor.eventCount > 0 && <span className="text-muted-foreground">{proctor.eventCount} event{proctor.eventCount === 1 ? "" : "s"} logged</span>}
          {voice.voice.stt && (
            <button
              onClick={() => { if (useText) { setTextMode(false); voice.clearVoiceProblem(); } else setTextMode(true); }}
              disabled={voice.isRecording || working}
              className="px-2 py-1 rounded hover:bg-muted disabled:opacity-50"
            >{useText ? "Use voice" : "Use text"}</button>
          )}
          <button
            onClick={() => window.confirm("End the interview now? You cannot resume afterwards.") && voice.endInterview()}
            className="px-2 py-1 rounded text-destructive hover:bg-destructive/10"
          >End interview</button>
        </div>
      </header>

      <div className="flex-1 flex overflow-hidden">
        <aside className="w-72 shrink-0 border-r flex flex-col items-center p-6 gap-6">
          <Avatar activity={activity} />
          <p className="text-sm text-center leading-relaxed line-clamp-[8]">{lastQuestion?.content || "Connecting to your interviewer…"}</p>
          {lastQuestion && (
            <div className="flex gap-2">
              {voice.audioPlaying ? (
                <button onClick={voice.stopSpeaking} className="h-8 px-3 rounded-md border text-xs hover:bg-muted">Stop audio</button>
              ) : (
                <button onClick={voice.replayQuestion} disabled={voice.isRecording || working} className="h-8 px-3 rounded-md border text-xs hover:bg-muted disabled:opacity-50">Repeat question</button>
              )}
            </div>
          )}
          <div className="mt-auto relative">
            <Video stream={proctor.camera} className="rounded-xl w-44 h-32 bg-black" />
            {proctor.camera && <span className="absolute top-2 left-2 text-[10px] bg-black/60 text-white rounded px-1.5">Camera on · not recorded</span>}
          </div>
        </aside>

        <main className="flex-1 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3" aria-live="polite" aria-label="Interview transcript">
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
                  aria-pressed={voice.isRecording}
                  className={`h-14 w-14 rounded-full text-white text-xs font-medium disabled:opacity-50 ${voice.isRecording ? "bg-destructive animate-pulse" : "bg-primary"}`}
                >{voice.isRecording ? "Stop" : "Speak"}</button>
                <span className="text-xs text-muted-foreground">
                  {voice.isRecording ? "Recording. Click Stop when you finish."
                    : working ? ACTIVITY_LABEL[activity]
                    : voice.audioPlaying ? "You can click Speak to interrupt and answer."
                    : "Click Speak and answer out loud."}
                </span>
              </div>
            )}
            {voice.voiceProblem && voice.voice.stt && <p className="text-[11px] text-amber-600 mt-2">Voice input stopped working, so you can type your answer. Your interview is saved. Click “Use voice” to try again.</p>}
            {!voice.voice.stt && <p className="text-[11px] text-muted-foreground mt-2">Voice answers are not available on this server, so answers are typed. Questions are read aloud by your browser.</p>}
          </div>
        </main>
      </div>
    </div>
  );
}
