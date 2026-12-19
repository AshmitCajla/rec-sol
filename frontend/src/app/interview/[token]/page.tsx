"use client";

import { useState, useEffect, useRef, Suspense } from "react";
import { useParams } from "next/navigation";
import { api } from "@/lib/api";
import { useVoiceInterview } from "@/hooks/useVoiceInterview";
import { useProctoring } from "@/hooks/useProctoring";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface InterviewInfo {
  id: string;
  title: string;
  role: string;
  company: string;
  time_budget_minutes: number;
}

type Phase = "loading" | "info" | "consent" | "proctoring_setup" | "registering" | "interview" | "completed" | "error";

function AIAvatar({ state, audioPlaying }: { state: string; audioPlaying: boolean }) {
  const isSpeaking = state === "listening" || audioPlaying;
  const isThinking = state === "processing";
  const isIdle = !isSpeaking && !isThinking;

  return (
    <div className="relative flex items-center justify-center">
      {/* Outer glow rings */}
      <div className={`absolute inset-0 rounded-full transition-all duration-1000 ${
        isSpeaking
          ? "bg-blue-500/20 animate-ping"
          : isThinking
            ? "bg-purple-500/20 animate-pulse"
            : "bg-primary/10"
      }`} style={{ width: 120, height: 120, margin: "auto" }} />

      <div className={`absolute rounded-full transition-all duration-700 ${
        isSpeaking
          ? "bg-blue-500/15 scale-110"
          : isThinking
            ? "bg-purple-500/15 scale-105 animate-pulse"
            : "bg-primary/5 scale-100"
      }`} style={{ width: 100, height: 100 }} />

      {/* Core avatar */}
      <div className={`relative z-10 rounded-full flex items-center justify-center transition-all duration-500 ${
        isSpeaking
          ? "bg-gradient-to-br from-blue-500 to-cyan-400 shadow-lg shadow-blue-500/30"
          : isThinking
            ? "bg-gradient-to-br from-purple-500 to-pink-400 shadow-lg shadow-purple-500/30"
            : "bg-gradient-to-br from-primary to-primary/80 shadow-lg shadow-primary/20"
      }`} style={{ width: 72, height: 72 }}>
        {isThinking ? (
          <div className="flex gap-1">
            <div className="h-2 w-2 rounded-full bg-white animate-bounce" style={{ animationDelay: "0ms" }} />
            <div className="h-2 w-2 rounded-full bg-white animate-bounce" style={{ animationDelay: "150ms" }} />
            <div className="h-2 w-2 rounded-full bg-white animate-bounce" style={{ animationDelay: "300ms" }} />
          </div>
        ) : isSpeaking ? (
          <div className="flex items-end gap-0.5" style={{ height: 24 }}>
            {[0, 1, 2, 3, 4].map((i) => (
              <div
                key={i}
                className="w-1 bg-white rounded-full animate-pulse"
                style={{
                  height: `${8 + Math.random() * 16}px`,
                  animationDelay: `${i * 100}ms`,
                  animationDuration: `${400 + i * 100}ms`,
                }}
              />
            ))}
          </div>
        ) : (
          <svg className="h-8 w-8 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5}
              d="M9.813 15.904L9 18.75l-.813-2.846a4.5 4.5 0 00-3.09-3.09L2.25 12l2.846-.813a4.5 4.5 0 003.09-3.09L9 5.25l.813 2.846a4.5 4.5 0 003.09 3.09L15.75 12l-2.846.813a4.5 4.5 0 00-3.09 3.09zM18.259 8.715L18 9.75l-.259-1.035a3.375 3.375 0 00-2.455-2.456L14.25 6l1.036-.259a3.375 3.375 0 002.455-2.456L18 2.25l.259 1.035a3.375 3.375 0 002.455 2.456L21.75 6l-1.036.259a3.375 3.375 0 00-2.455 2.456z" />
          </svg>
        )}
      </div>

      {/* Status label */}
      <div className={`absolute -bottom-6 left-1/2 -translate-x-1/2 text-[10px] font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${
        isSpeaking
          ? "bg-blue-500/10 text-blue-400"
          : isThinking
            ? "bg-purple-500/10 text-purple-400"
            : "bg-muted text-muted-foreground"
      }`}>
        {isThinking ? "Thinking..." : isSpeaking ? "Speaking" : isIdle ? "Listening" : "AI Interviewer"}
      </div>
    </div>
  );
}

function CameraFeed({ stream }: { stream: MediaStream | null }) {
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (videoRef.current && stream) {
      videoRef.current.srcObject = stream;
    }
  }, [stream]);

  if (!stream) return null;

  return (
    <div className="relative rounded-xl overflow-hidden bg-black shadow-xl border border-border/30" style={{ width: 180, height: 135 }}>
      <video
        ref={videoRef}
        autoPlay
        playsInline
        muted
        className="w-full h-full object-cover transform -scale-x-100"
      />
      <div className="absolute top-2 left-2 flex items-center gap-1 bg-black/60 rounded-full px-2 py-0.5">
        <div className="h-1.5 w-1.5 rounded-full bg-red-500 animate-pulse" />
        <span className="text-[9px] text-white/90 font-medium">REC</span>
      </div>
      <div className="absolute bottom-1.5 left-1/2 -translate-x-1/2 text-[9px] text-white/70 font-medium bg-black/40 rounded-full px-2">
        You
      </div>
    </div>
  );
}

export default function InterviewPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center bg-background"><div className="animate-pulse text-muted-foreground">Loading interview...</div></div>}>
      <InterviewContent />
    </Suspense>
  );
}

function InterviewContent() {
  const params = useParams();
  const token = params.token as string;

  const [phase, setPhase] = useState<Phase>("loading");
  const [interviewInfo, setInterviewInfo] = useState<InterviewInfo | null>(null);
  const [candidateId, setCandidateId] = useState<string | null>(null);
  const [candidateName, setCandidateName] = useState("");
  const [candidateEmail, setCandidateEmail] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [textInput, setTextInput] = useState("");
  const [useTextMode, setUseTextMode] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const setupCameraRef = useRef<HTMLVideoElement>(null);
  const startedRef = useRef(false);

  const interview = useVoiceInterview(candidateId || "");
  const proctoring = useProctoring(candidateId || "", API_URL);

  useEffect(() => {
    api.getInterviewByToken(token)
      .then((data) => {
        setInterviewInfo(data);
        setPhase("info");
      })
      .catch(() => {
        setErrorMsg("This interview link is invalid or has expired.");
        setPhase("error");
      });
  }, [token]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [interview.messages]);

  useEffect(() => {
    if (setupCameraRef.current && proctoring.cameraStream) {
      setupCameraRef.current.srcObject = proctoring.cameraStream;
    }
  }, [proctoring.cameraStream]);

  const handleRegister = async () => {
    if (!interviewInfo || !candidateName) return;
    setPhase("registering");
    try {
      const result = await api.registerCandidate(interviewInfo.id, {
        name: candidateName,
        email: candidateEmail,
      });
      setCandidateId(result.id);
      await api.giveConsent(result.id);
      setPhase("interview");
    } catch {
      setErrorMsg("Registration failed. Please try again.");
      setPhase("error");
    }
  };

  useEffect(() => {
    if (phase === "interview" && candidateId && interview.state === "connecting") {
      interview.connect();
    }
  }, [phase, candidateId, interview]);

  useEffect(() => {
    if (interview.state === "connected" && phase === "interview" && !startedRef.current) {
      startedRef.current = true;
      interview.startInterview();
    }
  }, [interview.state, phase]);

  useEffect(() => {
    if (interview.state === "completed") {
      proctoring.cleanup();
      setPhase("completed");
    }
  }, [interview.state]);

  const handleSendText = () => {
    if (!textInput.trim()) return;
    interview.sendTextAnswer(textInput);
    setTextInput("");
  };

  // --- PHASES ---

  if (phase === "loading") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <div className="animate-pulse text-muted-foreground">Loading interview...</div>
      </div>
    );
  }

  if (phase === "error") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="text-center max-w-md">
          <div className="h-14 w-14 rounded-full bg-destructive/10 flex items-center justify-center mx-auto mb-4">
            <svg className="h-7 w-7 text-destructive" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </div>
          <h1 className="text-xl font-bold mb-2">Something went wrong</h1>
          <p className="text-muted-foreground">{errorMsg}</p>
        </div>
      </div>
    );
  }

  if (phase === "info") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="max-w-lg w-full space-y-6">
          <div className="text-center">
            <div className="h-12 w-12 rounded-lg bg-primary flex items-center justify-center mx-auto mb-4">
              <span className="text-primary-foreground font-bold text-lg">R</span>
            </div>
            <h1 className="text-2xl font-bold">{interviewInfo?.title}</h1>
            <p className="text-muted-foreground mt-1">
              {interviewInfo?.role} {interviewInfo?.company ? `at ${interviewInfo.company}` : ""}
            </p>
          </div>

          <div className="rounded-lg border bg-card p-6 space-y-4">
            <div className="rounded-md bg-blue-500/10 border border-blue-500/20 p-4">
              <h3 className="font-medium text-blue-500 mb-2">Important Information</h3>
              <ul className="text-sm text-blue-400 space-y-1.5">
                <li>This interview will be conducted by an <strong>AI interviewer</strong>.</li>
                <li>The session will be <strong>recorded and transcribed</strong> for evaluation.</li>
                <li>The interview takes approximately <strong>{interviewInfo?.time_budget_minutes} minutes</strong>.</li>
                <li>You can use voice or text to respond.</li>
              </ul>
            </div>

            <div className="space-y-3">
              <div className="space-y-2">
                <label className="text-sm font-medium">Your Name</label>
                <input
                  type="text"
                  value={candidateName}
                  onChange={(e) => setCandidateName(e.target.value)}
                  className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  placeholder="Your full name"
                  required
                />
              </div>
              <div className="space-y-2">
                <label className="text-sm font-medium">Email (optional)</label>
                <input
                  type="email"
                  value={candidateEmail}
                  onChange={(e) => setCandidateEmail(e.target.value)}
                  className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  placeholder="you@email.com"
                />
              </div>
            </div>
          </div>

          <div className="text-center">
            <p className="text-xs text-muted-foreground mb-4">
              By proceeding, you consent to being recorded and evaluated by an AI system.
            </p>
            <button
              onClick={() => setPhase("consent")}
              disabled={!candidateName}
              className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-11 px-8 text-sm font-medium transition-colors disabled:opacity-50"
            >
              I Understand, Continue
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (phase === "consent") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="max-w-md w-full space-y-6 text-center">
          <div className="h-14 w-14 rounded-full bg-primary/10 flex items-center justify-center mx-auto">
            <svg className="h-7 w-7 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285z" />
            </svg>
          </div>
          <h2 className="text-xl font-bold">Secure Interview Environment</h2>
          <p className="text-muted-foreground text-sm">
            To ensure fairness, this interview uses a proctored environment.
          </p>
          <div className="rounded-md bg-amber-500/10 border border-amber-500/20 p-4 text-left space-y-3">
            <h4 className="font-medium text-amber-500 text-sm">What will happen:</h4>
            <ul className="text-xs text-amber-400 space-y-2">
              <li className="flex items-start gap-2">
                <svg className="h-4 w-4 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 10l4.553-2.276A1 1 0 0121 8.618v6.764a1 1 0 01-1.447.894L15 14M5 18h8a2 2 0 002-2V8a2 2 0 00-2-2H5a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                Your <strong>camera will be on</strong> and visible throughout.
              </li>
              <li className="flex items-start gap-2">
                <svg className="h-4 w-4 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 17.25v1.007a3 3 0 01-.879 2.122L7.5 21h9l-.621-.621A3 3 0 0115 18.257V17.25m6-12V15a2.25 2.25 0 01-2.25 2.25h-13.5A2.25 2.25 0 013 15V5.25m18 0A2.25 2.25 0 0018.75 3H5.25A2.25 2.25 0 003 5.25m18 0V12" /></svg>
                Your <strong>entire screen</strong> will be shared (not a window).
              </li>
              <li className="flex items-start gap-2">
                <svg className="h-4 w-4 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3.75 3.75v4.5m0-4.5h4.5m-4.5 0L9 9M3.75 20.25v-4.5m0 4.5h4.5m-4.5 0L9 15M20.25 3.75h-4.5m4.5 0v4.5m0-4.5L15 9m5.25 11.25h-4.5m4.5 0v-4.5m0 4.5L15 15" /></svg>
                The browser enters <strong>fullscreen mode</strong> (auto-restores if exited).
              </li>
              <li className="flex items-start gap-2">
                <svg className="h-4 w-4 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126z" /></svg>
                Tab switches, copy/paste, and dev tools are <strong>blocked and logged</strong>.
              </li>
            </ul>
          </div>
          <button
            onClick={() => setPhase("proctoring_setup")}
            className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-11 px-8 text-sm font-medium transition-colors"
          >
            Set Up Proctoring
          </button>
        </div>
      </div>
    );
  }

  if (phase === "proctoring_setup") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="max-w-lg w-full space-y-6">
          <div className="text-center">
            <div className="h-14 w-14 rounded-full bg-blue-500/10 flex items-center justify-center mx-auto mb-4">
              <svg className="h-7 w-7 text-blue-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285z" />
              </svg>
            </div>
            <h2 className="text-xl font-bold">Proctoring Setup</h2>
            <p className="text-muted-foreground text-sm mt-1">
              Enable all checks to proceed to the interview.
            </p>
          </div>

          <div className="rounded-lg border bg-card p-6 space-y-4">
            <div className="flex items-center gap-3">
              <div className={`h-5 w-5 rounded-full flex items-center justify-center ${proctoring.cameraReady ? "bg-green-500" : "bg-muted-foreground/20"}`}>
                {proctoring.cameraReady && <svg className="h-3 w-3 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
              </div>
              <span className="text-sm font-medium flex-1">Camera</span>
              <span className={`text-xs ${proctoring.cameraReady ? "text-green-500" : "text-muted-foreground"}`}>
                {proctoring.cameraReady ? "Active" : "Required"}
              </span>
            </div>
            <div className="flex items-center gap-3">
              <div className={`h-5 w-5 rounded-full flex items-center justify-center ${proctoring.screenShareReady ? "bg-green-500" : "bg-muted-foreground/20"}`}>
                {proctoring.screenShareReady && <svg className="h-3 w-3 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
              </div>
              <span className="text-sm font-medium flex-1">Entire Screen Share</span>
              <span className={`text-xs ${proctoring.screenShareReady ? "text-green-500" : "text-muted-foreground"}`}>
                {proctoring.screenShareReady ? "Sharing" : "Required"}
              </span>
            </div>
            <div className="flex items-center gap-3">
              <div className={`h-5 w-5 rounded-full flex items-center justify-center ${proctoring.fullscreenActive ? "bg-green-500" : "bg-muted-foreground/20"}`}>
                {proctoring.fullscreenActive && <svg className="h-3 w-3 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
              </div>
              <span className="text-sm font-medium flex-1">Fullscreen Mode</span>
              <span className={`text-xs ${proctoring.fullscreenActive ? "text-green-500" : "text-muted-foreground"}`}>
                {proctoring.fullscreenActive ? "Active" : "Required"}
              </span>
            </div>

            {proctoring.cameraStream && (
              <div className="rounded-lg overflow-hidden bg-black aspect-video max-w-[280px] mx-auto border border-border/30">
                <video
                  ref={setupCameraRef}
                  autoPlay
                  playsInline
                  muted
                  className="w-full h-full object-cover transform -scale-x-100"
                />
              </div>
            )}

            {proctoring.setupError && (
              <div className="rounded-md bg-destructive/10 border border-destructive/20 p-3">
                <p className="text-sm text-destructive">{proctoring.setupError}</p>
              </div>
            )}
          </div>

          <div className="flex flex-col gap-3">
            {!proctoring.setupComplete ? (
              <button
                onClick={async () => {
                  try { await proctoring.setup(); } catch {}
                }}
                className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-11 px-8 text-sm font-medium transition-colors w-full"
              >
                {proctoring.setupError ? "Try Again" : "Enable Camera, Screen Share & Fullscreen"}
              </button>
            ) : (
              <button
                onClick={handleRegister}
                className="inline-flex items-center justify-center rounded-md bg-green-600 text-white hover:bg-green-700 h-11 px-8 text-sm font-medium transition-colors w-full"
              >
                Start Interview
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  if (phase === "completed") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="max-w-md w-full space-y-6 text-center">
          <div className="h-14 w-14 rounded-full bg-green-500/10 flex items-center justify-center mx-auto">
            <svg className="h-7 w-7 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
          </div>
          <h2 className="text-xl font-bold">Interview Complete!</h2>
          <p className="text-muted-foreground">
            Thank you for your time, {candidateName}. Your responses are being evaluated
            and the hiring team will review them shortly.
          </p>
          {proctoring.violationCount > 0 && (
            <p className="text-xs text-amber-500">
              {proctoring.violationCount} proctoring event{proctoring.violationCount !== 1 ? "s" : ""} were recorded during your session.
            </p>
          )}
        </div>
      </div>
    );
  }

  // --- INTERVIEW PHASE ---
  const latestAIMessage = [...interview.messages].reverse().find((m) => m.role === "interviewer");

  return (
    <div className="flex flex-col h-screen bg-background select-none">
      {/* Warning banner */}
      {proctoring.warningMessage && (
        <div className="bg-destructive text-destructive-foreground px-6 py-2 text-center text-sm font-medium animate-pulse">
          {proctoring.warningMessage}
        </div>
      )}

      {/* Top bar */}
      <div className="border-b border-border/40 px-6 py-3 flex items-center justify-between flex-shrink-0">
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-lg bg-primary flex items-center justify-center">
            <span className="text-primary-foreground font-bold text-sm">R</span>
          </div>
          <span className="font-medium text-sm">{interviewInfo?.title}</span>
        </div>
        <div className="flex items-center gap-3">
          {proctoring.violationCount > 0 && (
            <span className="text-xs bg-destructive/10 text-destructive px-2 py-1 rounded-full font-medium">
              {proctoring.violationCount} violation{proctoring.violationCount !== 1 ? "s" : ""}
            </span>
          )}
          {(!proctoring.cameraReady || !proctoring.screenShareReady) && (
            <span className="text-xs bg-destructive text-white px-2 py-1 rounded-full font-medium animate-pulse">
              Proctoring issue
            </span>
          )}
          <button
            onClick={() => setUseTextMode(!useTextMode)}
            className="text-xs text-muted-foreground hover:text-foreground transition-colors px-2 py-1 rounded-md hover:bg-muted"
          >
            {useTextMode ? "Voice" : "Text"}
          </button>
          <button
            onClick={() => { proctoring.cleanup(); interview.endInterview(); }}
            className="text-xs text-destructive hover:text-destructive/80 transition-colors px-2 py-1 rounded-md hover:bg-destructive/10"
          >
            End
          </button>
        </div>
      </div>

      {/* Main interview area - split layout */}
      <div className="flex-1 flex overflow-hidden">
        {/* Left: AI Avatar + current message */}
        <div className="w-[280px] flex-shrink-0 border-r border-border/40 flex flex-col items-center justify-center p-6 bg-muted/5">
          <AIAvatar state={interview.state} audioPlaying={interview.audioPlaying} />

          <div className="mt-10 text-center w-full">
            <p className="text-xs font-medium text-muted-foreground mb-2">AI Interviewer</p>
            {latestAIMessage ? (
              <p className="text-sm text-foreground/90 leading-relaxed line-clamp-6">
                {latestAIMessage.content}
              </p>
            ) : interview.state === "processing" ? (
              <p className="text-sm text-muted-foreground italic">Preparing your question...</p>
            ) : (
              <p className="text-sm text-muted-foreground italic">Connecting...</p>
            )}
          </div>

          {/* Camera feed */}
          <div className="mt-auto pt-4">
            <CameraFeed stream={proctoring.cameraStream} />
          </div>
        </div>

        {/* Right: Chat transcript */}
        <div className="flex-1 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3">
            {interview.messages.map((msg, i) => (
              <div
                key={i}
                className={`flex ${msg.role === "candidate" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-[80%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
                    msg.role === "candidate"
                      ? "bg-primary text-primary-foreground rounded-br-md"
                      : "bg-muted rounded-bl-md"
                  }`}
                >
                  {msg.content}
                </div>
              </div>
            ))}
            {interview.state === "processing" && (
              <div className="flex justify-start">
                <div className="bg-muted rounded-2xl rounded-bl-md px-4 py-2.5">
                  <div className="flex gap-1">
                    <div className="h-2 w-2 rounded-full bg-muted-foreground/50 animate-bounce" style={{ animationDelay: "0ms" }} />
                    <div className="h-2 w-2 rounded-full bg-muted-foreground/50 animate-bounce" style={{ animationDelay: "150ms" }} />
                    <div className="h-2 w-2 rounded-full bg-muted-foreground/50 animate-bounce" style={{ animationDelay: "300ms" }} />
                  </div>
                </div>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Input area */}
          <div className="border-t border-border/40 px-6 py-4 flex-shrink-0">
            {useTextMode ? (
              <div className="flex gap-2">
                <input
                  type="text"
                  value={textInput}
                  onChange={(e) => setTextInput(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleSendText()}
                  className="flex-1 h-10 rounded-full border border-input bg-background px-4 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  placeholder="Type your answer..."
                  disabled={interview.state === "processing"}
                />
                <button
                  onClick={handleSendText}
                  disabled={!textInput.trim() || interview.state === "processing"}
                  className="inline-flex items-center justify-center rounded-full bg-primary text-primary-foreground hover:bg-primary/90 h-10 w-10 transition-colors disabled:opacity-50"
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 12L3.269 3.126A59.768 59.768 0 0121.485 12 59.77 59.77 0 013.27 20.876L5.999 12zm0 0h7.5" />
                  </svg>
                </button>
              </div>
            ) : (
              <div className="flex items-center justify-center gap-4">
                {!interview.isRecording ? (
                  <button
                    onClick={interview.startRecording}
                    disabled={interview.state === "processing"}
                    className="inline-flex items-center justify-center gap-2 rounded-full bg-primary text-primary-foreground hover:bg-primary/90 h-14 w-14 transition-all disabled:opacity-50 hover:scale-105"
                  >
                    <svg className="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
                    </svg>
                  </button>
                ) : (
                  <button
                    onClick={interview.stopRecording}
                    className="inline-flex items-center justify-center gap-2 rounded-full bg-destructive text-destructive-foreground h-14 w-14 transition-all animate-pulse hover:scale-105"
                  >
                    <svg className="h-6 w-6" fill="currentColor" viewBox="0 0 24 24">
                      <rect x="6" y="6" width="12" height="12" rx="2" />
                    </svg>
                  </button>
                )}
                <span className="text-xs text-muted-foreground">
                  {interview.isRecording ? "Recording... Click to stop" : "Click to speak"}
                </span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
