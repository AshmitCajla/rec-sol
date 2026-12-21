"use client";

// The interview connection: consent dialogue, hands-free voice turns, interviewer speech, withdrawal.
//
// Hands-free: once the microphone is on, a voice activity detector (src/lib/vad.ts) decides when the candidate
// starts and stops talking. Each utterance is streamed to the server as 16 kHz PCM16 frames between
// utterance_start and utterance_end; there is no record button. If the candidate talks over the interviewer,
// playback stops (barge-in) and the new utterance is sent. Typed answers stay available as a fallback.

import { useState, useRef, useCallback, useEffect } from "react";
import { api, getWsUrl, type ConsentDisclosure } from "@/lib/api";
import { MicVad, TARGET_RATE } from "@/lib/vad";

export interface ChatMessage {
  id: string;
  role: "interviewer" | "candidate";
  content: string;
  kind?: string | null;
  pending?: boolean;
}

export type Connection = "idle" | "connecting" | "connected" | "reconnecting" | "closed" | "replaced";
/** What the candidate sees: whose turn it is and what the system is doing. */
export type Phase =
  | "waiting" | "consent" | "setup" | "speaking" | "listening" | "hearing" | "transcribing" | "thinking"
  | "paused" | "completed" | "withdrawn" | "declined";

const PING_MS = 20_000;
const MAX_RECONNECTS = 8;
const SEND_FRAMES = 5; // 5 x 20 ms = 100 ms per binary message

function speakWithBrowser(text: string, onEnd: () => void): boolean {
  if (typeof window === "undefined" || !window.speechSynthesis) return false;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  const voices = window.speechSynthesis.getVoices();
  const preferred = voices.find((v) => v.lang.startsWith("en") && /Google|Samantha|Daniel/.test(v.name))
    || voices.find((v) => v.lang.startsWith("en"));
  if (preferred) u.voice = preferred;
  u.onend = onEnd;
  u.onerror = onEnd;
  window.speechSynthesis.speak(u);
  return true;
}

function b64ToBytes(b64: string): Uint8Array {
  return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
}

function pcm16ToBuffer(ctx: AudioContext, bytes: Uint8Array, rate: number): AudioBuffer {
  const samples = new Int16Array(bytes.buffer, bytes.byteOffset, Math.floor(bytes.byteLength / 2));
  const buf = ctx.createBuffer(1, Math.max(1, samples.length), rate);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < samples.length; i++) ch[i] = samples[i] / 32768;
  return buf;
}

const TERMINAL_PHASES: Phase[] = ["completed", "withdrawn", "declined"];

export function useVoiceInterview(candidateId: string, token: string | null) {
  const [connection, setConnection] = useState<Connection>("idle");
  const [phase, setPhase] = useState<Phase>("waiting");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [live, setLive] = useState<string>(""); // words recognised so far in the current utterance
  const [notice, setNotice] = useState<string | null>(null);
  const [missingSignals, setMissingSignals] = useState<string[]>([]);
  const [requiredSignals, setRequiredSignals] = useState<string[]>([]);
  const [voice, setVoice] = useState({ stt: false, tts: false, stt_mode: "rest", tts_mode: "rest" });
  const [consentGiven, setConsentGiven] = useState<boolean | null>(null);
  const [disclosure, setDisclosure] = useState<ConsentDisclosure | null>(null);
  const [termination, setTermination] = useState<string | null>(null);
  const [micOn, setMicOn] = useState(false);
  const [muted, setMuted] = useState(false);
  const [level, setLevel] = useState(0);
  const [audioPlaying, setAudioPlaying] = useState(false);
  const [voiceProblem, setVoiceProblem] = useState<string | null>(null);
  const [serverOffset, setServerOffset] = useState(0); // server clock minus local clock, ms

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectsRef = useRef(0);
  const finishedRef = useRef(false);
  const signalsRef = useRef<Record<string, boolean>>({});
  const sttAvailableRef = useRef(false); // read by the microphone callbacks, which outlive renders
  const connectRef = useRef<() => void>(() => {});
  const phaseRef = useRef<Phase>("waiting");
  const pendingTextRef = useRef<{ turn_id: string; text: string } | null>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Audio out
  const audioCtxRef = useRef<AudioContext | null>(null);
  const tapRef = useRef<MediaStreamAudioDestinationNode | null>(null);
  const sourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const speechIdRef = useRef<string | null>(null);
  const speechTextRef = useRef<string>("");
  const streamAtRef = useRef(0);
  const lastSpokenRef = useRef<{ text: string; audio: string | null } | null>(null);

  // Audio in
  const vadRef = useRef<MicVad | null>(null);
  const micRef = useRef<MediaStream | null>(null);
  const utteranceRef = useRef<{ id: string; frames: Int16Array[] } | null>(null);

  const setPhaseBoth = useCallback((p: Phase) => {
    // Once the interview has ended, a late message (for example the transcript of words the candidate was still
    // saying when the closing line arrived) must never move the screen back to "thinking" or "your turn".
    if (finishedRef.current && !TERMINAL_PHASES.includes(p)) return;
    phaseRef.current = p;
    setPhase(p);
  }, []);

  const sendRaw = useCallback((msg: object | ArrayBuffer): boolean => {
    const ws = wsRef.current;
    if (ws?.readyState !== WebSocket.OPEN) return false;
    ws.send(msg instanceof ArrayBuffer ? msg : JSON.stringify(msg));
    return true;
  }, []);

  const audioContext = useCallback(() => {
    audioCtxRef.current ??= new AudioContext();
    return audioCtxRef.current;
  }, []);

  /** A copy of everything the interviewer says, for the session recording. */
  const interviewerAudio = useCallback((): MediaStream | null => {
    if (typeof AudioContext === "undefined") return null;
    tapRef.current ??= audioContext().createMediaStreamDestination();
    return tapRef.current.stream;
  }, [audioContext]);

  const listeningPhase = useCallback((): Phase => {
    const p = phaseRef.current;
    if (p === "consent" || p === "setup") return p;
    return "listening";
  }, []);

  const finishSpeech = useCallback((interrupted = false) => {
    if (speechIdRef.current === null && !interrupted) return;
    speechIdRef.current = null;
    setAudioPlaying(false);
    if (vadRef.current) vadRef.current.interviewerSpeaking = false;
    sendRaw({ type: interrupted ? "tts_interrupted" : "speaking_done" });
    if (phaseRef.current === "speaking") setPhaseBoth(listeningPhase());
  }, [sendRaw, setPhaseBoth, listeningPhase]);

  const stopSpeaking = useCallback(() => {
    for (const s of sourcesRef.current) {
      s.onended = null;
      try { s.stop(); } catch { /* already stopped */ }
    }
    sourcesRef.current.clear();
    streamAtRef.current = 0;
    if (typeof window !== "undefined") window.speechSynthesis?.cancel();
  }, []);

  const playBuffer = useCallback((buffer: AudioBuffer, id: string, last: boolean) => {
    const ctx = audioContext();
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(ctx.destination);
    if (tapRef.current) src.connect(tapRef.current); // the session recording hears the interviewer too
    const at = Math.max(ctx.currentTime + 0.02, streamAtRef.current);
    streamAtRef.current = at + buffer.duration;
    sourcesRef.current.add(src);
    src.onended = () => {
      sourcesRef.current.delete(src);
      if (speechIdRef.current === id && sourcesRef.current.size === 0 && last) finishSpeech();
    };
    src.start(at);
  }, [audioContext, finishSpeech]);

  const browserSpeak = useCallback((id: string, text: string) => {
    if (!speakWithBrowser(text, () => speechIdRef.current === id && finishSpeech())) finishSpeech();
  }, [finishSpeech]);

  const beginSpeech = useCallback((id: string, text: string) => {
    stopSpeaking();
    speechIdRef.current = id;
    speechTextRef.current = text;
    setAudioPlaying(true);
    if (vadRef.current) vadRef.current.interviewerSpeaking = true;
    setPhaseBoth(phaseRef.current === "consent" || phaseRef.current === "setup" ? phaseRef.current : "speaking");
    void audioContext().resume().catch(() => {});
  }, [stopSpeaking, audioContext, setPhaseBoth]);

  const playWav = useCallback((id: string, b64: string, text: string) => {
    const ctx = audioContext();
    const bytes = b64ToBytes(b64);
    ctx.decodeAudioData(bytes.buffer.slice(0) as ArrayBuffer)
      .then((buffer) => { if (speechIdRef.current === id) playBuffer(buffer, id, true); })
      .catch(() => { if (speechIdRef.current === id) browserSpeak(id, text); });
  }, [audioContext, playBuffer, browserSpeak]);

  /** Repeat the last question locally: no server turn, so it never counts against the candidate. */
  const replayQuestion = useCallback(() => {
    const last = lastSpokenRef.current;
    if (!last) return;
    const id = `replay-${Date.now()}`;
    beginSpeech(id, last.text);
    if (last.audio) playWav(id, last.audio, last.text);
    else browserSpeak(id, last.text);
  }, [beginSpeech, playWav, browserSpeak]);

  const addMessage = useCallback((m: Omit<ChatMessage, "id"> & { id?: string }) => {
    setMessages((prev) => [...prev, { id: m.id ?? crypto.randomUUID(), ...m }]);
  }, []);

  const endedLocally = useCallback((p: Phase, reason: string | null) => {
    finishedRef.current = true;
    setTermination(reason);
    setPhaseBoth(p);
    // The microphone is released as soon as the interview is over.
    const vad = vadRef.current;
    vadRef.current = null;
    utteranceRef.current = null;
    void vad?.stop();
    micRef.current?.getTracks().forEach((t) => t.stop());
    setMicOn(false);
    setLevel(0);
  }, [setPhaseBoth]);

  const handleMessage = useCallback((data: Record<string, unknown>) => {
    switch (data.type) {
      case "connected": {
        setConnection("connected");
        reconnectsRef.current = 0;
        setVoice(data.voice as typeof voice);
        sttAvailableRef.current = Boolean((data.voice as typeof voice | undefined)?.stt);
        setRequiredSignals(data.required_signals as string[]);
        setServerOffset(Number(data.server_time) - Date.now());
        setConsentGiven(Boolean(data.consent_given));
        const ph = data.phase as string;
        if (ph === "candidate_withdrawn") endedLocally("withdrawn", (data.termination_reason as string) ?? null);
        else if (ph === "consent_declined") endedLocally("declined", "consent_declined");
        else if (ph === "completed") endedLocally("completed", null);
        sendRaw({ type: "proctoring_signal", ...signalsRef.current });
        // Resume where we were: an interview already under way continues straight away.
        if (data.consent_given && ["interviewing", "paused"].includes(ph)) sendRaw({ type: "start_interview" });
        break;
      }
      case "interviewer_message": {
        const text = data.text as string;
        const id = data.speech_id as string;
        const kind = (data.kind as string) ?? null;
        if (data.disclosure) setDisclosure(data.disclosure as ConsentDisclosure);
        if (pendingTextRef.current && data.turn_id === pendingTextRef.current.turn_id) {
          pendingTextRef.current = null;
          setMessages((prev) => prev.map((m) => (m.pending ? { ...m, pending: false } : m)));
        }
        if (text) {
          if (!data.replayed || !messages.length) addMessage({ role: "interviewer", content: text, kind });
          if (kind?.startsWith("consent") && kind !== "consent_granted") setPhaseBoth("consent");
          else if (phaseRef.current === "consent" || phaseRef.current === "waiting") setPhaseBoth("speaking");
          lastSpokenRef.current = { text, audio: null };
          beginSpeech(id, text);
          if (data.audio_mode === "browser") browserSpeak(id, text);
        }
        setNotice(null);
        if (data.phase === "paused") setPhaseBoth("paused");
        break;
      }
      case "interviewer_audio": {
        const id = data.speech_id as string;
        if (id !== speechIdRef.current) break; // stale: a newer reply, or the candidate interrupted
        if (data.audio) {
          if (lastSpokenRef.current) lastSpokenRef.current.audio = data.audio as string;
          playWav(id, data.audio as string, speechTextRef.current);
        } else {
          browserSpeak(id, speechTextRef.current);
        }
        break;
      }
      case "interviewer_audio_chunk": {
        const id = data.speech_id as string;
        if (id !== speechIdRef.current) break;
        const ctx = audioContext();
        playBuffer(pcm16ToBuffer(ctx, b64ToBytes(data.pcm as string), Number(data.sample_rate) || 22050), id, false);
        break;
      }
      case "interviewer_audio_end": {
        const id = data.speech_id as string;
        if (id !== speechIdRef.current) break;
        if (!data.chunks) browserSpeak(id, speechTextRef.current);
        else if (sourcesRef.current.size === 0) finishSpeech();
        else {
          // Mark the last scheduled chunk as the end of this speech.
          const lastSrc = [...sourcesRef.current].pop();
          if (lastSrc) {
            lastSrc.onended = () => {
              sourcesRef.current.delete(lastSrc);
              if (speechIdRef.current === id) finishSpeech();
            };
          }
        }
        break;
      }
      case "stop_audio":
        stopSpeaking();
        finishSpeech(true);
        break;
      case "stt_segment":
        setLive((prev) => `${prev} ${data.text as string}`.trim());
        break;
      case "transcription":
        setLive("");
        addMessage({ role: "candidate", content: data.text as string });
        // Keep the spoken answer as text until the interviewer replies: if the server is busy, the retry below
        // resends it (turns are idempotent by turn_id) instead of losing what the candidate said.
        if (data.turn_id && !pendingTextRef.current) {
          pendingTextRef.current = { turn_id: data.turn_id as string, text: data.text as string };
        }
        break;
      case "status":
        if (data.phase === "transcribing") setPhaseBoth("transcribing");
        break;
      case "processing":
        if (phaseRef.current !== "consent") setPhaseBoth("thinking");
        break;
      case "notice":
        setNotice(data.message as string);
        break;
      case "consent_recorded":
        setConsentGiven(true);
        // Everything said so far belongs to the consent conversation, not the interview transcript.
        setMessages((prev) => prev.map((m) => (m.kind ? m : { ...m, kind: "consent_reply" })));
        setPhaseBoth("setup");
        break;
      case "busy": {
        setNotice(data.message as string);
        if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
        const pending = pendingTextRef.current;
        const retry = data.for === "start_interview" ? () => sendRaw({ type: "start_interview" })
          : pending ? () => sendRaw({ type: "candidate_answer", ...pending }) : null;
        if (retry) retryTimerRef.current = setTimeout(retry, ((data.retry_after as number) || 3) * 1000);
        break;
      }
      case "paused":
        setMissingSignals(data.missing as string[]);
        setPhaseBoth("paused");
        break;
      case "resumed":
        setMissingSignals([]);
        if (phaseRef.current === "paused") setPhaseBoth("listening");
        break;
      case "interview_complete":
        endedLocally("completed", null);
        break;
      case "interview_terminated": {
        const reason = (data.reason as string) ?? null;
        stopSpeaking();
        endedLocally(reason === "consent_declined" ? "declined" : "withdrawn", reason);
        break;
      }
      case "session_replaced":
        finishedRef.current = true;
        setConnection("replaced");
        break;
      case "error": {
        const code = data.code as string;
        if (code === "paused") {
          setPhaseBoth("paused");
        } else {
          if (data.turn_id && pendingTextRef.current?.turn_id === data.turn_id) {
            pendingTextRef.current = null;
            setMessages((prev) => prev.filter((m) => !m.pending));
          }
          setLive("");
          if (["transcribing", "thinking", "hearing"].includes(phaseRef.current)) setPhaseBoth(listeningPhase());
          if (data.fallback === "text") setVoiceProblem(data.message as string);
        }
        setNotice(data.message as string);
        break;
      }
    }
  }, [sendRaw, addMessage, beginSpeech, browserSpeak, playWav, playBuffer, audioContext, finishSpeech, stopSpeaking,
      endedLocally, setPhaseBoth, listeningPhase, messages.length]);

  const handleRef = useRef(handleMessage);
  useEffect(() => { handleRef.current = handleMessage; }, [handleMessage]);

  const connect = useCallback(() => {
    if (!candidateId || !token) return;
    if (wsRef.current && wsRef.current.readyState <= WebSocket.OPEN) return;
    setConnection(reconnectsRef.current ? "reconnecting" : "connecting");
    const ws = new WebSocket(getWsUrl(candidateId));
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;
    ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token }));
    const onClosed = (code: number) => {
      if (wsRef.current !== ws) return;
      wsRef.current = null;
      utteranceRef.current = null; // an utterance cut by the disconnect is dropped, never half-sent
      vadRef.current?.cancel();
      const invalid = code === 4401 || code === 4404;
      if (finishedRef.current || invalid || code === 4409) {
        setConnection(code === 4409 ? "replaced" : "closed");
        if (invalid && !finishedRef.current) {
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
        setNotice("Connection lost. Refresh the page to continue. Your progress is saved.");
      }
    };
    ws.onmessage = (e) => {
      if (typeof e.data !== "string") return;
      const data = JSON.parse(e.data);
      // The server announces why it is closing: a proxy may drop the close frame, leaving only a late code 1006.
      if (data.type === "closing") {
        onClosed(Number(data.code));
        ws.close();
        return;
      }
      handleRef.current(data);
    };
    ws.onclose = (e) => onClosed(e.code);
  }, [candidateId, token]);

  useEffect(() => { connectRef.current = connect; }, [connect]);

  const loadHistory = useCallback(async () => {
    if (!candidateId || !token) return;
    const conv = await api.getOwnConversation(candidateId, token);
    setMessages(conv.messages.map((m, i) => ({
      id: `h${i}`, role: m.role === "candidate" ? "candidate" : "interviewer", content: m.content, kind: m.kind,
    })));
    if (conv.phase === "completed") endedLocally("completed", null);
    else if (conv.phase === "candidate_withdrawn") endedLocally("withdrawn", conv.termination_reason);
    else if (conv.phase === "consent_declined") endedLocally("declined", "consent_declined");
  }, [candidateId, token, endedLocally]);

  // ---- microphone ----

  const flushFrames = useCallback((force = false) => {
    const u = utteranceRef.current;
    if (!u || (!force && u.frames.length < SEND_FRAMES) || !u.frames.length) return;
    const total = u.frames.reduce((n, f) => n + f.length, 0);
    const out = new Int16Array(total);
    let off = 0;
    for (const f of u.frames) { out.set(f, off); off += f.length; }
    u.frames = [];
    sendRaw(out.buffer);
  }, [sendRaw]);

  const startMic = useCallback(async (existing?: MediaStream | null): Promise<boolean> => {
    if (vadRef.current) return true;
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
      setVoiceProblem("This browser cannot use a microphone here. Please type your answers.");
      return false;
    }
    let stream = existing ?? null;
    if (!stream?.getAudioTracks().some((t) => t.readyState === "live")) {
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
        });
      } catch (e) {
        const name = e instanceof DOMException ? e.name : "";
        setVoiceProblem(name === "NotAllowedError"
          ? "Microphone access is blocked. Allow it in your browser's site settings, or type your answers."
          : name === "NotFoundError" ? "No microphone was found. Connect one, or type your answers."
            : name === "NotReadableError" ? "The microphone is in use by another app (for example a video call). Close it and try again, or type your answers."
              : "The microphone could not be started. Check that this site may use it in your browser's site settings, or type your answers.");
        return false;
      }
    }
    micRef.current = stream;
    const vad = new MicVad({
      onStart(preRoll) {
        if (!sttAvailableRef.current) return;
        // Barge-in: the candidate is talking over the interviewer, so the interviewer stops.
        if (speechIdRef.current) {
          stopSpeaking();
          finishSpeech(true);
        }
        const id = crypto.randomUUID();
        utteranceRef.current = { id, frames: [...preRoll] };
        sendRaw({ type: "utterance_start", turn_id: id, sample_rate: TARGET_RATE });
        flushFrames(true);
        if (!["consent", "setup"].includes(phaseRef.current)) setPhaseBoth("hearing");
      },
      onFrame(frame) {
        const u = utteranceRef.current;
        if (!u) return;
        u.frames.push(frame);
        flushFrames();
      },
      onEnd() {
        const u = utteranceRef.current;
        if (!u) return;
        flushFrames(true);
        sendRaw({ type: "utterance_end", turn_id: u.id });
        utteranceRef.current = null;
        if (!["consent", "setup"].includes(phaseRef.current)) setPhaseBoth("transcribing");
      },
      onLevel(l) { setLevel(l); },
    });
    try {
      await vad.start(stream);
    } catch {
      setVoiceProblem("The microphone could not be started. You can type your answers.");
      return false;
    }
    vad.enabled = !finishedRef.current;
    vadRef.current = vad;
    setMicOn(true);
    return true;
  }, [sendRaw, flushFrames, stopSpeaking, finishSpeech, setPhaseBoth]);

  const stopMic = useCallback(async () => {
    const vad = vadRef.current;
    vadRef.current = null;
    if (utteranceRef.current) sendRaw({ type: "utterance_cancel", turn_id: utteranceRef.current.id });
    utteranceRef.current = null;
    await vad?.stop();
    setMicOn(false);
    setLevel(0);
  }, [sendRaw]);

  const setMute = useCallback((m: boolean) => {
    setMuted(m);
    if (vadRef.current) vadRef.current.enabled = !m && !finishedRef.current;
    if (m && utteranceRef.current) {
      sendRaw({ type: "utterance_cancel", turn_id: utteranceRef.current.id });
      utteranceRef.current = null;
      vadRef.current?.cancel();
    }
  }, [sendRaw]);

  // ---- actions ----

  const startSession = useCallback(() => {
    void audioContext().resume().catch(() => {});
    setPhaseBoth("consent");
    sendRaw({ type: "start_session" });
  }, [sendRaw, audioContext, setPhaseBoth]);

  const consentDecision = useCallback((decision: "granted" | "declined") => {
    sendRaw({ type: "consent_decision", decision });
  }, [sendRaw]);

  const startInterview = useCallback(() => {
    sendRaw({ type: "setup_status", ready: true });
    sendRaw({ type: "start_interview" });
    setPhaseBoth("thinking");
  }, [sendRaw, setPhaseBoth]);

  const sendTextAnswer = useCallback((text: string, correction = false) => {
    if (pendingTextRef.current || !text.trim()) return;
    const turn = { turn_id: crypto.randomUUID(), text: text.trim() };
    pendingTextRef.current = turn;
    addMessage({ role: "candidate", content: turn.text, pending: true });
    setNotice(null);
    if (sendRaw({ type: "candidate_answer", ...turn, correction })) {
      if (phaseRef.current !== "consent") setPhaseBoth("thinking");
    }
  }, [sendRaw, addMessage, setPhaseBoth]);

  /** Leave the interview: stops speech and the microphone at once; the server ends the attempt. */
  const withdraw = useCallback((reason: "candidate_requested_exit" | "consent_withdrawn" = "candidate_requested_exit") => {
    stopSpeaking();
    speechIdRef.current = null;
    setAudioPlaying(false);
    sendRaw({ type: "withdraw", reason });
    endedLocally("withdrawn", reason);
  }, [sendRaw, stopSpeaking, endedLocally]);

  const sendSignals = useCallback((signals: Record<string, boolean>) => {
    signalsRef.current = signals;
    sendRaw({ type: "proctoring_signal", ...signals });
  }, [sendRaw]);

  const clearVoiceProblem = useCallback(() => setVoiceProblem(null), []);
  // Stable identity: the recorder restarts (new segment) whenever this function changes.
  const micStream = useCallback(() => micRef.current, []);

  useEffect(() => {
    const ping = setInterval(() => sendRaw({ type: "ping" }), PING_MS);
    return () => {
      clearInterval(ping);
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
      finishedRef.current = true;
      wsRef.current?.close();
      void vadRef.current?.stop();
      micRef.current?.getTracks().forEach((t) => t.stop());
      void audioCtxRef.current?.close().catch(() => {});
      if (typeof window !== "undefined") window.speechSynthesis?.cancel();
    };
  }, [sendRaw]);

  return {
    connection, phase, messages, live, notice, voice, requiredSignals, missingSignals, consentGiven, disclosure,
    termination, micOn, muted, level, audioPlaying, voiceProblem, serverOffset,
    connect, loadHistory, startSession, consentDecision, startInterview, sendTextAnswer, withdraw, sendSignals,
    startMic, stopMic, setMute, replayQuestion, stopSpeaking, clearVoiceProblem, interviewerAudio,
    micStream,
    hasPendingTurn: () => pendingTextRef.current !== null,
  };
}
