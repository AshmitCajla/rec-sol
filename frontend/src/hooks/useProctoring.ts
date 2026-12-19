"use client";

import { useState, useRef, useCallback, useEffect } from "react";

export type ViolationType =
  | "tab_hidden"
  | "window_blur"
  | "camera_off"
  | "screen_share_stopped"
  | "copy_attempt"
  | "paste_attempt"
  | "right_click"
  | "dev_tools"
  | "multiple_screens";

interface Violation {
  type: ViolationType;
  timestamp: string;
  details?: string;
}

interface ProctoringState {
  cameraReady: boolean;
  screenShareReady: boolean;
  cameraStream: MediaStream | null;
  screenStream: MediaStream | null;
  violations: Violation[];
  violationCount: number;
  setupComplete: boolean;
  setupError: string | null;
}

export function useProctoring(candidateId: string, apiUrl: string) {
  const [state, setState] = useState<ProctoringState>({
    cameraReady: false,
    screenShareReady: false,
    cameraStream: null,
    screenStream: null,
    violations: [],
    violationCount: 0,
    setupComplete: false,
    setupError: null,
  });

  const cameraStreamRef = useRef<MediaStream | null>(null);
  const screenStreamRef = useRef<MediaStream | null>(null);
  const violationCountRef = useRef(0);
  const activeRef = useRef(false);

  const logViolation = useCallback(
    (type: ViolationType, details?: string) => {
      const violation: Violation = {
        type,
        timestamp: new Date().toISOString(),
        details,
      };
      violationCountRef.current += 1;
      setState((prev) => ({
        ...prev,
        violations: [...prev.violations, violation],
        violationCount: violationCountRef.current,
      }));

      fetch(`${apiUrl}/api/candidates/${candidateId}/violations`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(violation),
      }).catch(() => {});
    },
    [candidateId, apiUrl]
  );

  const startCamera = useCallback(async (): Promise<MediaStream> => {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 320 }, height: { ideal: 240 }, facingMode: "user" },
      audio: false,
    });
    cameraStreamRef.current = stream;
    setState((prev) => ({ ...prev, cameraReady: true, cameraStream: stream }));

    stream.getVideoTracks().forEach((track) => {
      track.onended = () => {
        if (activeRef.current) {
          logViolation("camera_off", "Camera was turned off during interview");
          setState((prev) => ({ ...prev, cameraReady: false, cameraStream: null }));
        }
      };
      track.onmute = () => {
        if (activeRef.current) {
          logViolation("camera_off", "Camera was muted during interview");
        }
      };
    });

    return stream;
  }, [logViolation]);

  const startScreenShare = useCallback(async (): Promise<MediaStream> => {
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: {
        displaySurface: "monitor",
      } as MediaTrackConstraints,
      audio: false,
    });

    const videoTrack = stream.getVideoTracks()[0];
    const settings = videoTrack.getSettings() as MediaTrackSettings & { displaySurface?: string };
    if (settings.displaySurface && settings.displaySurface !== "monitor") {
      stream.getTracks().forEach((t) => t.stop());
      throw new Error("ENTIRE_SCREEN_REQUIRED");
    }

    screenStreamRef.current = stream;
    setState((prev) => ({ ...prev, screenShareReady: true, screenStream: stream }));

    stream.getVideoTracks().forEach((track) => {
      track.onended = () => {
        if (activeRef.current) {
          logViolation("screen_share_stopped", "Screen sharing was stopped");
          setState((prev) => ({ ...prev, screenShareReady: false, screenStream: null }));
        }
      };
    });

    return stream;
  }, [logViolation]);

  const setup = useCallback(async () => {
    try {
      setState((prev) => ({ ...prev, setupError: null }));
      await startCamera();
      await startScreenShare();
      activeRef.current = true;
      setState((prev) => ({ ...prev, setupComplete: true }));
    } catch (err) {
      const msg =
        err instanceof Error && err.message === "ENTIRE_SCREEN_REQUIRED"
          ? "You must share your ENTIRE SCREEN (not a window or tab). Please try again."
          : err instanceof Error
            ? err.message
            : "Failed to set up proctoring. Camera and screen sharing are required.";
      setState((prev) => ({ ...prev, setupError: msg }));
      throw err;
    }
  }, [startCamera, startScreenShare]);

  const cleanup = useCallback(() => {
    activeRef.current = false;
    cameraStreamRef.current?.getTracks().forEach((t) => t.stop());
    screenStreamRef.current?.getTracks().forEach((t) => t.stop());
    cameraStreamRef.current = null;
    screenStreamRef.current = null;
    setState((prev) => ({
      ...prev,
      cameraReady: false,
      screenShareReady: false,
      cameraStream: null,
      screenStream: null,
    }));
  }, []);

  useEffect(() => {
    if (!activeRef.current) return;

    const handleVisibility = () => {
      if (document.hidden) {
        logViolation("tab_hidden", "Candidate switched to another tab");
      }
    };

    const handleBlur = () => {
      logViolation("window_blur", "Interview window lost focus");
    };

    const handleCopy = (e: ClipboardEvent) => {
      e.preventDefault();
      logViolation("copy_attempt", "Attempted to copy content");
    };

    const handlePaste = (e: ClipboardEvent) => {
      e.preventDefault();
      logViolation("paste_attempt", "Attempted to paste content");
    };

    const handleContextMenu = (e: MouseEvent) => {
      e.preventDefault();
      logViolation("right_click", "Right-click attempted");
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        (e.key === "F12") ||
        (e.ctrlKey && e.shiftKey && (e.key === "I" || e.key === "J" || e.key === "C")) ||
        (e.metaKey && e.altKey && (e.key === "I" || e.key === "J" || e.key === "C"))
      ) {
        e.preventDefault();
        logViolation("dev_tools", "Attempted to open developer tools");
      }
    };

    document.addEventListener("visibilitychange", handleVisibility);
    window.addEventListener("blur", handleBlur);
    document.addEventListener("copy", handleCopy);
    document.addEventListener("paste", handlePaste);
    document.addEventListener("contextmenu", handleContextMenu);
    document.addEventListener("keydown", handleKeyDown);

    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      window.removeEventListener("blur", handleBlur);
      document.removeEventListener("copy", handleCopy);
      document.removeEventListener("paste", handlePaste);
      document.removeEventListener("contextmenu", handleContextMenu);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [logViolation, state.setupComplete]);

  useEffect(() => {
    return () => {
      cleanup();
    };
  }, [cleanup]);

  return {
    ...state,
    setup,
    cleanup,
    logViolation,
  };
}
