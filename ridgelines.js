/*!
 * CardRidges — a separate neon ridgeline canvas inside EACH action card.
 *
 * Usage (once, after cards render):
 *   const ridges = CardRidges.mount('.action-card');
 *
 * Each card decides its colours from an attribute:
 *   <div class="action-card" data-direction="long">   // 'long' | 'short' | anything else = neutral
 *
 * New cards added later (live updates / re-render):
 *   ridges.refresh();                 // picks up new cards, drops removed ones
 *   // or re-colour one card:  card.dataset.direction = 'short'  (cross-fades automatically)
 *
 * Teardown: ridges.destroy();
 *
 * Cards need `position: relative` (added automatically if static) and their
 * content should sit above the canvas: `.action-card > *:not(canvas) { position: relative; z-index: 1; }`
 * Make card backgrounds slightly translucent if you want the glow to show through.
 *
 * Performance: ONE shared requestAnimationFrame loop; only cards currently in the
 * viewport are drawn (IntersectionObserver); capped at `fps`; paused when the tab
 * is hidden; static frame if the user prefers reduced motion.
 */
(function (global) {
  const PALETTES = {
    long:    [[20,200,160],[25,185,185],[40,150,230],[50,130,255],[90,110,255]],
    short:   [[255,60,170],[255,65,140],[255,70,110],[255,70,85],[255,70,70]],
    neutral: [[20,200,160],[50,130,255],[150,80,255],[255,60,170],[255,70,70]],
  };
  const clone = (p) => p.map((c) => c.slice());
  const pick = (d) => PALETTES[d] || PALETTES.neutral;

  function lerpStops(stops, v) {
    v = Math.min(Math.max(v, 0), 0.9999) * (stops.length - 1);
    const i = Math.floor(v), f = v - i, a = stops[i], b = stops[i + 1];
    return [a[0] + (b[0]-a[0])*f, a[1] + (b[1]-a[1])*f, a[2] + (b[2]-a[2])*f];
  }

  class CardCanvas {
    constructor(card, opts, index) {
      this.card = card; this.opts = opts;
      this.seed = index * 0.9 + Math.random() * 0.5;   // each card waves out of step
      this.visible = true;
      this.direction = card.dataset.direction;
      this.palette = clone(pick(this.direction));

      if (getComputedStyle(card).position === 'static') card.style.position = 'relative';
      const c = this.canvas = document.createElement('canvas');
      c.setAttribute('aria-hidden', 'true');
      c.dataset.ridge = '1';
      Object.assign(c.style, {
        position: 'absolute', inset: '0', width: '100%', height: '100%',
        zIndex: '0', pointerEvents: 'none', borderRadius: 'inherit',
        opacity: String(opts.opacity),
      });
      card.prepend(c);
      this.ctx = c.getContext('2d');
      this.resize();
    }

    resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const r = this.card.getBoundingClientRect();
      this.w = Math.max(1, r.width); this.h = Math.max(1, r.height);
      this.canvas.width = Math.round(this.w * dpr);
      this.canvas.height = Math.round(this.h * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.draw(0);
    }

    draw(t) {
      // follow the card's direction attribute; ease palette toward it
      const target = pick(this.card.dataset.direction);
      for (let i = 0; i < 5; i++) for (let k = 0; k < 3; k++)
        this.palette[i][k] += (target[i][k] - this.palette[i][k]) * 0.08;

      const { ctx, w, h } = this, n = this.opts.lines, p = t * this.opts.speed + this.seed;
      ctx.clearRect(0, 0, w, h);
      ctx.lineJoin = 'round'; ctx.lineCap = 'round';
      const passes = this.opts.glow ? [[5, 0.22], [1.4, 0.9]] : [[1.4, 0.9]];
      const step = 4, amp = h / 110;                   // wave height scales with card height

      for (const [lw, alpha] of passes) {
        ctx.lineWidth = lw;
        for (let i = 0; i < n; i++) {
          const k = i / (n - 1);
          const [r, g, b] = lerpStops(this.palette, k);
          ctx.strokeStyle = `rgba(${r|0},${g|0},${b|0},${alpha})`;
          const yb = h * 0.14 + i * (h * 0.74 / n);
          const cx = 0.5 + 0.28 * Math.sin(p + i * 0.12);
          ctx.beginPath();
          for (let x = 0; x <= w + step; x += step) {
            const env = Math.exp(-Math.pow((x / w - cx) / 0.25, 2));
            const wave = Math.sin(x * 0.045 + p + i * 0.4) * 5
                       + Math.sin(x * 0.09 - 2 * p + i * 0.25) * 3;
            const y = yb - wave * amp * (0.5 + 1.5 * env) * (0.5 + k);
            x === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
          }
          ctx.stroke();
        }
      }
    }
  }

  class CardRidges {
    static mount(selector, opts) { return new CardRidges(selector, opts); }

    constructor(selector, opts = {}) {
      this.selector = selector;
      this.opts = Object.assign({
        lines: 9,        // lines per card
        opacity: 0.75,   // intensity behind card data (lower = subtler)
        speed: 1,
        fps: 24,
        glow: true,
      }, opts);
      this.items = new Map();                          // card element -> CardCanvas
      this.reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
      this.t0 = performance.now(); this.last = 0; this.running = false;

      this.io = new IntersectionObserver((entries) => {
        for (const e of entries) { const it = this.items.get(e.target); if (it) it.visible = e.isIntersecting; }
      }, { rootMargin: '100px' });
      this.ro = new ResizeObserver((entries) => {
        for (const e of entries) { const it = this.items.get(e.target); if (it) it.resize(); }
      });
      this._onVis = () => (document.hidden ? this._stop() : this._start());
      document.addEventListener('visibilitychange', this._onVis);

      this.refresh();
      this._start();
    }

    /** Call after cards are added/removed/re-rendered. */
    refresh() {
      const cards = new Set(document.querySelectorAll(this.selector));
      for (const [card, it] of this.items) {
        if (!cards.has(card) || !card.isConnected || !card.contains(it.canvas)) {
          this.io.unobserve(card); this.ro.unobserve(card); it.canvas.remove(); this.items.delete(card);
        }
      }
      let i = this.items.size;
      for (const card of cards) {
        if (this.items.has(card)) continue;
        this.items.set(card, new CardCanvas(card, this.opts, i++));
        this.io.observe(card); this.ro.observe(card);
      }
    }

    _start() {
      if (this.running) return;
      this.running = true;
      const loop = (now) => {
        if (!this.running) return;
        this.raf = requestAnimationFrame(loop);
        if (this.reduced || now - this.last < 1000 / this.opts.fps) return;
        this.last = now;
        const t = (now - this.t0) / 1000 * 0.9;
        for (const it of this.items.values()) if (it.visible) it.draw(t);
      };
      this.raf = requestAnimationFrame(loop);
    }
    _stop() { this.running = false; cancelAnimationFrame(this.raf); }

    destroy() {
      this._stop(); this.io.disconnect(); this.ro.disconnect();
      document.removeEventListener('visibilitychange', this._onVis);
      for (const it of this.items.values()) it.canvas.remove();
      this.items.clear();
    }
  }

  global.CardRidges = CardRidges;
})(window);
