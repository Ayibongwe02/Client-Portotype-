/**
 * Phase 3 — Alert sounds.
 * Each sound is exactly 1.000 s. Generated with pure math (no Web Audio synthesis
 * at generation time) so length and peak are unit-testable.
 *
 * Quality rules: 44.1 or 48 kHz, peak ~ -3 dBFS (0.708), soft-limit with tanh,
 * 8 ms attack, final 40 ms cosine fade to exact zero.
 */

export type AlertSoundKind = "ready" | "enter" | "abandon" | "tp" | "sl";

const PEAK = 0.708;
const ATTACK_MS = 8;
const FADE_MS = 40;

function softLimit(x: number): number {
  return Math.tanh(x);
}

function envelope(t: number, duration: number, attack: number, decay: number): number {
  if (t < attack) return t / attack;
  return Math.exp(-(t - attack) / decay);
}

/**
 * renderSound(kind, sampleRate) -> Float32Array of exactly sampleRate samples (1.000 s).
 */
export function renderSound(kind: AlertSoundKind, sampleRate: number = 44100): Float32Array {
  const n = sampleRate; // exactly 1.000 s
  const out = new Float32Array(n);
  const attack = ATTACK_MS / 1000;
  const fadeStart = 1.0 - FADE_MS / 1000;

  if (kind === "ready") {
    // three rising notes C5, E5, G5 at 0, 0.22, 0.44 s
    const notes = [
      { f: 523.25, t0: 0.0 },
      { f: 659.25, t0: 0.22 },
      { f: 783.99, t0: 0.44 },
    ];
    for (let i = 0; i < n; i++) {
      const t = i / sampleRate;
      let s = 0;
      for (const note of notes) {
        const local = t - note.t0;
        if (local < 0 || local > 0.9) continue;
        const env = envelope(local, 0.9, attack, 0.35);
        const sine = Math.sin(2 * Math.PI * note.f * local);
        const tri = (2 / Math.PI) * Math.asin(Math.sin(2 * Math.PI * note.f * local));
        s += env * (0.85 * sine + 0.15 * tri);
      }
      out[i] = s;
    }
  } else if (kind === "enter") {
    // bright bell: 880 Hz + inharmonic partials, second hit at 1318.5 Hz @ 0.18 s
    const partials = [
      { f: 880, g: 1.0 },
      { f: 880 * 2.0, g: 0.5 },
      { f: 880 * 2.76, g: 0.3 },
      { f: 880 * 5.4, g: 0.15 },
    ];
    for (let i = 0; i < n; i++) {
      const t = i / sampleRate;
      let s = 0;
      // first hit
      for (const p of partials) {
        const env = envelope(t, 1.0, attack, 0.45);
        s += p.g * env * Math.sin(2 * Math.PI * p.f * t);
      }
      // second hit
      const t2 = t - 0.18;
      if (t2 > 0) {
        const env2 = envelope(t2, 0.8, attack, 0.35);
        s += 0.7 * env2 * Math.sin(2 * Math.PI * 1318.5 * t2);
      }
      out[i] = s;
    }
  } else if (kind === "tp") {
    // TP: bright ascending confirmation chime.
    const notes = [
      { f: 659.25, t0: 0.0 },
      { f: 880, t0: 0.2 },
      { f: 1046.5, t0: 0.4 },
    ];
    for (let i = 0; i < n; i++) {
      const t = i / sampleRate;
      let s = 0;
      for (const note of notes) {
        const local = t - note.t0;
        if (local < 0 || local > 0.55) continue;
        s += envelope(local, 0.55, attack, 0.2) * Math.sin(2 * Math.PI * note.f * local);
      }
      out[i] = s;
    }
  } else if (kind === "sl") {
    // SL: low descending warning tones.
    const notes = [
      { f: 440, t0: 0.0 },
      { f: 329.63, t0: 0.28 },
    ];
    for (let i = 0; i < n; i++) {
      const t = i / sampleRate;
      let s = 0;
      for (const note of notes) {
        const local = t - note.t0;
        if (local < 0 || local > 0.65) continue;
        s += envelope(local, 0.65, attack, 0.25) * Math.sin(2 * Math.PI * note.f * local);
      }
      out[i] = s;
    }
  } else {
    // abandon: two descending notes 739.99 then 523.25 (tritone), triangle + tremolo
    const notes = [
      { f: 739.99, t0: 0.0 },
      { f: 523.25, t0: 0.32 },
    ];
    for (let i = 0; i < n; i++) {
      const t = i / sampleRate;
      let s = 0;
      for (const note of notes) {
        const local = t - note.t0;
        if (local < 0 || local > 0.7) continue;
        const env = envelope(local, 0.7, attack, 0.4);
        // triangle
        const phase = (note.f * local) % 1;
        let tri = 2 * Math.abs(2 * (phase - Math.floor(phase + 0.5))) - 1;
        // simple one-pole low-pass ~2.2 kHz approximation
        // (per-sample state omitted for purity; mild attenuation of high freq)
        tri *= 0.85;
        // 12 Hz tremolo
        const trem = 0.7 + 0.3 * Math.sin(2 * Math.PI * 12 * local);
        s += env * tri * trem;
      }
      out[i] = s;
    }
  }

  // Normalise to PEAK, soft-limit, apply final fade
  let peak = 0;
  for (let i = 0; i < n; i++) peak = Math.max(peak, Math.abs(out[i]));
  const scale = peak > 0 ? PEAK / peak : 1;
  for (let i = 0; i < n; i++) {
    let v = softLimit(out[i] * scale);
    const t = i / sampleRate;
    if (t >= fadeStart) {
      const u = (t - fadeStart) / (1 - fadeStart);
      // cosine fade to exact zero
      v *= 0.5 * (1 + Math.cos(Math.PI * u));
    }
    out[i] = v;
  }
  // force last samples near zero
  for (let i = n - 10; i < n; i++) out[i] = 0;
  return out;
}

// ---- Playback helpers (browser only) ----

let audioCtx: AudioContext | null = null;
const bufferCache = new Map<AlertSoundKind, AudioBuffer>();

export function getAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  if (!audioCtx) {
    const Ctx = window.AudioContext || (window as any).webkitAudioContext;
    if (Ctx) audioCtx = new Ctx();
  }
  return audioCtx;
}

export async function unlockAudio(): Promise<boolean> {
  const ctx = getAudioContext();
  if (!ctx) return false;
  if (ctx.state === "suspended") {
    try {
      await ctx.resume();
    } catch {
      return false;
    }
  }
  return ctx.state === "running";
}

export function isAudioUnlocked(): boolean {
  const ctx = getAudioContext();
  return !!ctx && ctx.state === "running";
}

function getBuffer(kind: AlertSoundKind): AudioBuffer | null {
  const ctx = getAudioContext();
  if (!ctx) return null;
  let buf = bufferCache.get(kind);
  if (buf) return buf;
  const samples = renderSound(kind, ctx.sampleRate);
  buf = ctx.createBuffer(1, samples.length, ctx.sampleRate);
  buf.copyToChannel(samples, 0);
  bufferCache.set(kind, buf);
  return buf;
}

export function playAlertSound(kind: AlertSoundKind, volume: number = 1.0): void {
  const ctx = getAudioContext();
  if (!ctx || ctx.state !== "running") return;
  const buf = getBuffer(kind);
  if (!buf) return;
  const src = ctx.createBufferSource();
  src.buffer = buf;
  const gain = ctx.createGain();
  gain.gain.value = Math.max(0, Math.min(1, volume));
  src.connect(gain);
  gain.connect(ctx.destination);
  src.start();
}

/** Export WAV for QA (developer helper). Returns ArrayBuffer. */
export function exportWav(kind: AlertSoundKind, sampleRate: number = 44100): ArrayBuffer {
  const samples = renderSound(kind, sampleRate);
  const numSamples = samples.length;
  const buffer = new ArrayBuffer(44 + numSamples * 2);
  const view = new DataView(buffer);
  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + numSamples * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, numSamples * 2, true);
  let offset = 44;
  for (let i = 0; i < numSamples; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}
