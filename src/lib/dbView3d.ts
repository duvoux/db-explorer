// /db schema in 3D: one platform per table, its capsule taller as the table has more rows, one flow per foreign
// key (the Babylon.js scene of /k8s, /aws and /ceph, k8s3dScene.ts, downloaded the first time this view opens);
// and a sphere (sphereGraph.ts, Canvas 2D): each table round the table it points to most. Clicking a table opens it.

import { isLite, whenSized, QUALITIES, savedQuality, saveQuality, type Quality } from './render3d';
import type { Cluster3DScene, Flow3D, Node3D, Pick3D, Pod3D, World } from './k8s3dScene';
import type { SphereGraph, SphereItem, Selection } from './sphereGraph';
import type { Relations } from './db';
import { label } from './toolLook';

type Lang = 'fr' | 'en' | 'es';
export type SchemaMode = '3d' | 'sphere';

const L = {
  fr: {
    render: 'Rendu', qualities: { auto: 'auto', high: 'complet', low: 'léger' }, home: 'recentrer', full: 'plein écran',
    loading: 'chargement du moteur 3D…', noGl: 'WebGL indisponible dans ce navigateur : utilisez le graphe 2D.',
    help: 'glisser : tourner · ctrl/clic droit : déplacer · molette : zoom · clic sur une table : l’ouvrir',
    sphereHelp: 'chaque table autour de celle qu’elle référence le plus ; taille selon le nombre de lignes · clic : ouvrir la table',
    rows: (n: number | undefined) => (n === undefined ? 'lignes : ?' : `${n.toLocaleString('fr')} ligne(s)`), out: 'pointe vers', in: 'référencée par', none: 'aucune clé étrangère',
    status: (t: number, l: number) => `${t} table(s) · ${l} clé(s) étrangère(s)`, title: 'Schéma', order: 'par nombre de lignes',
  },
  en: {
    render: 'Rendering', qualities: { auto: 'auto', high: 'full', low: 'light' }, home: 'recenter', full: 'full screen',
    loading: 'loading the 3D engine…', noGl: 'WebGL is not available in this browser: use the 2D graph.',
    help: 'drag: rotate · ctrl/right drag: pan · wheel: zoom · click a table: open it',
    sphereHelp: 'each table round the one it references most; size from the row count · click: open the table',
    rows: (n: number | undefined) => (n === undefined ? 'rows: ?' : `${n.toLocaleString('en')} row(s)`), out: 'points to', in: 'referenced by', none: 'no foreign key',
    status: (t: number, l: number) => `${t} table(s) · ${l} foreign key(s)`, title: 'Schema', order: 'by row count',
  },
  es: {
    render: 'Renderizado', qualities: { auto: 'auto', high: 'completo', low: 'ligero' }, home: 'recentrar', full: 'pantalla completa',
    loading: 'cargando el motor 3D…', noGl: 'WebGL no está disponible en este navegador: use el grafo 2D.',
    help: 'arrastrar: girar · ctrl/clic derecho: desplazar · rueda: zoom · clic en una tabla: abrirla',
    sphereHelp: 'cada tabla alrededor de la que más referencia; tamaño según el número de filas · clic: abrir la tabla',
    rows: (n: number | undefined) => (n === undefined ? 'filas: ?' : `${n.toLocaleString('es')} fila(s)`), out: 'apunta a', in: 'referenciada por', none: 'ninguna clave foránea',
    status: (t: number, l: number) => `${t} tabla(s) · ${l} clave(s) foránea(s)`, title: 'Esquema', order: 'por número de filas',
  },
};

const btn = 'border border-terminal-green/40 text-terminal-green hover:bg-terminal-green/10 rounded px-2 py-0.5 text-xs';
const field = 'bg-black/40 border border-terminal-green/40 rounded px-1 py-0.5 text-terminal-white text-xs';

interface TableInfo { name: string; rows?: number; out: string[]; in: string[] }

export class DbSchema3D {
  private T: (typeof L)['fr'];
  private mode: SchemaMode = '3d';
  private visible = false;
  private rel: Relations | null = null;
  private tables = new Map<string, TableInfo>();
  private scene: Cluster3DScene | null = null;
  private loading: Promise<void> | null = null;
  private sphere: SphereGraph | null = null;
  private quality: Quality = savedQuality();
  private q = <E extends HTMLElement = HTMLElement>(s: string) => this.el.querySelector(s) as E;

  constructor(private el: HTMLElement, private o: { lang: Lang; onOpen: (table: string) => void }) {
    const T = (this.T = L[o.lang]);
    el.innerHTML = `
      <div data-stage3d class="relative border border-terminal-green/30 rounded overflow-hidden bg-black">
        <canvas data-canvas tabindex="0" aria-label="3D schema" class="block w-full outline-none touch-none" style="height: 62vh"></canvas>
        <div class="absolute right-2 top-2 flex gap-1">
          <button data-act="home" type="button" class="${btn} bg-black/60">${label(`⌂ ${T.home}`)}</button>
          <button data-act="full" type="button" class="${btn} bg-black/60">${label(`⛶ ${T.full}`)}</button>
        </div>
        <p data-status class="absolute left-2 bottom-2 right-2 text-xs text-terminal-dim"></p>
      </div>
      <div data-stagesph class="relative border border-terminal-green/30 rounded overflow-hidden bg-black" hidden>
        <canvas data-globe aria-label="schema sphere" class="block w-full touch-none" style="height: 62vh"></canvas>
      </div>
      <div data-tip class="pointer-events-none fixed z-30 max-w-xs bg-gray-900/95 border border-terminal-green/30 rounded px-2 py-1 text-xs text-terminal-white whitespace-pre-line" hidden></div>
      <div class="flex flex-wrap items-center gap-3 mt-1 text-xs text-terminal-dim">
        <span data-help class="grow"></span>
        <label data-qwrap class="flex items-center gap-1">${T.render}<select data-quality class="${field}">${QUALITIES.map((x) => `<option value="${x}">${T.qualities[x]}</option>`).join('')}</select></label>
      </div>
      <div data-detail class="hidden"></div>`;
    const qs = this.q<HTMLSelectElement>('[data-quality]');
    qs.value = this.quality;
    qs.addEventListener('change', () => {
      this.quality = qs.value as Quality;
      saveQuality(this.quality);
      this.scene?.dispose();
      this.scene = null;
      this.loading = null;
      if (this.visible && this.mode === '3d') this.show(this.mode);
    });
    el.addEventListener('click', (e) => {
      const b = (e.target as HTMLElement).closest('button[data-act]') as HTMLElement | null;
      if (!b) return;
      const stage = this.q('[data-stage3d]');
      if (b.dataset.act === 'home') this.scene?.home();
      else if (document.fullscreenElement === stage) document.exitFullscreen();
      else stage.requestFullscreen?.().catch(() => {});
    });
    document.addEventListener('fullscreenchange', () => {
      this.q('[data-canvas]').style.height = document.fullscreenElement === this.q('[data-stage3d]') ? '100vh' : '62vh';
    });
  }

  /** The canvas in use (tests, focus) */
  get canvas(): HTMLCanvasElement { return this.q(this.mode === '3d' ? '[data-canvas]' : '[data-globe]'); }

  show(mode: SchemaMode) {
    this.mode = mode;
    this.visible = true;
    this.q('[data-stage3d]').hidden = mode !== '3d';
    this.q('[data-stagesph]').hidden = mode !== 'sphere';
    this.q('[data-qwrap]').hidden = mode !== '3d';
    this.q('[data-help]').textContent = mode === '3d' ? this.T.help : this.T.sphereHelp;
    if (mode === '3d') {
      this.ensureScene().then(() => {
        if (!this.visible || this.mode !== '3d' || !this.scene) return;
        this.scene.start();
        this.rebuild();
        setTimeout(() => this.scene?.home(), 300);
      });
    } else {
      this.scene?.stop();
      this.ensureSphere().then(() => this.rebuild());
    }
  }

  hide() {
    this.visible = false;
    this.scene?.stop();
    this.q('[data-tip]').hidden = true;
  }

  update(rel: Relations) {
    this.rel = rel;
    this.tables.clear();
    for (const t of rel.tables) this.tables.set(t, { name: t, rows: rel.rows?.[t], out: [], in: [] });
    for (const l of rel.links) {
      this.tables.get(l.from)?.out.push(`${l.to} (${l.cols})`);
      this.tables.get(l.to)?.in.push(`${l.from} (${l.cols})`);
    }
    if (this.visible) this.rebuild();
  }

  private status(text: string, bad = false) {
    const s = this.q('[data-status]');
    s.className = `absolute left-2 bottom-2 right-2 text-xs ${bad ? 'text-terminal-red' : 'text-terminal-dim'}`;
    s.textContent = text;
  }

  private ensureScene(): Promise<void> {
    if (this.scene) return Promise.resolve();
    if (this.loading) return this.loading;
    const gl = document.createElement('canvas').getContext('webgl2') ?? document.createElement('canvas').getContext('webgl');
    if (!gl) { this.status(this.T.noGl, true); return Promise.resolve(); }
    this.status(this.T.loading);
    const canvas = this.q<HTMLCanvasElement>('[data-canvas]');
    this.loading = whenSized(canvas).then(() => import('./k8s3dScene')).then(({ createClusterScene }) => {
      this.scene = createClusterScene(canvas, {
        shape: 'capsule', flows: true, gauges: ['', ''], lite: isLite(this.quality).lite,
        reducedMotion: matchMedia('(prefers-reduced-motion: reduce)').matches, envUrl: '/k8s/3d/studio.env',
        onHover: (p, x, y) => this.tip(p ? this.describe(this.tableOf(p)) : '', x, y, canvas),
        onSelect: (p) => { const t = this.tableOf(p); if (t) this.o.onOpen(t); },
      });
      this.status('');
    }).catch((e) => this.status(`${this.T.noGl} (${(e as Error).message})`, true));
    return this.loading;
  }

  private async ensureSphere() {
    if (this.sphere) return;
    const [{ SphereGraph }, { sphereFullscreen }] = await Promise.all([import('./sphereGraph'), import('./sphereFullscreen')]);
    const canvas = this.q<HTMLCanvasElement>('[data-globe]');
    this.sphere = new SphereGraph(canvas, {
      reducedMotion: matchMedia('(prefers-reduced-motion: reduce)').matches,
      onSelect: (sel: Selection) => { if (sel?.kind === 'item') this.o.onOpen(sel.item.id); },
      onHover: (sel: Selection, x: number, y: number) => this.tip(sel?.kind === 'item' ? this.describe(sel.item.id) : sel ? sel.group : '', x, y, canvas),
    });
    sphereFullscreen({
      canvas, detail: this.q('[data-detail]'), lang: this.o.lang, param: 'db3d',
      title: () => this.T.title, order: () => this.T.order,
      sort: (a, b) => (this.tables.get(b.id)?.rows ?? -1) - (this.tables.get(a.id)?.rows ?? -1),
      row: (it) => ({ primary: it.id, secondary: it.group, value: this.T.rows(this.tables.get(it.id)?.rows), color: it.color }),
    });
  }

  private tableOf(p: Pick3D): string | null {
    if (!p) return null;
    if (p.kind === 'pod') return (p.pod.data as TableInfo).name;
    if (p.kind === 'node') return (p.node.data as TableInfo).name;
    return null;
  }

  private describe(t: string | null): string {
    const i = t ? this.tables.get(t) : undefined;
    if (!i) return '';
    return [i.name, this.T.rows(i.rows), i.out.length ? `${this.T.out} ${i.out.join(', ')}` : '', i.in.length ? `${this.T.in} ${i.in.join(', ')}` : '', !i.out.length && !i.in.length ? this.T.none : '']
      .filter(Boolean).join('\n');
  }

  private tip(text: string, x: number, y: number, canvas: HTMLCanvasElement) {
    const tip = this.q('[data-tip]');
    if (!text) { tip.hidden = true; return; }
    const r = canvas.getBoundingClientRect();
    tip.textContent = text;
    tip.style.left = `${Math.max(0, Math.min(r.left + x + 14, window.innerWidth - 300))}px`;
    tip.style.top = `${r.top + y + 14}px`;
    tip.hidden = false;
  }

  /** Capsule height: 0.6 (empty) to 4 (the biggest table), on a log scale */
  private height(rows: number | undefined, max: number) {
    if (rows === undefined || max <= 0) return 1;
    return 0.6 + 3.4 * (Math.log10(rows + 1) / Math.log10(max + 1));
  }

  private rebuild() {
    const rel = this.rel;
    if (!rel || !this.visible) return;
    const max = Math.max(0, ...Object.values(rel.rows ?? {}));
    const infos = [...this.tables.values()];
    if (this.mode === '3d' && this.scene) {
      const nodes: Node3D[] = infos.map((i) => ({
        name: i.name, state: 'ok', cpu: null, mem: null, data: i,
        sub: [this.T.rows(i.rows), i.out.length ? `${i.out.length} →` : '', i.in.length ? `${i.in.length} ←` : ''].filter(Boolean).join(' · '),
      }));
      const pods: Pod3D[] = infos.map((i) => ({
        id: i.name, ns: '', name: i.name, node: i.name, state: i.out.length || i.in.length ? 'ok' : 'done', sort: i.name, h: this.height(i.rows, max), data: i,
      }));
      const flows: Flow3D[] = rel.links.filter((l) => this.tables.has(l.from) && this.tables.has(l.to)).map((l, k) => ({
        id: `${l.from}|${l.name}|${k}`, from: { kind: 'pod', id: l.from }, to: { kind: 'pod', id: l.to }, rate: 0.6, verdict: 'ok',
      }));
      const world: World = { nodes, pods, svcs: [], waiting: '', flows };
      this.scene.update(world);
      this.status(this.T.status(infos.length, rel.links.length));
    }
    if (this.mode === 'sphere' && this.sphere) {
      // each table goes round the table it references that is itself the most referenced (else its own name)
      const indeg = new Map<string, number>();
      for (const l of rel.links) if (l.from !== l.to) indeg.set(l.to, (indeg.get(l.to) ?? 0) + 1);
      const hub = (t: string) => {
        const targets = rel.links.filter((l) => l.from === t && l.to !== t && this.tables.has(l.to)).map((l) => l.to);
        return targets.sort((a, b) => (indeg.get(b) ?? 0) - (indeg.get(a) ?? 0))[0] ?? t;
      };
      const items: SphereItem[] = infos.map((i) => ({
        id: i.name, label: i.name, group: hub(i.name), size: 2 + 4 * (this.height(i.rows, max) - 0.6) / 3.4, data: i,
      }));
      this.sphere.setData(items, true);
    }
  }
}
