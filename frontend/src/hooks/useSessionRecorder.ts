"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";

// Records the whole interview for the hiring team (disclosed on the consent screen):
//   "session": the camera video (when the camera is used) plus one mixed audio track of the candidate's
//              microphone and the AI interviewer's voice;
//   "screen":  the shared screen (strict mode).
// Chunks are uploaded every few seconds, so a crash or closed tab loses at most the last few seconds.
// A camera restart or page reload starts a new segment.

const TIMESLICE_MS = 5000;
const VIDEO_BPS = 250_000;
const SCREEN_BPS = 600_000;
const AUDIO_BPS = 48_000;
const MAX_RETRIES = 4;

function pick(candidates: string[]): string {
  if (typeof MediaRecorder === "undefined") return "";
  return candidates.find((m) => MediaRecorder.isTypeSupported(m)) ?? "";
}

const VIDEO_TYPES = ["video/webm;codecs=vp8,opus", "video/webm;codecs=vp9,opus", "video/webm", "video/mp4"];
const SCREEN_TYPES = ["video/webm;codecs=vp8", "video/webm", "video/mp4"];
const AUDIO_TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];

type Kind = "session" | "screen";

function startRecorder(
  stream: MediaStream, kind: Kind, mimeType: string, bitrates: MediaRecorderOptions,
  upload: (kind: Kind, segment: number, seq: number, blob: Blob, mime: string) => void,
): MediaRecorder | null {
  let recorder: MediaRecorder;
  try {
    recorder = new MediaRecorder(stream, { ...(mimeType ? { mimeType } : {}), ...bitrates });
  } catch {
    return null;
  }
  const segment = Date.now();
  let seq = 0;
  recorder.ondataavailable = (e) => {
    if (e.data.size > 0) upload(kind, segment, seq++, e.data, recorder.mimeType || mimeType || e.data.type);
  };
  recorder.start(TIMESLICE_MS);
  return recorder;
}

export function useSessionRecorder(opts: {
  candidateId: string;
  token: string;
  active: boolean;
  camera: MediaStream | null;
  screen: MediaStream | null;
  interviewerAudio: () => MediaStream | null;
}) {
  const { candidateId, token, active, camera, screen, interviewerAudio } = opts;
  const [recording, setRecording] = useState(false);
  const [failed, setFailed] = useState(0);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const micRef = useRef<MediaStream | null>(null);

  // One upload at a time, in order, with bounded retries.
  const uploadRef = useRef((kind: Kind, segment: number, seq: number, blob: Blob, mime: string) => {
    queue.current = queue.current.then(async () => {
      for (let attempt = 0; attempt <= MAX_RETRIES; attempt++) {
        try {
          await api.uploadRecordingChunk(candidateId, token, kind, segment, seq, blob, mime);
          return;
        } catch (e) {
          const status = (e as { status?: number }).status;
          if (status && status >= 400 && status < 500 && status !== 429) break; // not retryable
          await new Promise((r) => setTimeout(r, 1000 * 2 ** attempt));
        }
      }
      setFailed((n) => n + 1);
    });
  });

  // Camera + mixed conversation audio.
  useEffect(() => {
    if (!active || typeof MediaRecorder === "undefined") return;
    let cancelled = false;
    let recorder: MediaRecorder | null = null;
    const ctx = new AudioContext();
    void (async () => {
      if (!micRef.current) {
        try {
          micRef.current = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
        } catch {
          micRef.current = null; // text-only candidate: the interviewer's voice and the camera are still recorded
        }
      }
      if (cancelled) return;
      await ctx.resume().catch(() => {});
      const mix = ctx.createMediaStreamDestination();
      if (micRef.current?.getAudioTracks().length) ctx.createMediaStreamSource(micRef.current).connect(mix);
      const ai = interviewerAudio();
      if (ai?.getAudioTracks().length) ctx.createMediaStreamSource(ai).connect(mix);
      const video = camera?.getVideoTracks().filter((t) => t.readyState === "live") ?? [];
      const stream = new MediaStream([...video, ...mix.stream.getAudioTracks()]);
      recorder = video.length
        ? startRecorder(stream, "session", pick(VIDEO_TYPES), { videoBitsPerSecond: VIDEO_BPS, audioBitsPerSecond: AUDIO_BPS }, uploadRef.current)
        : startRecorder(stream, "session", pick(AUDIO_TYPES), { audioBitsPerSecond: AUDIO_BPS }, uploadRef.current);
      setRecording(!!recorder);
    })();
    return () => {
      cancelled = true;
      if (recorder && recorder.state !== "inactive") recorder.stop(); // flushes the final chunk
      setRecording(false);
      setTimeout(() => void ctx.close().catch(() => {}), 1000);
    };
  }, [active, camera, interviewerAudio]);

  // Shared screen.
  useEffect(() => {
    if (!active || !screen || typeof MediaRecorder === "undefined") return;
    const tracks = screen.getVideoTracks().filter((t) => t.readyState === "live");
    if (!tracks.length) return;
    const recorder = startRecorder(new MediaStream(tracks), "screen", pick(SCREEN_TYPES), { videoBitsPerSecond: SCREEN_BPS }, uploadRef.current);
    return () => {
      if (recorder && recorder.state !== "inactive") recorder.stop();
    };
  }, [active, screen]);

  // Release the microphone once the interview is over.
  useEffect(() => {
    if (active) return;
    micRef.current?.getTracks().forEach((t) => t.stop());
    micRef.current = null;
  }, [active]);

  return { recording, failedChunks: failed };
}
