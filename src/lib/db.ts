// /db: database client. The browser talks to the local bridge (public/db/db-bridge.py → the database drivers) on
// http://127.0.0.1, never to duvoux.net. This file: connection to the bridge, its API, and the shapes it answers.

export class BridgeError extends Error {
  constructor(public status: number, message: string, public data: any = {}) { super(message); }
}

export const escapeHtml = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!));

export interface Bridge { base: string; token: string }
export interface EngineInfo {
  id: string; label: string; kind: 'sql' | 'document' | 'keyvalue'; lang: 'sql' | 'mongo' | 'redis' | 'partiql';
  port: number; fields: string[]; can: string[]; available: boolean; pip: string;
}
export interface BridgeInfo {
  version: string; write: boolean; maxRows: number; timeout: number; store: string; keychain: boolean; ssh: boolean; ssm: boolean;
  engines: EngineInfo[]; open: string[];
  /** the in-browser demo (dbDemo.ts), read-only */
  demo?: boolean;
}
export interface Tunnel { type: '' | 'ssh' | 'ssm'; host?: string; port?: number | ''; user?: string; key?: string; target?: string; profile?: string; region?: string }
export interface Conn {
  id: string; name: string; engine: string; host?: string; port?: number | ''; user?: string; database?: string; path?: string; uri?: string;
  sslmode?: string; tls?: boolean; authSource?: string; profile?: string; region?: string; endpoint?: string; readOnly?: boolean;
  passwordEnv?: string; tunnel?: Tunnel; color?: string;
  /** from the bridge only: whether a password is known, and where it comes from (session, keychain, saved, pgpass, mycnf, env:VAR) */
  hasPassword?: boolean; passwordSource?: string;
}
export interface Suggestion extends Partial<Conn> { source: string; uriEnv?: string }
export interface TreeNode {
  name: string; kind: string; path: string[]; leaf: boolean; detail: string;
  ref?: Record<string, any>; pk?: boolean; unique?: boolean;
}
export interface Column { name: string; type?: string; pk?: boolean }
export interface Result {
  columns?: Column[]; rows?: any[][]; docs?: any[]; count?: number; truncated?: boolean; ms?: number; affected?: number | null;
  statement?: string; kind?: string; error?: string; message?: string; collection?: string;
  // DynamoDB
  rcu?: number; scanned?: number; pages?: number; lastKey?: any; estimate?: Estimate;
  // browse
  pk?: string[]; editable?: boolean; offset?: number; keyType?: string; ttl?: number; total?: number; key?: string;
  explain?: any;
  /** browse: the table's outgoing foreign keys (their values open the referenced row), and whether the bridge can list the rows pointing to a row */
  fks?: Fk[]; refs?: boolean; where?: Record<string, any>;
}
/** A foreign key from the browsed table: cols here → refCols in `ref` (a /browse ref) */
export interface Fk { name: string; cols: string[]; label: string; ref: Record<string, any>; refCols: string[] }
/** Rows pointing to a row: `count` rows of `ref` (label) whose `cols` equal this row's `refCols` */
export interface RefGroup { name: string; label: string; ref: Record<string, any>; cols: string[]; refCols: string[]; count: number | null; error?: string }
export interface Estimate { items: number; bytes: number; avgItem: number; fullScanRcu: number; pageRcu: number; note: string }
export interface Explain { text: string; plan?: any; table?: Result | null }
export interface Relations { tables: string[]; links: { from: string; to: string; name: string; cols: string; refCols: string }[]; rows?: Record<string, number> }
export interface DdbKey { name: string; role: 'pk' | 'sk'; type: 'S' | 'N' | 'B' }
export interface DdbDescribe { table: string; keys: DdbKey[]; items: number; bytes: number; indexes: { name: string; kind: 'GSI' | 'LSI'; keys: DdbKey[] }[] }
export interface ConfirmInfo { confirm: 'write' | 'destructive'; statements: { kind: string; verb: string; text: string }[] }

const KEY = 'db-bridge';

/** Bridge from the link the bridge prints (#bridge=…&token=…), then sessionStorage; token dropped from the URL */
/** The demo: an in-browser SQLite (sql.js, asm.js build: no WebAssembly, no eval) answering the bridge's API */
export const DEMO = 'demo:';

export function loadBridge(): Bridge | null {
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.has('demo')) {
    const b = { base: DEMO, token: '' };
    sessionStorage.setItem(KEY, JSON.stringify(b));
    return b;
  }
  if (h.get('bridge') && h.get('token')) {
    const b = { base: `http://${h.get('bridge')}`, token: h.get('token')! };
    sessionStorage.setItem(KEY, JSON.stringify(b));
    h.delete('bridge'); h.delete('token');
    history.replaceState(null, '', location.pathname + location.search + (h.toString() ? `#${h}` : ''));
    return b;
  }
  try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch { return null; }
}

export function saveBridge(b: Bridge | null) {
  if (b) sessionStorage.setItem(KEY, JSON.stringify(b)); else sessionStorage.removeItem(KEY);
}

/** GET (no body) or POST (JSON body) to the bridge; a refusal throws a BridgeError carrying the answer */
export async function api<T = any>(b: Bridge, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  if (b.base === DEMO) {
    const { demoApi } = await import('./dbDemo');
    try {
      return (await demoApi(path, body as any)) as T;
    } catch (e) {
      if (e instanceof BridgeError) throw e;
      throw new BridgeError(400, String((e as Error)?.message ?? e));
    }
  }
  let r: Response;
  try {
    r = await fetch(b.base + path, {
      method: body === undefined ? 'GET' : 'POST', cache: 'no-store', signal,
      headers: { Authorization: `Bearer ${b.token}`, Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new BridgeError(0, 'unreachable');
  }
  let data: any = null;
  try { data = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new BridgeError(r.status, data?.message || `HTTP ${r.status}`, data || {});
  return data as T;
}

/** A value as text for the grid and the CSV export */
export function cellText(v: unknown): string {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') {
    const o = v as Record<string, unknown>;
    const keys = Object.keys(o);
    if (keys.length === 1 && (keys[0] === '$oid' || keys[0] === '$date' || keys[0] === '$numberDecimal' || keys[0] === '$numberLong')) return String(o[keys[0]] && typeof o[keys[0]] === 'object' ? JSON.stringify(o[keys[0]]) : o[keys[0]]);
    return JSON.stringify(v);
  }
  return String(v);
}

/** Columns and rows of a result: SQL results have them, documents get the union of their top-level fields */
export function tabular(r: Result): { columns: Column[]; rows: any[][] } {
  if (r.columns && r.rows) return { columns: r.columns, rows: r.rows };
  const docs = r.docs ?? [];
  const seen = new Map<string, number>();
  for (const d of docs.slice(0, 500)) for (const k of Object.keys(d ?? {})) seen.set(k, (seen.get(k) ?? 0) + 1);
  const pk = new Set(r.pk ?? ['_id']);
  const names = [...seen.keys()].sort((a, b) => (pk.has(b) ? 1 : 0) - (pk.has(a) ? 1 : 0));
  return { columns: names.map((n) => ({ name: n, pk: pk.has(n) })), rows: docs.map((d) => names.map((n) => d?.[n])) };
}

export function toCsv(columns: Column[], rows: any[][]): string {
  const q = (s: string) => (/[",\n\r;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
  return [columns.map((c) => q(c.name)).join(','), ...rows.map((r) => r.map((v) => q(cellText(v))).join(','))].join('\r\n');
}

export function download(name: string, text: string, type: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
