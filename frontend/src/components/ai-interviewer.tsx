"use client";

import { useEffect, useRef, useState } from "react";

export type InterviewerState = "idle" | "listening" | "hearing" | "thinking" | "speaking" | "waiting" | "error";

/**
 * Animated AI interviewer (pure SVG + CSS, no assets).
 *
 * - speaking: the mouth follows the loudness of the interviewer's own audio when it is available (server TTS is
 *   tapped through `audioStream`); with the browser's built-in voice, which cannot be tapped, it falls back to a
 *   gentle rhythmic animation. Either way it is approximate lip movement, not lip-sync.
 * - hearing: sound waves follow the candidate's microphone level.
 * - listening/waiting: calm breathing with an "ear" indicator; thinking: orbiting dots; error: amber, still.
 * Respects prefers-reduced-motion.
 */
export function AiInterviewer({ state, micLevel = 0, audioStream, size = 168, label }: {
  state: InterviewerState; micLevel?: number; audioStream?: () => MediaStream | null; size?: number; label?: string;
}) {
  const mouth = useSpeechLevel(state === "speaking" ? audioStream : undefined);
  const [blink, setBlink] = useState(false);
  useEffect(() => {
    let t: ReturnType<typeof setTimeout>;
    const loop = () => { t = setTimeout(() => { setBlink(true); setTimeout(() => setBlink(false), 140); loop(); }, 2600 + Math.random() * 2600); };
    loop();
    return () => clearTimeout(t);
  }, []);

  const speaking = state === "speaking";
  const hearing = state === "hearing";
  const thinking = state === "thinking";
  const error = state === "error";
  const accent = error ? "#f59e0b" : speaking ? "#38bdf8" : hearing ? "#34d399" : thinking ? "#a78bfa" : "#94a3b8";
  // Mouth opening 0..1: measured when we can, otherwise animated by CSS (class rs-talk).
  const open = speaking ? (mouth.measured ? Math.min(1, mouth.level * 9) : null) : 0;
  const wave = Math.min(1, Math.sqrt(micLevel) * 6);

  return (
    <div className="relative flex flex-col items-center select-none" style={{ width: size }} role="img"
      aria-label={label ?? `AI interviewer, ${state === "hearing" ? "hearing you" : state}`}>
      <div className="relative" style={{ width: size, height: size }}>
        {/* halo */}
        <div className={`absolute inset-0 rounded-full transition-all duration-500 ${speaking ? "rs-halo" : ""}`}
          style={{ background: `radial-gradient(circle, ${accent}33 0%, transparent 68%)`, transform: `scale(${hearing ? 1 + wave * 0.18 : 1})` }} />
        {/* listening waves */}
        {(hearing || state === "listening" || state === "waiting") && (
          <svg viewBox="0 0 200 200" className="absolute inset-0" aria-hidden>
            {[0, 1, 2].map((i) => (
              <circle key={i} cx="100" cy="104" r={70 + i * 11 + (hearing ? wave * 8 : 0)} fill="none" stroke={accent}
                strokeOpacity={hearing ? 0.45 - i * 0.12 : 0.16 - i * 0.04} strokeWidth="2"
                className={hearing ? "" : "rs-ripple"} style={{ animationDelay: `${i * 0.6}s`, transformOrigin: "100px 104px" }} />
            ))}
          </svg>
        )}
        <svg viewBox="0 0 200 200" className={`absolute inset-0 ${state === "idle" || state === "listening" || state === "waiting" ? "rs-breathe" : ""}`} aria-hidden>
          <defs>
            <linearGradient id="rs-head" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#334155" /><stop offset="1" stopColor="#1e293b" /></linearGradient>
            <linearGradient id="rs-face" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#0f172a" /><stop offset="1" stopColor="#020617" /></linearGradient>
          </defs>
          {/* antenna */}
          <line x1="100" y1="44" x2="100" y2="28" stroke="#475569" strokeWidth="4" strokeLinecap="round" />
          <circle cx="100" cy="24" r="6" fill={accent} className={thinking ? "rs-pulse" : ""} />
          {/* ears / side lights */}
          <rect x="34" y="86" width="12" height="36" rx="6" fill="#475569" />
          <rect x="154" y="86" width="12" height="36" rx="6" fill="#475569" />
          <rect x="37" y="96" width="6" height="16" rx="3" fill={hearing || state === "listening" ? accent : "#64748b"} />
          <rect x="157" y="96" width="6" height="16" rx="3" fill={hearing || state === "listening" ? accent : "#64748b"} />
          {/* head */}
          <rect x="44" y="44" width="112" height="112" rx="34" fill="url(#rs-head)" stroke="#475569" strokeWidth="2" />
          <rect x="56" y="60" width="88" height="74" rx="22" fill="url(#rs-face)" />
          {/* eyes */}
          {thinking ? (
            <g>
              <path d="M74 92 q8 -8 16 0" stroke={accent} strokeWidth="5" fill="none" strokeLinecap="round" />
              <path d="M110 92 q8 -8 16 0" stroke={accent} strokeWidth="5" fill="none" strokeLinecap="round" />
            </g>
          ) : (
            <g>
              <ellipse cx="82" cy="92" rx="8" ry={blink || error ? 1.5 : 8} fill={accent} style={{ transition: "ry 80ms" }} />
              <ellipse cx="118" cy="92" rx="8" ry={blink || error ? 1.5 : 8} fill={accent} style={{ transition: "ry 80ms" }} />
              {!error && <><circle cx="85" cy="89" r="2.2" fill="#fff" opacity=".8" /><circle cx="121" cy="89" r="2.2" fill="#fff" opacity=".8" /></>}
            </g>
          )}
          {/* mouth */}
          {speaking ? (
            open === null
              ? <rect x="84" y="110" width="32" height="12" rx="6" fill={accent} className="rs-talk" style={{ transformOrigin: "100px 116px" }} />
              : <rect x="84" y={116 - (2 + open * 9)} width="32" height={4 + open * 18} rx="6" fill={accent} />
          ) : error ? (
            <path d="M86 118 q14 -6 28 0" stroke={accent} strokeWidth="4" fill="none" strokeLinecap="round" />
          ) : (
            <path d={hearing ? "M86 114 q14 8 28 0" : "M86 114 q14 6 28 0"} stroke={accent} strokeWidth="4" fill="none" strokeLinecap="round" />
          )}
          {/* thinking dots */}
          {thinking && [0, 1, 2].map((i) => <circle key={i} cx={86 + i * 14} cy="146" r="3.5" fill={accent} className="rs-dot" style={{ animationDelay: `${i * 0.18}s` }} />)}
        </svg>
      </div>
      <style>{`
        @keyframes rs-breathe { 0%,100% { transform: translateY(0) } 50% { transform: translateY(-3px) } }
        @keyframes rs-ripple { 0% { opacity: 0; transform: scale(.9) } 40% { opacity: 1 } 100% { opacity: 0; transform: scale(1.08) } }
        @keyframes rs-talk { 0%,100% { transform: scaleY(.35) } 30% { transform: scaleY(1.3) } 60% { transform: scaleY(.6) } 80% { transform: scaleY(1.1) } }
        @keyframes rs-dot { 0%,100% { transform: translateY(0); opacity:.4 } 50% { transform: translateY(-5px); opacity:1 } }
        @keyframes rs-pulse { 0%,100% { opacity: .45 } 50% { opacity: 1 } }
        @keyframes rs-halo { 0%,100% { opacity: .75 } 50% { opacity: 1 } }
        .rs-breathe { animation: rs-breathe 4s ease-in-out infinite }
        .rs-ripple { animation: rs-ripple 2.4s ease-out infinite }
        .rs-talk { animation: rs-talk .42s ease-in-out infinite }
        .rs-dot { animation: rs-dot .9s ease-in-out infinite }
        .rs-pulse { animation: rs-pulse 1.1s ease-in-out infinite }
        .rs-halo { animation: rs-halo 1.6s ease-in-out infinite }
        @media (prefers-reduced-motion: reduce) { .rs-breathe,.rs-ripple,.rs-talk,.rs-dot,.rs-pulse,.rs-halo { animation: none !important } }
      `}</style>
    </div>
  );
}

/** Loudness of the interviewer's audio stream (RMS, ~30 fps). measured=false until real signal is seen. */
function useSpeechLevel(getStream?: () => MediaStream | null) {
  const [state, setState] = useState({ level: 0, measured: false });
  const raf = useRef<number | null>(null);
  useEffect(() => {
    if (!getStream || typeof AudioContext === "undefined") return;
    const stream = getStream();
    if (!stream || stream.getAudioTracks().length === 0) return;
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    src.connect(analyser);
    const buf = new Float32Array(analyser.fftSize);
    let last = 0;
    let seen = false;
    const tick = (t: number) => {
      raf.current = requestAnimationFrame(tick);
      if (t - last < 33) return;
      last = t;
      analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
      const rms = Math.sqrt(sum / buf.length);
      if (rms > 0.004) seen = true;
      setState({ level: rms, measured: seen });
    };
    raf.current = requestAnimationFrame(tick);
    return () => {
      if (raf.current !== null) cancelAnimationFrame(raf.current);
      src.disconnect();
      void ctx.close();
      setState({ level: 0, measured: false });
    };
  }, [getStream]);
  return state;
}
