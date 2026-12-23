// /db: foreign keys as a graph. Tables are boxes, each foreign key an arrow from the referencing table to the
// referenced one (labelled with its columns). A small force layout places them; boxes can be dragged, the view
// panned (drag the background) and zoomed (wheel). Plain SVG, no dependency.

import { escapeHtml, type Relations } from './db';
import { LOOK, icon } from './toolLook';

/** Height of a box: the name alone, or (control-room look) the name over its number of rows */
const BH = LOOK ? 46 : 26;

interface N { id: string; x: number; y: number; vx: number; vy: number; w: number; deg: number; fixed: boolean }

export class FkGraph {
  private svg: SVGSVGElement;
  private nodes: N[] = [];
  private links: Relations['links'] = [];
  private rows: Record<string, number> = {};
  /** the table under the pointer: its links are lit (control-room look) */
  private lit = '';
  private view = { x: 0, y: 0, k: 1 };
  private raf = 0;
  onOpen: (table: string) => void = () => {};

  constructor(private box: HTMLElement) {
    box.innerHTML = '<svg class="db-graph" xmlns="http://www.w3.org/2000/svg"><defs><marker id="db-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="currentColor"/></marker></defs><g></g></svg>';
    this.svg = box.querySelector('svg')!;
    this.interact();
  }

  set(rel: Relations) {
    cancelAnimationFrame(this.raf);
    const ids = new Set(rel.tables);
    for (const l of rel.links) { ids.add(l.from); ids.add(l.to); }
    const W = this.box.clientWidth || 800, H = this.box.clientHeight || 500;
    const list = [...ids];
    this.nodes = list.map((id, i) => {
      const a = (i / Math.max(1, list.length)) * Math.PI * 2;
      const r = Math.min(W, H) * 0.35;
      return { id, x: W / 2 + Math.cos(a) * r, y: H / 2 + Math.sin(a) * r, vx: 0, vy: 0, w: LOOK ? Math.max(112, id.length * 8.6 + 48) : Math.max(60, id.length * 7.4 + 20), deg: 0, fixed: false };
    });
    const by = new Map(this.nodes.map((n) => [n.id, n]));
    for (const l of rel.links) { by.get(l.from)!.deg++; by.get(l.to)!.deg++; }
    this.links = rel.links;
    this.rows = rel.rows ?? {};
    this.view = { x: 0, y: 0, k: 1 };
    let ticks = 0;
    const step = () => {
      this.tick(W, H);
      this.draw();
      if (++ticks < 260) this.raf = requestAnimationFrame(step);
      else this.fit();
    };
    step();
  }

  private tick(W: number, H: number) {
    const ns = this.nodes, by = new Map(ns.map((n) => [n.id, n]));
    for (let i = 0; i < ns.length; i++) {
      for (let j = i + 1; j < ns.length; j++) {
        const a = ns[i], b = ns[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
        // wide boxes push each other along the width first; two that overlap are parted at once
        if (LOOK) {
          const ox = (a.w + b.w) / 2 + 26 - Math.abs(dx), oy = BH + 26 - Math.abs(dy);
          if (ox > 0 && oy > 0) { const s = Math.sign(dy) || 1; a.y -= (s * oy) / 4; b.y += (s * oy) / 4; }
        }
        const f = (LOOK ? 26000 : 9000) / d2;
        const d = Math.sqrt(d2);
        a.vx -= (dx / d) * f; a.vy -= (dy / d) * f;
        b.vx += (dx / d) * f; b.vy += (dy / d) * f;
      }
    }
    for (const l of this.links) {
      const a = by.get(l.from)!, b = by.get(l.to)!;
      if (a === b) continue;
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.max(1, Math.hypot(dx, dy));
      const f = (d - (LOOK ? 215 : 170)) * 0.02;
      a.vx += (dx / d) * f; a.vy += (dy / d) * f;
      b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
    }
    for (const n of ns) {
      // pull to the centre: isolated tables less, so they ring the linked ones
      const g = n.deg ? 0.01 : 0.004;
      n.vx += (W / 2 - n.x) * g * (LOOK ? 0.6 : 1); n.vy += (H / 2 - n.y) * g * (LOOK ? 3 : 1);
      if (n.fixed) { n.vx = n.vy = 0; continue; }
      n.x += Math.max(-30, Math.min(30, n.vx)); n.y += Math.max(-30, Math.min(30, n.vy));
      n.vx *= 0.6; n.vy *= 0.6;
    }
  }

  /** Point where the segment from the box's centre towards (x, y) leaves the box */
  private edge(n: N, x: number, y: number) {
    const dx = x - n.x, dy = y - n.y, hw = n.w / 2 + 2, hh = BH / 2 + 1;
    const s = Math.min(Math.abs(dx) > 0 ? hw / Math.abs(dx) : Infinity, Math.abs(dy) > 0 ? hh / Math.abs(dy) : Infinity, 1);
    return [n.x + dx * s, n.y + dy * s];
  }

  private draw() {
    const g = this.svg.querySelector('g')!;
    g.setAttribute('transform', `translate(${this.view.x},${this.view.y}) scale(${this.view.k})`);
    const by = new Map(this.nodes.map((n) => [n.id, n]));
    const parts: string[] = [];
    for (const l of this.links) {
      const a = by.get(l.from)!, b = by.get(l.to)!;
      const on = this.lit && (l.from === this.lit || l.to === this.lit) ? ' lit' : '';
      if (a === b) {
        parts.push(`<path class="db-g-link${on}" d="M${a.x + a.w / 2},${a.y} c40,-40 40,40 0,12" marker-end="url(#db-arrow)"><title>${escapeHtml(`${l.name}: ${l.from}(${l.cols}) → ${l.to}(${l.refCols})`)}</title></path>`);
        continue;
      }
      const [x1, y1] = this.edge(a, b.x, b.y), [x2, y2] = this.edge(b, a.x, a.y);
      parts.push(`<line class="db-g-link${on}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" marker-end="url(#db-arrow)"><title>${escapeHtml(`${l.name}: ${l.from}(${l.cols}) → ${l.to}(${l.refCols})`)}</title></line>`
        + `<text class="db-g-label${on}" x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 - 4}" text-anchor="middle">${escapeHtml(l.cols)}</text>`);
    }
    const fmt = document.documentElement.lang;
    for (const n of this.nodes) {
      const open = `<g class="db-g-node${n.deg ? '' : ' lone'}" data-id="${escapeHtml(n.id)}" transform="translate(${n.x - n.w / 2},${n.y - BH / 2})">`;
      parts.push(LOOK
        ? `${open}<rect width="${n.w}" height="${BH}" rx="10"/><g class="ic" transform="translate(11 9)">${icon('table', 15)}</g><text x="33" y="${this.rows[n.id] === undefined ? 28 : 21}">${escapeHtml(n.id)}</text>${this.rows[n.id] === undefined ? '' : `<text class="n" x="33" y="37">${this.rows[n.id].toLocaleString(fmt)}</text>`}</g>`
        : `${open}<rect width="${n.w}" height="26" rx="4"/><text x="${n.w / 2}" y="17" text-anchor="middle">${escapeHtml(n.id)}</text></g>`);
    }
    g.innerHTML = parts.join('');
  }

  fit() {
    if (!this.nodes.length) return;
    const W = this.box.clientWidth || 800, H = this.box.clientHeight || 500;
    const xs = this.nodes.flatMap((n) => [n.x - n.w / 2, n.x + n.w / 2]), ys = this.nodes.flatMap((n) => [n.y - BH / 2 - 1, n.y + BH / 2 + 1]);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const k = Math.min(LOOK ? 1.25 : 2, Math.max(0.2, Math.min((W - 40) / (x1 - x0 || 1), (H - 40) / (y1 - y0 || 1))));
    this.view = { k, x: W / 2 - ((x0 + x1) / 2) * k, y: H / 2 - ((y0 + y1) / 2) * k };
    this.draw();
  }

  private interact() {
    let drag: { n?: N; sx: number; sy: number; vx: number; vy: number; moved: boolean } | null = null;
    const pt = (e: PointerEvent) => {
      const r = this.svg.getBoundingClientRect();
      return [(e.clientX - r.left - this.view.x) / this.view.k, (e.clientY - r.top - this.view.y) / this.view.k];
    };
    this.svg.addEventListener('pointerdown', (e) => {
      const g = (e.target as Element).closest('.db-g-node') as SVGGElement | null;
      const n = g ? this.nodes.find((x) => x.id === g.dataset.id) : undefined;
      drag = { n, sx: e.clientX, sy: e.clientY, vx: this.view.x, vy: this.view.y, moved: false };
      this.svg.setPointerCapture(e.pointerId);
    });
    this.svg.addEventListener('pointermove', (e) => {
      if (LOOK && !drag) {
        const id = ((e.target as Element).closest('.db-g-node') as SVGGElement | null)?.dataset.id ?? '';
        if (id !== this.lit) { this.lit = id; this.draw(); }
      }
      if (!drag) return;
      if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 3) drag.moved = true;
      if (drag.n) {
        const [x, y] = pt(e);
        drag.n.x = x; drag.n.y = y; drag.n.fixed = true;
      } else {
        this.view.x = drag.vx + e.clientX - drag.sx;
        this.view.y = drag.vy + e.clientY - drag.sy;
      }
      this.draw();
    });
    this.svg.addEventListener('pointerup', () => {
      if (drag?.n && !drag.moved) this.onOpen(drag.n.id);
      drag = null;
    });
    this.svg.addEventListener('wheel', (e) => {
      e.preventDefault();
      const r = this.svg.getBoundingClientRect();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      const k = Math.max(0.15, Math.min(4, this.view.k * (e.deltaY < 0 ? 1.12 : 1 / 1.12)));
      this.view.x = mx - ((mx - this.view.x) / this.view.k) * k;
      this.view.y = my - ((my - this.view.y) / this.view.k) * k;
      this.view.k = k;
      this.draw();
    }, { passive: false });
  }
}
