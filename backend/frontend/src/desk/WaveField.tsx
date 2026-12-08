import { useEffect, useRef } from "react";

interface Props {
  className?: string;
  /** dot spacing in px; larger = fewer dots (cheaper) */
  gap?: number;
  /** wave height as a fraction of the canvas height */
  amplitude?: number;
  /** 0 = still, 1 = default drift */
  speed?: number;
  /** overall dot opacity */
  opacity?: number;
}

// Palette sampled from the reference: indigo -> azure -> cyan.
const STOPS: [number, number, number][] = [
  [91, 110, 232],
  [58, 160, 240],
  [47, 208, 245],
];

function ramp(t: number) {
  const x = Math.min(1, Math.max(0, t)) * (STOPS.length - 1);
  const i = Math.min(STOPS.length - 2, Math.floor(x));
  const f = x - i;
  const a = STOPS[i];
  const b = STOPS[i + 1];
  return `${Math.round(a[0] + (b[0] - a[0]) * f)},${Math.round(a[1] + (b[1] - a[1]) * f)},${Math.round(a[2] + (b[2] - a[2]) * f)}`;
}

export default function WaveField({ className, gap = 14, amplitude = 0.22, speed = 1, opacity = 1 }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let w = 0;
    let h = 0;
    let raf = 0;
    let visible = true;

    const resize = () => {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const draw = (ms: number) => {
      const t = (ms / 1000) * 0.55 * speed;
      ctx.clearRect(0, 0, w, h);
      const cols = Math.ceil(w / gap) + 1;
      const rows = Math.max(5, Math.round((h * 0.8) / gap));
      for (let r = 0; r < rows; r++) {
        const v = r / (rows - 1);
        for (let c = 0; c < cols; c++) {
          const x = c * gap + (r % 2) * (gap / 2);
          const u = x / Math.max(w, 1);
          // two travelling swells give the long, lazy ridge from the image
          const swell = Math.sin(u * 5.2 + t) * 0.6 + Math.sin(u * 2.3 - t * 0.7 + v * 2) * 0.4;
          const y = h * 0.5 + (v - 0.5) * h * 0.7 + swell * h * amplitude;
          // dots grow where the ridge crests and shrink toward the edges
          const depth = (swell + 1) / 2;
          const edge = 1 - Math.abs(v - 0.5) * 1.5;
          const size = 0.6 + depth * 2.6 * Math.max(0.15, edge);
          ctx.fillStyle = `rgba(${ramp(u * 0.7 + depth * 0.5)},${(0.25 + 0.7 * depth * edge) * opacity})`;
          ctx.beginPath();
          ctx.arc(x, y, size, 0, 6.2832);
          ctx.fill();
        }
      }
    };

    const loop = (ms: number) => {
      if (visible && !document.hidden) draw(ms);
      raf = requestAnimationFrame(loop);
    };

    resize();
    const ro = new ResizeObserver(() => {
      resize();
      if (still) draw(0);
    });
    ro.observe(canvas);
    const io = new IntersectionObserver(([e]) => (visible = e.isIntersecting));
    io.observe(canvas);
    if (still) draw(0);
    else raf = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
    };
  }, [gap, amplitude, speed, opacity]);

  return <canvas ref={ref} aria-hidden="true" className={className} style={{ width: "100%", height: "100%", display: "block" }} />;
}
