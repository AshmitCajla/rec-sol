"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { getWsUrl } from "@/lib/api";

interface Message {
  role: "interviewer" | "candidate" | "system";
  content: string;
  timestamp: string;
}

type InterviewState =
  | "connecting"
  | "connected"
  | "interviewing"
  | "listening"
  | "processing"
  | "completed"
  | "error"
  | "disconnected";

export function useVoiceInterview(candidateId: string) {
  const [state, setState] = useState<InterviewState>("connecting");
  const [messages, setMessages] = useState<Message[]>([]);
  const [isRecording, setIsRecording] = useState(false);
  const [currentTranscript, setCurrentTranscript] = useState("");
  const [audioPlaying, setAudioPlaying] = useState(false);

  const wsRef = useRef<WebSocket | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const reconnectAttempts = useRef(0);
  const audioContextRef = useRef<AudioContext | null>(null);

  const stateRef = useRef<InterviewState>("connecting");

  const setStateAndRef = useCallback((s: InterviewState) => {
    stateRef.current = s;
    setState(s);
  }, []);

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return;

    const ws = new WebSocket(getWsUrl(candidateId));
    wsRef.current = ws;

    ws.onopen = () => {
      setStateAndRef("connected");
      reconnectAttempts.current = 0;
    };

    ws.onmessage = (event) => {
      const data = JSON.parse(event.data);

      switch (data.type) {
        case "connected":
          setStateAndRef("connected");
          break;

        case "interviewer_message":
          setMessages((prev) => {
            const lastMsg = prev[prev.length - 1];
            if (lastMsg?.role === "interviewer" && lastMsg.content === data.text) {
              return prev;
            }
            return [
              ...prev,
              {
                role: "interviewer",
                content: data.text,
                timestamp: new Date().toISOString(),
              },
            ];
          });
          setStateAndRef(data.state === "completed" ? "completed" : "listening");

          if (data.audio) {
            playAudio(data.audio, data.text);
          } else if (data.text) {
            speakWithBrowserTTS(data.text);
          }
          break;

        case "transcription":
          setCurrentTranscript(data.text);
          setMessages((prev) => {
            const lastMsg = prev[prev.length - 1];
            if (lastMsg?.role === "candidate" && lastMsg.content === data.text) {
              return prev;
            }
            return [
              ...prev,
              {
                role: "candidate",
                content: data.text,
                timestamp: new Date().toISOString(),
              },
            ];
          });
          break;

        case "processing":
          setStateAndRef("processing");
          break;

        case "generating_evaluation":
          setStateAndRef("processing");
          break;

        case "interview_complete":
          setStateAndRef("completed");
          break;

        case "error":
          console.error("WS error:", data.message);
          break;

        case "pong":
          break;
      }
    };

    ws.onclose = () => {
      if (stateRef.current !== "completed") {
        setStateAndRef("disconnected");
        if (reconnectAttempts.current < 5) {
          reconnectAttempts.current++;
          setTimeout(connect, 2000 * reconnectAttempts.current);
        }
      }
    };

    ws.onerror = () => setStateAndRef("error");
  }, [candidateId, setStateAndRef, playAudio, speakWithBrowserTTS]);

  const startInterview = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ type: "start_interview" }));
    setStateAndRef("interviewing");
  }, [setStateAndRef]);

  const startRecording = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mediaRecorder = new MediaRecorder(stream, { mimeType: "audio/webm" });
      mediaRecorderRef.current = mediaRecorder;
      audioChunksRef.current = [];

      mediaRecorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data);
      };

      mediaRecorder.onstop = async () => {
        const blob = new Blob(audioChunksRef.current, { type: "audio/webm" });
        const reader = new FileReader();
        reader.onloadend = () => {
          const base64 = (reader.result as string).split(",")[1];
          wsRef.current?.send(
            JSON.stringify({
              type: "candidate_answer",
              audio: base64,
              turn_id: crypto.randomUUID(),
            })
          );
          setStateAndRef("processing");
        };
        reader.readAsDataURL(blob);
        stream.getTracks().forEach((t) => t.stop());
      };

      mediaRecorder.start();
      setIsRecording(true);
      setStateAndRef("listening");
    } catch (err) {
      console.error("Mic access failed:", err);
    }
  }, [setStateAndRef]);

  const stopRecording = useCallback(() => {
    mediaRecorderRef.current?.stop();
    setIsRecording(false);
  }, []);

  const sendTextAnswer = useCallback((text: string) => {
    wsRef.current?.send(
      JSON.stringify({
        type: "candidate_answer",
        text,
        turn_id: crypto.randomUUID(),
      })
    );
    setMessages((prev) => [
      ...prev,
      { role: "candidate", content: text, timestamp: new Date().toISOString() },
    ]);
    setStateAndRef("processing");
  }, [setStateAndRef]);

  const endInterview = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ type: "end_interview" }));
  }, []);

  const speakWithBrowserTTS = useCallback((text: string) => {
    if (typeof window === "undefined" || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.0;
    utterance.pitch = 1.0;
    utterance.volume = 1.0;
    const voices = window.speechSynthesis.getVoices();
    const preferred = voices.find(
      (v) => v.lang.startsWith("en") && (v.name.includes("Google") || v.name.includes("Samantha") || v.name.includes("Daniel"))
    ) || voices.find((v) => v.lang.startsWith("en"));
    if (preferred) utterance.voice = preferred;
    utterance.onstart = () => setAudioPlaying(true);
    utterance.onend = () => setAudioPlaying(false);
    utterance.onerror = () => setAudioPlaying(false);
    window.speechSynthesis.speak(utterance);
  }, []);

  const playAudio = useCallback((base64Audio: string, text?: string) => {
    try {
      const binary = atob(base64Audio);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);

      if (!audioContextRef.current) {
        audioContextRef.current = new AudioContext();
      }
      const ctx = audioContextRef.current;

      ctx.decodeAudioData(bytes.buffer, (buffer) => {
        const source = ctx.createBufferSource();
        source.buffer = buffer;
        source.connect(ctx.destination);
        setAudioPlaying(true);
        source.onended = () => setAudioPlaying(false);
        source.start(0);
      }, () => {
        if (text) speakWithBrowserTTS(text);
      });
    } catch (err) {
      console.error("Audio playback failed:", err);
      if (text) speakWithBrowserTTS(text);
      else setAudioPlaying(false);
    }
  }, [speakWithBrowserTTS]);

  const disconnect = useCallback(() => {
    wsRef.current?.close();
    wsRef.current = null;
  }, []);

  useEffect(() => {
    const interval = setInterval(() => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "ping" }));
      }
    }, 30000);
    return () => {
      clearInterval(interval);
      wsRef.current?.close();
      audioContextRef.current?.close();
    };
  }, []);

  return {
    state,
    messages,
    isRecording,
    currentTranscript,
    audioPlaying,
    connect,
    startInterview,
    startRecording,
    stopRecording,
    sendTextAnswer,
    endInterview,
    disconnect,
  };
}
