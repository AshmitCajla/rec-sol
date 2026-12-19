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
  const cameraVideoRef = useRef<HTMLVideoElement>(null);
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
    if (cameraVideoRef.current && proctoring.cameraStream) {
      cameraVideoRef.current.srcObject = proctoring.cameraStream;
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
    if (interview.state === "completed") setPhase("completed");
  }, [interview.state]);

  const handleSendText = () => {
    if (!textInput.trim()) return;
    interview.sendTextAnswer(textInput);
    setTextInput("");
  };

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
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
            </svg>
          </div>
          <h2 className="text-xl font-bold">Ready to Start?</h2>
          <p className="text-muted-foreground">
            Make sure you&apos;re in a quiet environment with a working microphone.
            The AI will ask you questions and you can respond by voice or text.
          </p>
          <div className="rounded-md bg-amber-500/10 border border-amber-500/20 p-4 text-left">
            <h4 className="font-medium text-amber-500 text-sm mb-2">Proctoring Requirements</h4>
            <ul className="text-xs text-amber-400 space-y-1">
              <li>Your <strong>camera must remain on</strong> throughout the interview.</li>
              <li>You must share your <strong>entire screen</strong> (not just a window or tab).</li>
              <li>Switching tabs, copying/pasting, and right-clicking are monitored.</li>
              <li>All violations are recorded and visible to the hiring team.</li>
            </ul>
          </div>
          <button
            onClick={() => setPhase("proctoring_setup")}
            className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-11 px-8 text-sm font-medium transition-colors"
          >
            Set Up Camera &amp; Screen Share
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
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 10l4.553-2.276A1 1 0 0121 8.618v6.764a1 1 0 01-1.447.894L15 14M5 18h8a2 2 0 002-2V8a2 2 0 00-2-2H5a2 2 0 00-2 2v8a2 2 0 002 2z" />
              </svg>
            </div>
            <h2 className="text-xl font-bold">Proctoring Setup</h2>
            <p className="text-muted-foreground text-sm mt-1">
              Enable camera and share your entire screen to continue.
            </p>
          </div>

          <div className="rounded-lg border bg-card p-6 space-y-4">
            <div className="flex items-center gap-3">
              <div className={`h-3 w-3 rounded-full ${proctoring.cameraReady ? "bg-green-500" : "bg-muted-foreground/30"}`} />
              <span className="text-sm font-medium">Camera</span>
              <span className="text-xs text-muted-foreground ml-auto">
                {proctoring.cameraReady ? "Active" : "Not started"}
              </span>
            </div>
            <div className="flex items-center gap-3">
              <div className={`h-3 w-3 rounded-full ${proctoring.screenShareReady ? "bg-green-500" : "bg-muted-foreground/30"}`} />
              <span className="text-sm font-medium">Screen Share</span>
              <span className="text-xs text-muted-foreground ml-auto">
                {proctoring.screenShareReady ? "Sharing entire screen" : "Not started"}
              </span>
            </div>

            {proctoring.cameraStream && (
              <div className="rounded-md overflow-hidden bg-black aspect-video max-w-[280px] mx-auto">
                <video
                  ref={cameraVideoRef}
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
                  try {
                    await proctoring.setup();
                  } catch {}
                }}
                className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-11 px-8 text-sm font-medium transition-colors w-full"
              >
                {proctoring.setupError ? "Try Again" : "Enable Camera & Share Screen"}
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
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-screen bg-background">
      <div className="border-b border-border/40 px-6 py-3 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-lg bg-primary flex items-center justify-center">
            <span className="text-primary-foreground font-bold text-sm">R</span>
          </div>
          <div>
            <span className="font-medium text-sm">{interviewInfo?.title}</span>
            <span className="text-xs text-muted-foreground ml-2">
              {interview.state === "processing" ? "AI is thinking..." :
               interview.state === "listening" ? "Your turn to speak" :
               interview.state === "interviewing" ? "Interview in progress" :
               interview.state}
            </span>
          </div>
        </div>
        <div className="flex items-center gap-3">
          {proctoring.violationCount > 0 && (
            <span className="text-xs bg-destructive/10 text-destructive px-2 py-1 rounded-full font-medium">
              {proctoring.violationCount} violation{proctoring.violationCount !== 1 ? "s" : ""}
            </span>
          )}
          <button
            onClick={() => setUseTextMode(!useTextMode)}
            className="text-xs text-muted-foreground hover:text-foreground transition-colors"
          >
            {useTextMode ? "Switch to Voice" : "Switch to Text"}
          </button>
          <button
            onClick={() => { proctoring.cleanup(); interview.endInterview(); }}
            className="text-xs text-destructive hover:text-destructive/80 transition-colors"
          >
            End Interview
          </button>
        </div>
      </div>

      {(!proctoring.cameraReady || !proctoring.screenShareReady) && (
        <div className="bg-destructive/10 border-b border-destructive/20 px-6 py-2 flex items-center gap-2">
          <svg className="h-4 w-4 text-destructive flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-2.5L13.732 4c-.77-.833-1.964-.833-2.732 0L4.082 16.5c-.77.833.192 2.5 1.732 2.5z" />
          </svg>
          <span className="text-xs text-destructive font-medium">
            {!proctoring.cameraReady && "Camera is off — this violation has been recorded. "}
            {!proctoring.screenShareReady && "Screen sharing stopped — this violation has been recorded."}
          </span>
        </div>
      )}

      {proctoring.cameraStream && (
        <div className="fixed bottom-24 right-4 z-50 rounded-lg overflow-hidden shadow-lg border border-border/40 bg-black" style={{ width: 160, height: 120 }}>
          <video
            ref={cameraVideoRef}
            autoPlay
            playsInline
            muted
            className="w-full h-full object-cover transform -scale-x-100"
          />
          <div className="absolute bottom-1 left-1 flex items-center gap-1">
            <div className="h-2 w-2 rounded-full bg-red-500 animate-pulse" />
            <span className="text-[10px] text-white/80 font-medium">REC</span>
          </div>
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-6 py-4 space-y-4">
        {interview.messages.map((msg, i) => (
          <div
            key={i}
            className={`flex ${msg.role === "candidate" ? "justify-end" : "justify-start"}`}
          >
            <div
              className={`max-w-[75%] rounded-lg px-4 py-3 text-sm ${
                msg.role === "candidate"
                  ? "bg-primary text-primary-foreground"
                  : "bg-muted"
              }`}
            >
              <div className="text-xs opacity-70 mb-1 font-medium">
                {msg.role === "interviewer" ? "AI Interviewer" : "You"}
              </div>
              {msg.content}
            </div>
          </div>
        ))}
        {interview.state === "processing" && (
          <div className="flex justify-start">
            <div className="bg-muted rounded-lg px-4 py-3 text-sm">
              <div className="flex items-center gap-2">
                <div className="flex gap-1">
                  <div className="h-2 w-2 rounded-full bg-muted-foreground animate-bounce" style={{ animationDelay: "0ms" }} />
                  <div className="h-2 w-2 rounded-full bg-muted-foreground animate-bounce" style={{ animationDelay: "150ms" }} />
                  <div className="h-2 w-2 rounded-full bg-muted-foreground animate-bounce" style={{ animationDelay: "300ms" }} />
                </div>
                <span className="text-xs text-muted-foreground">Thinking...</span>
              </div>
            </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      <div className="border-t border-border/40 px-6 py-4">
        {useTextMode ? (
          <div className="flex gap-2">
            <input
              type="text"
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSendText()}
              className="flex-1 h-10 rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              placeholder="Type your answer..."
              disabled={interview.state === "processing"}
            />
            <button
              onClick={handleSendText}
              disabled={!textInput.trim() || interview.state === "processing"}
              className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-10 px-4 text-sm font-medium transition-colors disabled:opacity-50"
            >
              Send
            </button>
          </div>
        ) : (
          <div className="flex items-center justify-center gap-4">
            {!interview.isRecording ? (
              <button
                onClick={interview.startRecording}
                disabled={interview.state === "processing"}
                className="inline-flex items-center justify-center gap-2 rounded-full bg-primary text-primary-foreground hover:bg-primary/90 h-14 w-14 transition-colors disabled:opacity-50"
              >
                <svg className="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
                </svg>
              </button>
            ) : (
              <button
                onClick={interview.stopRecording}
                className="inline-flex items-center justify-center gap-2 rounded-full bg-destructive text-destructive-foreground h-14 w-14 transition-colors animate-pulse"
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
  );
}
