// Hands-free microphone capture: 16 kHz PCM16 frames plus a simple energy-based voice activity detector.
//
// This is not a neural VAD. It tracks the background noise level and treats sustained energy well above it as
// speech, so steady noise (a fan) is ignored but a loud TV or a second speaker will be heard as speech. The
// server never trusts it: empty or tiny utterances are rejected there, and nothing is ever invented as text.

export const TARGET_RATE = 16000;
const FRAME_MS = 20;
const FRAME = (TARGET_RATE * FRAME_MS) / 1000; // 320 samples

export interface VadOptions {
  /** Silence after speech that ends the turn. */
  endSilenceMs: number;
  /** Speech needed before a turn starts (filters clicks and coughs). */
  startSpeechMs: number;
  /** Speech needed to interrupt the interviewer (higher, so its own echo does not cut it off). */
  bargeInSpeechMs: number;
  maxUtteranceMs: number;
  preRollMs: number;
}

export const DEFAULT_VAD: VadOptions = {
  endSilenceMs: 1400, startSpeechMs: 120, bargeInSpeechMs: 260, maxUtteranceMs: 120_000, preRollMs: 300,
};

export interface VadEvents {
  onStart(preRoll: Int16Array[]): void;
  onFrame(frame: Int16Array): void;
  onEnd(reason: "silence" | "max_length"): void;
  onLevel?(level: number): void;
}

const WORKLET = `
class Tap extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) this.port.postMessage(ch.slice(0));
    return true;
  }
}
registerProcessor("rs-tap", Tap);
`;

/** Linear-interpolation resampler from the context rate to 16 kHz, streaming. */
class Resampler {
  private pos = 0;
  private last = 0;
  constructor(private readonly ratio: number) {}
  push(input: Float32Array): Float32Array {
    // combined[0] is the last sample of the previous block, so interpolation is continuous across blocks.
    const combined = new Float32Array(input.length + 1);
    combined[0] = this.last;
    combined.set(input, 1);
    const out: number[] = [];
    let pos = this.pos;
    while (pos < combined.length - 1) {
      const i = Math.floor(pos);
      const frac = pos - i;
      out.push(combined[i] + (combined[i + 1] - combined[i]) * frac);
      pos += this.ratio;
    }
    this.pos = pos - (combined.length - 1);
    this.last = input[input.length - 1] ?? this.last;
    return Float32Array.from(out);
  }
}

function toPcm16(f: Float32Array): Int16Array {
  const out = new Int16Array(f.length);
  for (let i = 0; i < f.length; i++) {
    const s = Math.max(-1, Math.min(1, f[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

function rms(f: Int16Array): number {
  let sum = 0;
  for (let i = 0; i < f.length; i++) sum += (f[i] / 32768) ** 2;
  return Math.sqrt(sum / f.length);
}

export class MicVad {
  private ctx: AudioContext | null = null;
  private node: AudioNode | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private resampler: Resampler | null = null;
  private pending = new Float32Array(0);
  private noise = 0.004;
  private speaking = false;
  private speechMs = 0;
  private silenceMs = 0;
  private utteranceMs = 0;
  private preRoll: Int16Array[] = [];
  /** When false, frames are dropped (muted, or not the candidate's turn yet). */
  enabled = false;
  /** Raised while the interviewer is talking: a turn needs more sustained speech (barge-in). */
  interviewerSpeaking = false;

  constructor(private readonly events: VadEvents, private readonly opts: VadOptions = DEFAULT_VAD) {}

  get active(): boolean {
    return this.speaking;
  }

  async start(stream: MediaStream): Promise<void> {
    const ctx = new AudioContext();
    this.ctx = ctx;
    await ctx.resume().catch(() => {});
    this.resampler = new Resampler(ctx.sampleRate / TARGET_RATE);
    this.source = ctx.createMediaStreamSource(stream);
    const onSamples = (samples: Float32Array) => this.feed(samples);
    if (ctx.audioWorklet) {
      const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
      try {
        await ctx.audioWorklet.addModule(url);
        const node = new AudioWorkletNode(ctx, "rs-tap");
        node.port.onmessage = (e) => onSamples(e.data as Float32Array);
        this.source.connect(node);
        this.node = node;
        return;
      } catch {
        /* fall through to ScriptProcessor */
      } finally {
        URL.revokeObjectURL(url);
      }
    }
    const sp = ctx.createScriptProcessor(2048, 1, 1);
    sp.onaudioprocess = (e) => onSamples(e.inputBuffer.getChannelData(0).slice(0));
    this.source.connect(sp);
    sp.connect(ctx.destination); // ScriptProcessor only runs when connected; it outputs silence
    this.node = sp;
  }

  /** Abandon the utterance in progress without sending it (e.g. the interview ended). */
  cancel(): void {
    this.speaking = false;
    this.speechMs = this.silenceMs = this.utteranceMs = 0;
    this.preRoll = [];
  }

  async stop(): Promise<void> {
    this.cancel();
    this.enabled = false;
    try {
      this.source?.disconnect();
      this.node?.disconnect();
    } catch { /* already disconnected */ }
    await this.ctx?.close().catch(() => {});
    this.ctx = null;
  }

  private feed(samples: Float32Array): void {
    if (!this.resampler) return;
    const res = this.resampler.push(samples);
    const merged = new Float32Array(this.pending.length + res.length);
    merged.set(this.pending);
    merged.set(res, this.pending.length);
    let off = 0;
    while (merged.length - off >= FRAME) {
      this.frame(toPcm16(merged.subarray(off, off + FRAME)));
      off += FRAME;
    }
    this.pending = merged.slice(off);
  }

  private frame(pcm: Int16Array): void {
    const level = rms(pcm);
    this.events.onLevel?.(level);
    if (!this.enabled) {
      if (this.speaking) this.finish("silence");
      this.noise = this.noise * 0.95 + level * 0.05;
      return;
    }
    const factor = this.interviewerSpeaking ? 4.5 : 3;
    const threshold = Math.max(this.noise * factor, this.interviewerSpeaking ? 0.03 : 0.015);
    const voiced = level > threshold;
    if (!this.speaking) {
      // Track background noise only while nobody is talking.
      if (!voiced) this.noise = Math.min(0.05, this.noise * 0.98 + level * 0.02);
      this.preRoll.push(pcm);
      const keep = Math.ceil(this.opts.preRollMs / FRAME_MS);
      if (this.preRoll.length > keep) this.preRoll.shift();
      this.speechMs = voiced ? this.speechMs + FRAME_MS : Math.max(0, this.speechMs - FRAME_MS);
      const needed = this.interviewerSpeaking ? this.opts.bargeInSpeechMs : this.opts.startSpeechMs;
      if (this.speechMs >= needed) {
        this.speaking = true;
        this.silenceMs = 0;
        this.utteranceMs = this.preRoll.length * FRAME_MS;
        this.events.onStart(this.preRoll);
        this.preRoll = [];
      }
      return;
    }
    this.events.onFrame(pcm);
    this.utteranceMs += FRAME_MS;
    this.silenceMs = voiced ? 0 : this.silenceMs + FRAME_MS;
    if (this.utteranceMs >= this.opts.maxUtteranceMs) this.finish("max_length");
    else if (this.silenceMs >= this.opts.endSilenceMs) this.finish("silence");
  }

  private finish(reason: "silence" | "max_length"): void {
    this.speaking = false;
    this.speechMs = this.silenceMs = this.utteranceMs = 0;
    this.events.onEnd(reason);
  }
}
