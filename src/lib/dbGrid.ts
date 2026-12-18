// /db: result grid. Pages of rows (sorted on a column click), a document view for MongoDB / DynamoDB (one JSON per
// document), and the pending changes of an editable result: cells edited in place (SQL), documents edited as JSON
// (MongoDB, DynamoDB), rows marked for deletion and new rows. Nothing is sent from here: the page applies the
// changes through the bridge after its confirmation.

import { cellText, escapeHtml, tabular, type Column, type Result } from './db';

export interface GridText {
  page: (a: number, b: number, n: number) => string; prev: string; next: string; nul: string; grid: string; docs: string;
  edit: string; del: string; undel: string; empty: string; sortHint: string; more: string;
}

export interface Change { kind: 'update' | 'delete' | 'insert'; row?: number; key?: Record<string, any>; values?: Record<string, any>; doc?: any; before?: any }

export class Grid {
  columns: Column[] = [];
  rows: any[][] = [];
  docs: any[] | null = null;
  result: Result | null = null;
  page = 0;
  size = 100;
  view: 'grid' | 'docs' = 'grid';
  private sortCol = -1;
  private sortDir = 1;
  private order: number[] = [];
  /** editable result and writing unlocked: cells and rows can be changed */
  editable = false;
  unlocked = false;
  edits = new Map<number, Record<string, any>>();
  docEdits = new Map<number, any>();
  deleted = new Set<number>();
  inserts: any[] = [];
  onChange: () => void = () => {};
  /** a document engine: the page opens its JSON editor (row index, or -1 for a new document) */
  onEditDoc: (row: number) => void = () => {};
  /** server-side paging of a browsed table (direction) */
  onServerPage: ((dir: 1 | -1) => void) | null = null;

  constructor(private box: HTMLElement, private T: GridText) {
    box.addEventListener('click', (e) => this.click(e));
    box.addEventListener('dblclick', (e) => this.dbl(e));
  }

  set(r: Result, keep = false) {
    this.result = r;
    const t = tabular(r);
    this.columns = t.columns;
    this.rows = t.rows;
    this.docs = r.docs ?? null;
    if (!keep) { this.page = 0; this.sortCol = -1; }
    if (!this.docs && this.view === 'docs') this.view = 'grid';
    this.editable = !!r.editable && !!r.pk?.length;
    this.clearChanges(false);
    this.sort();
    this.render();
  }

  clear() { this.result = null; this.columns = []; this.rows = []; this.docs = null; this.clearChanges(false); this.box.innerHTML = ''; }

  clearChanges(render = true) {
    this.edits.clear(); this.docEdits.clear(); this.deleted.clear(); this.inserts = [];
    if (render) this.render();
    this.onChange();
  }

  get pending() { return this.edits.size + this.docEdits.size + this.deleted.size + this.inserts.length; }

  keyOf(i: number): Record<string, any> {
    const pk = this.result?.pk ?? [];
    if (this.docs) return Object.fromEntries(pk.map((k) => [k, this.docs![i]?.[k]]));
    return Object.fromEntries(pk.map((k) => [k, this.rows[i][this.columns.findIndex((c) => c.name === k)]]));
  }

  /** The changes, in the order they will be applied */
  changes(): Change[] {
    const out: Change[] = [];
    for (const [i, v] of this.edits) if (!this.deleted.has(i)) out.push({ kind: 'update', row: i, key: this.keyOf(i), values: v });
    for (const [i, d] of this.docEdits) if (!this.deleted.has(i)) out.push({ kind: 'update', row: i, key: this.keyOf(i), doc: d, before: this.docs?.[i] });
    for (const i of this.deleted) out.push({ kind: 'delete', row: i, key: this.keyOf(i) });
    for (const n of this.inserts) out.push(this.docs ? { kind: 'insert', doc: n } : { kind: 'insert', values: Object.fromEntries(Object.entries(n).filter(([, v]) => v !== undefined)) });
    return out;
  }

  addRow() {
    if (this.docs) { this.onEditDoc(-1); return; }
    this.inserts.push({});
    this.page = Math.floor((this.rows.length + this.inserts.length - 1) / this.size);
    this.render();
    this.onChange();
  }

  private sort() {
    this.order = this.rows.map((_, i) => i);
    if (this.sortCol < 0) return;
    const c = this.sortCol, d = this.sortDir;
    const num = (v: any) => (typeof v === 'number' ? v : v !== null && v !== '' && !isNaN(Number(v)) ? Number(v) : NaN);
    this.order.sort((a, b) => {
      const x = this.rows[a][c], y = this.rows[b][c];
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      const nx = num(x), ny = num(y);
      return (!isNaN(nx) && !isNaN(ny) ? nx - ny : cellText(x).localeCompare(cellText(y))) * d;
    });
  }

  private cell(v: any): string {
    if (v === null || v === undefined) return `<span class="db-null">${v === null ? this.T.nul : ''}</span>`;
    const s = cellText(v);
    const short = s.length > 200 ? s.slice(0, 200) + '…' : s;
    const cls = typeof v === 'number' ? ' class="db-num"' : typeof v === 'object' ? ' class="db-obj"' : typeof v === 'boolean' ? ' class="db-bool"' : '';
    return `<span${cls}${s.length > 200 || s.includes('\n') ? ` title="${escapeHtml(s.slice(0, 2000))}"` : ''}>${escapeHtml(short)}</span>`;
  }

  render() {
    const T = this.T;
    const total = this.rows.length + this.inserts.length;
    const pages = Math.max(1, Math.ceil(total / this.size));
    this.page = Math.min(this.page, pages - 1);
    const a = this.page * this.size, b = Math.min(total, a + this.size);
    const off = this.result?.offset ?? 0;
    const server = this.onServerPage && (this.result?.truncated || off > 0 || this.result?.lastKey);
    const pager = `<div class="db-pager">${this.docs ? `<span class="db-seg"><button type="button" data-view="grid" class="${this.view === 'grid' ? 'on' : ''}">▦ ${T.grid}</button><button type="button" data-view="docs" class="${this.view === 'docs' ? 'on' : ''}">{ } ${T.docs}</button></span>` : ''}
      ${pages > 1 ? `<button type="button" data-page="-1" ${this.page ? '' : 'disabled'}>‹ ${T.prev}</button><span>${T.page(off + a + 1, off + b, total)}</span><button type="button" data-page="1" ${this.page < pages - 1 ? '' : 'disabled'}>${T.next} ›</button>` : total ? `<span>${T.page(off + 1, off + total, total)}</span>` : ''}
      ${server ? `<button type="button" data-spage="-1" ${off > 0 ? '' : 'disabled'}>⟨ ${T.prev}</button><button type="button" data-spage="1" ${this.result?.truncated || this.result?.lastKey ? '' : 'disabled'}>${T.more} ⟩</button>` : ''}</div>`;
    if (!this.columns.length && !total) { this.box.innerHTML = `<p class="db-empty">${T.empty}</p>`; return; }
    if (this.view === 'docs' && this.docs) {
      const items: string[] = [];
      for (let p = a; p < b; p++) {
        const isNew = p >= this.rows.length;
        const i = isNew ? -1 : this.order[p];
        const doc = isNew ? this.inserts[p - this.rows.length] : this.docEdits.get(i) ?? this.docs[i];
        const st = isNew ? ' new' : this.deleted.has(i) ? ' gone' : this.docEdits.has(i) ? ' dirty' : '';
        items.push(`<li class="db-doc${st}" data-row="${i}">${this.editable && this.unlocked && !isNew ? `<span class="db-doc-acts"><button type="button" data-edit="${i}">✎ ${T.edit}</button><button type="button" data-del="${i}">${this.deleted.has(i) ? '↺ ' + T.undel : '✕ ' + T.del}</button></span>` : ''}<pre>${jsonHtml(doc)}</pre></li>`);
      }
      this.box.innerHTML = pager + `<ul class="db-docs">${items.join('')}</ul>`;
      return;
    }
    const canEdit = this.editable && this.unlocked;
    const head = `<tr>${canEdit ? '<th class="db-act"></th>' : ''}${this.columns.map((c, j) => `<th data-sort="${j}" title="${escapeHtml((c.type || '') + ' · ' + T.sortHint)}">${c.pk ? '🔑 ' : ''}${escapeHtml(c.name)}${this.sortCol === j ? (this.sortDir > 0 ? ' ▴' : ' ▾') : ''}</th>`).join('')}</tr>`;
    const body: string[] = [];
    for (let p = a; p < b; p++) {
      if (p >= this.rows.length) {
        const n = p - this.rows.length;
        const vals = this.inserts[n];
        body.push(`<tr class="new" data-new="${n}">${canEdit ? `<td class="db-act"><button type="button" data-unnew="${n}">✕</button></td>` : ''}${this.columns.map((c) => `<td data-ncol="${escapeHtml(c.name)}">${vals[c.name] === undefined ? '<span class="db-null">default</span>' : this.cell(vals[c.name])}</td>`).join('')}</tr>`);
        continue;
      }
      const i = this.order[p];
      const ed = this.edits.get(i);
      const gone = this.deleted.has(i);
      body.push(`<tr data-row="${i}" class="${gone ? 'gone' : ed || this.docEdits.has(i) ? 'dirty' : ''}">${canEdit ? `<td class="db-act"><button type="button" data-del="${i}" title="${gone ? T.undel : T.del}">${gone ? '↺' : '✕'}</button>${this.docs ? `<button type="button" data-edit="${i}" title="${T.edit}">✎</button>` : ''}</td>` : ''}${this.rows[i].map((v, j) => {
        const name = this.columns[j].name;
        const changed = ed && name in ed;
        return `<td data-col="${j}"${changed ? ' class="dirty"' : ''}>${this.cell(changed ? ed![name] : this.docs && this.docEdits.has(i) ? this.docEdits.get(i)[name] : v)}</td>`;
      }).join('')}</tr>`);
    }
    this.box.innerHTML = pager + `<div class="db-table-wrap"><table class="db-table"><thead>${head}</thead><tbody>${body.join('')}</tbody></table></div>`;
  }

  private click(e: Event) {
    const t = (e.target as HTMLElement).closest('button, th') as HTMLElement | null;
    if (!t) return;
    if (t.dataset.view) { this.view = t.dataset.view as 'grid' | 'docs'; this.render(); return; }
    if (t.dataset.page) { this.page += Number(t.dataset.page); this.render(); return; }
    if (t.dataset.spage) { this.onServerPage?.(Number(t.dataset.spage) as 1 | -1); return; }
    if (t.dataset.sort !== undefined) {
      const j = Number(t.dataset.sort);
      this.sortDir = this.sortCol === j ? -this.sortDir : 1;
      this.sortCol = j;
      this.sort();
      this.render();
      return;
    }
    if (t.dataset.del !== undefined) {
      const i = Number(t.dataset.del);
      if (this.deleted.has(i)) this.deleted.delete(i); else this.deleted.add(i);
      this.render(); this.onChange();
      return;
    }
    if (t.dataset.unnew !== undefined) { this.inserts.splice(Number(t.dataset.unnew), 1); this.render(); this.onChange(); return; }
    if (t.dataset.edit !== undefined) this.onEditDoc(Number(t.dataset.edit));
  }

  /** Double click on a cell: edit it in place (SQL), or open the document (MongoDB, DynamoDB) */
  private dbl(e: Event) {
    if (!(this.editable && this.unlocked)) return;
    const td = (e.target as HTMLElement).closest('td') as HTMLElement | null;
    if (!td || td.querySelector('input') || td.classList.contains('db-act')) return;
    const tr = td.parentElement as HTMLElement;
    if (this.docs && tr.dataset.row) { this.onEditDoc(Number(tr.dataset.row)); return; }
    let cur: any, save: (v: any) => void;
    if (tr.dataset.new !== undefined) {
      const n = Number(tr.dataset.new), name = td.dataset.ncol!;
      cur = this.inserts[n][name];
      save = (v) => { this.inserts[n][name] = v; };
    } else {
      const i = Number(tr.dataset.row), j = Number(td.dataset.col), name = this.columns[j].name;
      if (this.deleted.has(i)) return;
      const ed = this.edits.get(i);
      cur = ed && name in ed ? ed[name] : this.rows[i][j];
      save = (v) => {
        const orig = this.rows[i][j];
        const e2 = this.edits.get(i) ?? {};
        if (v === orig || (v !== null && cellText(orig) === v && typeof orig !== 'object')) delete e2[name]; else e2[name] = v;
        if (Object.keys(e2).length) this.edits.set(i, e2); else this.edits.delete(i);
      };
    }
    const input = document.createElement('input');
    input.className = 'db-cell-in';
    input.value = cur === null || cur === undefined ? '' : cellText(cur);
    input.placeholder = 'NULL';
    td.innerHTML = '';
    td.appendChild(input);
    input.focus();
    input.select();
    let done = false;
    const finish = (ok: boolean) => {
      if (done) return;
      done = true;
      if (ok) save(input.value === '' && (cur === null || cur === undefined) ? (cur === undefined ? undefined : null) : input.value === '\\N' ? null : input.value);
      this.render();
      this.onChange();
    };
    input.addEventListener('keydown', (k) => {
      if (k.key === 'Enter') finish(true);
      else if (k.key === 'Escape') { k.stopPropagation(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
  }
}

/** Pretty JSON, coloured */
export function jsonHtml(v: any): string {
  const s = JSON.stringify(v, null, 2) ?? 'null';
  return escapeHtml(s).replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\b|\b(true|false|null)\b/g,
    (m, str, colon, num, lit) => str ? `<span class="${colon ? 'hl-q' : 'hl-s'}">${str}</span>${colon ?? ''}` : num ? `<span class="hl-n">${num}</span>` : `<span class="hl-k">${lit}</span>`);
}
