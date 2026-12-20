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

type Upload = (kind: Kind, segment: number, seq: number, blob: Blob, mime: string, startedAt: string) => void;
type Complete = (kind: Kind, segment: number, finalSeq: number | null) => void;

function startRecorder(
  stream: MediaStream, kind: Kind, mimeType: string, bitrates: MediaRecorderOptions,
  upload: Upload, complete: Complete, serverOffset: number,
): MediaRecorder | null {
  let recorder: MediaRecorder;
  try {
    recorder = new MediaRecorder(stream, { ...(mimeType ? { mimeType } : {}), ...bitrates });
  } catch {
    return null;
  }
  const segment = Date.now();
  // Server-clock start time, so the reviewer's player lines up with transcript timestamps.
  const startedAt = String(Math.round(segment + serverOffset)); // epoch ms
  let seq = 0;
  recorder.ondataavailable = (e) => {
    if (e.data.size > 0) upload(kind, segment, seq++, e.data, recorder.mimeType || mimeType || e.data.type, startedAt);
  };
  // After the final chunk: tell the server the segment is finished (it checks every chunk arrived).
  recorder.onstop = () => setTimeout(() => complete(kind, segment, seq ? seq - 1 : null), 0);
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
  /** The microphone already opened for voice answers; reused so the browser asks only once. */
  mic?: () => MediaStream | null;
  serverOffset?: number;
}) {
  const { candidateId, token, active, camera, screen, interviewerAudio, mic, serverOffset = 0 } = opts;
  const [recording, setRecording] = useState(false);
  const [failed, setFailed] = useState(0);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const micRef = useRef<MediaStream | null>(null);

  // One upload at a time, in order, with bounded retries.
  const [stopped, setStopped] = useState<string | null>(null);
  const uploadRef = useRef<Upload>((kind, segment, seq, blob, mime, startedAt) => {
    queue.current = queue.current.then(async () => {
      for (let attempt = 0; attempt <= MAX_RETRIES; attempt++) {
        try {
          await api.uploadRecordingChunk(candidateId, token, kind, segment, seq, blob, mime, startedAt);
          return;
        } catch (e) {
          const status = (e as { status?: number }).status;
          // 403/409/410: consent withdrawn or the interview ended; the server refuses further media.
          if (status === 403 || status === 409 || status === 410) {
            setStopped("The recording has stopped.");
            return;
          }
          if (status && status >= 400 && status < 500 && status !== 429) break; // not retryable
          await new Promise((r) => setTimeout(r, 1000 * 2 ** attempt));
        }
      }
      setFailed((n) => n + 1);
    });
  });
  const completeRef = useRef<Complete>((kind, segment, finalSeq) => {
    // Runs after every queued chunk, so the server can tell a complete recording from a partial one.
    queue.current = queue.current.then(() =>
      api.completeRecording(candidateId, token, kind, segment, finalSeq).then(() => undefined).catch(() => undefined));
  });

  // Camera + mixed conversation audio.
  useEffect(() => {
    if (!active || typeof MediaRecorder === "undefined") return;
    let cancelled = false;
    let recorder: MediaRecorder | null = null;
    const ctx = new AudioContext();
    void (async () => {
      if (!micRef.current) micRef.current = mic?.() ?? null;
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
        ? startRecorder(stream, "session", pick(VIDEO_TYPES), { videoBitsPerSecond: VIDEO_BPS, audioBitsPerSecond: AUDIO_BPS }, uploadRef.current, completeRef.current, serverOffset)
        : startRecorder(stream, "session", pick(AUDIO_TYPES), { audioBitsPerSecond: AUDIO_BPS }, uploadRef.current, completeRef.current, serverOffset);
      setRecording(!!recorder);
    })();
    return () => {
      cancelled = true;
      if (recorder && recorder.state !== "inactive") recorder.stop(); // flushes the final chunk
      setRecording(false);
      setTimeout(() => void ctx.close().catch(() => {}), 1000);
    };
  }, [active, camera, interviewerAudio, mic, serverOffset]);

  // Shared screen.
  useEffect(() => {
    if (!active || !screen || typeof MediaRecorder === "undefined") return;
    const tracks = screen.getVideoTracks().filter((t) => t.readyState === "live");
    if (!tracks.length) return;
    const recorder = startRecorder(new MediaStream(tracks), "screen", pick(SCREEN_TYPES), { videoBitsPerSecond: SCREEN_BPS }, uploadRef.current, completeRef.current, serverOffset);
    return () => {
      if (recorder && recorder.state !== "inactive") recorder.stop();
    };
  }, [active, screen, serverOffset]);

  // Release our own microphone once the interview is over (a shared one is released by its owner).
  useEffect(() => {
    if (active) return;
    if (micRef.current && micRef.current !== mic?.()) micRef.current.getTracks().forEach((t) => t.stop());
    micRef.current = null;
  }, [active, mic]);

  return { recording, failedChunks: failed, stoppedReason: stopped };
}
