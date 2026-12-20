"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { api, getWsUrl } from "@/lib/api";
import { blobToBase64, toWav16k } from "@/lib/wav";

export interface ChatMessage {
  role: "interviewer" | "candidate";
  content: string;
}

export type Connection = "idle" | "connecting" | "connected" | "reconnecting" | "closed" | "replaced";
// listening = the candidate's turn; transcribing/thinking = the server is working on the answer.
export type Phase = "waiting" | "listening" | "transcribing" | "thinking" | "paused" | "completed";

interface PendingTurn {
  turn_id: string;
  text?: string;
  audio?: string;
  mime?: string;
}

const PING_MS = 20_000;
const MAX_RECONNECTS = 8;
const MAX_RECORDING_MS = 5 * 60_000;

function pickMime(): string {
  if (typeof MediaRecorder === "undefined") return "";
  for (const m of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]) {
    if (MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}

function speakWithBrowser(text: string, onState: (playing: boolean) => void) {
  if (typeof window === "undefined" || !window.speechSynthesis) return;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  const voices = window.speechSynthesis.getVoices();
  const preferred = voices.find((v) => v.lang.startsWith("en") && /Google|Samantha|Daniel/.test(v.name))
    || voices.find((v) => v.lang.startsWith("en"));
  if (preferred) u.voice = preferred;
  onState(true);
  u.onstart = () => onState(true);
  u.onend = () => onState(false);
  u.onerror = () => onState(false);
  window.speechSynthesis.speak(u);
}

export function useVoiceInterview(candidateId: string, token: string | null) {
  const [connection, setConnection] = useState<Connection>("idle");
  const [phase, setPhase] = useState<Phase>("waiting");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [missingSignals, setMissingSignals] = useState<string[]>([]);
  const [requiredSignals, setRequiredSignals] = useState<string[]>([]);
  const [voice, setVoice] = useState({ stt: false, tts: false });
  const [isRecording, setIsRecording] = useState(false);
  const [audioPlaying, setAudioPlaying] = useState(false);
  // Set when voice failed this session (mic denied, STT down): the UI switches to text input.
  const [voiceProblem, setVoiceProblem] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const pendingRef = useRef<PendingTurn | null>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectsRef = useRef(0);
  const finishedRef = useRef(false);
  const signalsRef = useRef<Record<string, boolean>>({});
  const recorderRef = useRef<MediaRecorder | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<AudioBufferSourceNode | null>(null);
  const tapRef = useRef<MediaStreamAudioDestinationNode | null>(null);
  const lastSpokenRef = useRef<{ text: string; audio: string | null } | null>(null);
  const recordTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const connectRef = useRef<() => void>(() => {});

  const stopSpeaking = useCallback(() => {
    const src = sourceRef.current;
    sourceRef.current = null;
    if (src) {
      src.onended = null;
      try { src.stop(); } catch { /* already stopped */ }
    }
    if (typeof window !== "undefined") window.speechSynthesis?.cancel();
    setAudioPlaying(false);
  }, []);

  const audioContext = useCallback(() => {
    audioCtxRef.current ??= new AudioContext();
    return audioCtxRef.current;
  }, []);

  // A copy of everything the interviewer says, for the session recording.
  const interviewerAudio = useCallback((): MediaStream | null => {
    if (typeof AudioContext === "undefined") return null;
    tapRef.current ??= audioContext().createMediaStreamDestination();
    return tapRef.current.stream;
  }, [audioContext]);

  const speak = useCallback((text: string, audioB64: string | null) => {
    stopSpeaking();
    lastSpokenRef.current = { text, audio: audioB64 };
    if (!audioB64) {
      speakWithBrowser(text, setAudioPlaying);
      return;
    }
    try {
      const bytes = Uint8Array.from(atob(audioB64), (c) => c.charCodeAt(0));
      const ctx = audioContext();
      void ctx.resume();
      setAudioPlaying(true);
      ctx.decodeAudioData(bytes.buffer, (buffer) => {
        const src = ctx.createBufferSource();
        src.buffer = buffer;
        src.connect(ctx.destination);
        if (tapRef.current) src.connect(tapRef.current); // the session recording hears the interviewer too
        src.onended = () => {
          if (sourceRef.current === src) sourceRef.current = null;
          setAudioPlaying(false);
        };
        sourceRef.current = src;
        src.start(0);
      }, () => speakWithBrowser(text, setAudioPlaying));
    } catch {
      speakWithBrowser(text, setAudioPlaying);
    }
  }, [stopSpeaking, audioContext]);

  // Repeat the last question locally: no server turn, so it never counts against the candidate.
  const replayQuestion = useCallback(() => {
    const last = lastSpokenRef.current;
    if (last) speak(last.text, last.audio);
  }, [speak]);

  const sendRaw = useCallback((msg: object): boolean => {
    const ws = wsRef.current;
    if (ws?.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(msg));
    return true;
  }, []);

  // Tell the server when the interviewer's turn has finished playing (speaking -> listening).
  const wasPlayingRef = useRef(false);
  useEffect(() => {
    if (wasPlayingRef.current && !audioPlaying) sendRaw({ type: "speaking_done" });
    wasPlayingRef.current = audioPlaying;
  }, [audioPlaying, sendRaw]);

  const sendPending = useCallback(() => {
    const turn = pendingRef.current;
    if (turn && sendRaw({ type: "candidate_answer", ...turn })) setPhase(turn.audio ? "transcribing" : "thinking");
  }, [sendRaw]);

  const handleMessage = useCallback((data: Record<string, unknown>) => {
    switch (data.type) {
      case "connected": {
        setConnection("connected");
        reconnectsRef.current = 0;
        setVoice(data.voice as { stt: boolean; tts: boolean });
        setRequiredSignals(data.required_signals as string[]);
        sendRaw({ type: "proctoring_signal", ...signalsRef.current });
        sendRaw({ type: "start_interview" });
        break;
      }
      case "interviewer_message": {
        const text = data.text as string;
        const isPendingReply = pendingRef.current && data.turn_id === pendingRef.current.turn_id;
        if (isPendingReply) pendingRef.current = null;
        if (!data.replayed || isPendingReply) {
          setMessages((prev) => [...prev, { role: "interviewer", content: text }]);
        }
        setNotice(null);
        setPhase(data.state === "completed" ? "completed" : data.state === "paused" ? "paused" : "listening");
        speak(text, (data.audio as string) || null);
        if (pendingRef.current && !isPendingReply) sendPending();
        break;
      }
      case "transcription":
        setMessages((prev) => [...prev, { role: "candidate", content: data.text as string }]);
        break;
      case "status":
        if (data.phase === "transcribing") setPhase("transcribing");
        break;
      case "processing":
        setPhase("thinking");
        break;
      case "busy": {
        setNotice(data.message as string);
        if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
        const retry = data.for === "start_interview" ? () => sendRaw({ type: "start_interview" }) : sendPending;
        retryTimerRef.current = setTimeout(retry, ((data.retry_after as number) || 3) * 1000);
        break;
      }
      case "paused":
        setMissingSignals(data.missing as string[]);
        setPhase("paused");
        break;
      case "resumed":
        setMissingSignals([]);
        setPhase((p) => (p === "paused" ? "listening" : p));
        break;
      case "interview_complete":
        finishedRef.current = true;
        setPhase("completed");
        break;
      case "session_replaced":
        finishedRef.current = true;
        setConnection("replaced");
        break;
      case "error": {
        const code = data.code as string;
        if (code === "paused") {
          setPhase("paused");
        } else {
          if (data.turn_id && pendingRef.current?.turn_id === data.turn_id) {
            // Rejected turn (e.g. STT failed): drop it, and remove its optimistic text bubble.
            const dropped = pendingRef.current;
            pendingRef.current = null;
            if (dropped.text) setMessages((prev) => prev.slice(0, -1));
          }
          setPhase((p) => (p === "transcribing" || p === "thinking" ? "listening" : p));
          // Voice failed: nothing was submitted as an answer. Offer text so the interview can continue.
          if (data.fallback === "text") setVoiceProblem(data.message as string);
        }
        setNotice(data.message as string);
        break;
      }
    }
  }, [sendRaw, sendPending, speak]);

  const connect = useCallback(() => {
    if (!candidateId || !token) return;
    if (wsRef.current && wsRef.current.readyState <= WebSocket.OPEN) return;
    setConnection(reconnectsRef.current ? "reconnecting" : "connecting");
    const ws = new WebSocket(getWsUrl(candidateId));
    wsRef.current = ws;
    ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token }));
    ws.onmessage = (e) => handleMessage(JSON.parse(e.data));
    ws.onclose = (e) => {
      if (wsRef.current !== ws) return;
      wsRef.current = null;
      if (finishedRef.current || e.code === 4401 || e.code === 4409) {
        setConnection(e.code === 4409 ? "replaced" : "closed");
        if (e.code === 4401 && !finishedRef.current) {
          setNotice("This interview session is no longer valid. Please open the most recent invitation link from your recruiter.");
        }
        return;
      }
      if (reconnectsRef.current < MAX_RECONNECTS) {
        reconnectsRef.current += 1;
        setConnection("reconnecting");
        setTimeout(() => connectRef.current(), Math.min(1000 * 2 ** reconnectsRef.current, 15000));
      } else {
        setConnection("closed");
        setNotice("Connection lost. Refresh the page to continue — your progress is saved.");
      }
    };
  }, [candidateId, token, handleMessage]);

  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  const loadHistory = useCallback(async () => {
    if (!candidateId || !token) return;
    const conv = await api.getOwnConversation(candidateId, token);
    setMessages(conv.messages.map((m) => ({ role: m.role === "candidate" ? "candidate" : "interviewer", content: m.content })));
    if (conv.state === "completed") {
      finishedRef.current = true;
      setPhase("completed");
    }
  }, [candidateId, token]);

  const sendTextAnswer = useCallback((text: string) => {
    if (pendingRef.current) return;
    pendingRef.current = { turn_id: crypto.randomUUID(), text };
    setMessages((prev) => [...prev, { role: "candidate", content: text }]);
    setNotice(null);
    sendPending();
  }, [sendPending]);

  const startRecording = useCallback(async () => {
    if (pendingRef.current || recorderRef.current) return;
    stopSpeaking(); // the candidate may interrupt the interviewer
    if (typeof MediaRecorder === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      const msg = "This browser cannot record audio. Please answer in text.";
      setNotice(msg);
      setVoiceProblem(msg);
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (e) {
      const name = e instanceof DOMException ? e.name : "";
      const msg = name === "NotAllowedError"
        ? "Microphone access is blocked. Allow it in your browser's site settings, or answer in text."
        : name === "NotFoundError"
          ? "No microphone was found. Connect one, or answer in text."
          : "The microphone could not be started. You can answer in text.";
      setNotice(msg);
      setVoiceProblem(msg);
      return;
    }
    const mime = pickMime();
    const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks: Blob[] = [];
    recorder.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);
    recorder.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      recorderRef.current = null;
      if (recordTimerRef.current) clearTimeout(recordTimerRef.current);
      const recorded = new Blob(chunks, { type: recorder.mimeType });
      if (recorded.size === 0) {
        setNotice("Nothing was recorded. Please try again or answer in text.");
        return;
      }
      setPhase("transcribing");
      toWav16k(recorded)
        .then(blobToBase64)
        .then((audio) => {
          pendingRef.current = { turn_id: crypto.randomUUID(), audio, mime: "audio/wav" };
          sendPending();
        })
        .catch(() => {
          const msg = "Your recording could not be processed in this browser. Please answer in text.";
          setPhase("listening");
          setNotice(msg);
          setVoiceProblem(msg);
        });
    };
    recorderRef.current = recorder;
    recorder.start();
    setIsRecording(true);
    setNotice(null);
    recordTimerRef.current = setTimeout(() => {
      if (recorder.state === "recording") {
        recorder.stop();
        setIsRecording(false);
        setNotice("Recordings are limited to 5 minutes, so this one was sent automatically.");
      }
    }, MAX_RECORDING_MS);
  }, [sendPending, stopSpeaking]);

  const stopRecording = useCallback(() => {
    if (recorderRef.current?.state === "recording") recorderRef.current.stop();
    setIsRecording(false);
  }, []);

  const clearVoiceProblem = useCallback(() => setVoiceProblem(null), []);

  const sendSignals = useCallback((signals: Record<string, boolean>) => {
    signalsRef.current = signals;
    sendRaw({ type: "proctoring_signal", ...signals });
  }, [sendRaw]);

  const endInterview = useCallback(() => {
    sendRaw({ type: "end_interview" });
  }, [sendRaw]);

  useEffect(() => {
    const ping = setInterval(() => sendRaw({ type: "ping" }), PING_MS);
    return () => {
      clearInterval(ping);
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
      finishedRef.current = true;
      wsRef.current?.close();
      if (recordTimerRef.current) clearTimeout(recordTimerRef.current);
      if (recorderRef.current?.state === "recording") recorderRef.current.stop();
      audioCtxRef.current?.close();
      if (typeof window !== "undefined") window.speechSynthesis?.cancel();
    };
  }, [sendRaw]);

  return {
    connection, phase, messages, notice, voice, requiredSignals, missingSignals, isRecording, audioPlaying, voiceProblem,
    connect, loadHistory, sendTextAnswer, startRecording, stopRecording, sendSignals, endInterview,
    replayQuestion, stopSpeaking, clearVoiceProblem, interviewerAudio,
    hasPendingTurn: () => pendingRef.current !== null,
  };
}
