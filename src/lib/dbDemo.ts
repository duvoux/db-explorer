// /db demo: the bridge's HTTP API answered in the browser by SQLite (sql.js, asm.js build: plain JavaScript, no
// WebAssembly and no eval, so the page's CSP stays as it is). A small shop database is generated on first use
// (fixed seed: same data on every visit): categories (tree), suppliers, products, tags (N-N), customers (who referred
// whom), employees (managers), orders, order lines (N-N), reviews. Read-only, like a bridge without --write: anything
// but a read is refused, and the database itself runs with PRAGMA query_only.

import { BridgeError, type Fk, type RefGroup } from './db';

// sql.js has no bundled types: the little used here
interface Stmt { getColumnNames(): string[]; step(): boolean; get(): any[]; getSQL(): string; bind(p: any[]): boolean; free(): void }
interface Db {
  exec(sql: string, params?: any[]): { columns: string[]; values: any[][] }[];
  run(sql: string, params?: any[]): void;
  prepare(sql: string): Stmt;
  iterateStatements(sql: string): Iterable<Stmt>;
}

const MAX_ROWS = 5000;
const CONN = { id: 'demo', name: 'demo-shop', engine: 'sqlite', path: 'demo-shop.sqlite', readOnly: true, color: '#ffd700' };
let dbp: Promise<Db> | null = null;

// ── The data ──

function rng(seed: number) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const SCHEMA = `
CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent_id INTEGER REFERENCES categories(id));
CREATE TABLE suppliers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL, email TEXT);
CREATE TABLE products (id INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  category_id INTEGER NOT NULL REFERENCES categories(id), supplier_id INTEGER REFERENCES suppliers(id),
  price NUMERIC(10,2) NOT NULL, stock INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE product_tags (product_id INTEGER NOT NULL REFERENCES products(id), tag_id INTEGER NOT NULL REFERENCES tags(id),
  PRIMARY KEY (product_id, tag_id));
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, country TEXT NOT NULL, city TEXT,
  created_at TEXT NOT NULL, referred_by INTEGER REFERENCES customers(id));
CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT NOT NULL, title TEXT NOT NULL, manager_id INTEGER REFERENCES employees(id));
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
  employee_id INTEGER REFERENCES employees(id), placed_at TEXT NOT NULL, status TEXT NOT NULL, shipping_country TEXT NOT NULL);
CREATE TABLE order_items (order_id INTEGER NOT NULL REFERENCES orders(id), product_id INTEGER NOT NULL REFERENCES products(id),
  qty INTEGER NOT NULL, unit_price NUMERIC(10,2) NOT NULL, PRIMARY KEY (order_id, product_id));
CREATE TABLE reviews (id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id), rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5), title TEXT, created_at TEXT NOT NULL);
CREATE INDEX products_category ON products(category_id);
CREATE INDEX products_supplier ON products(supplier_id);
CREATE INDEX orders_customer ON orders(customer_id);
CREATE INDEX orders_placed ON orders(placed_at);
CREATE INDEX order_items_product ON order_items(product_id);
CREATE INDEX reviews_product ON reviews(product_id);
CREATE VIEW order_totals AS
  SELECT o.id AS order_id, c.name AS customer, o.placed_at, o.status, SUM(i.qty) AS items, ROUND(SUM(i.qty * i.unit_price), 2) AS total
  FROM orders o JOIN customers c ON c.id = o.customer_id JOIN order_items i ON i.order_id = o.id GROUP BY o.id;
`;

function seed(db: Db) {
  const r = rng(20261219);
  const pick = <T>(a: T[]): T => a[Math.floor(r() * a.length)];
  const int = (a: number, b: number) => a + Math.floor(r() * (b - a + 1));
  const day = (from: number, span: number) => new Date(Date.UTC(2024, 0, 1) + (from + Math.floor(r() * span)) * 864e5).toISOString().slice(0, 10);
  db.run('BEGIN');
  db.exec(SCHEMA);
  const ins = (t: string, rows: any[][]) => {
    if (!rows.length) return;
    const s = db.prepare(`INSERT INTO ${t} VALUES (${rows[0].map(() => '?').join(', ')})`);
    for (const row of rows) { s.bind(row); s.step(); }
    s.free();
  };
  const cats: [number, string, number | null][] = [
    [1, 'Computing', null], [2, 'Laptops', 1], [3, 'Accessories', 1], [4, 'Keyboards', 3], [5, 'Mice', 3], [6, 'Audio', null],
    [7, 'Headphones', 6], [8, 'Speakers', 6], [9, 'Home', null], [10, 'Kitchen', 9], [11, 'Coffee', 10], [12, 'Lighting', 9],
    [13, 'Outdoor', null], [14, 'Camping', 13],
  ];
  ins('categories', cats);
  const leaf = [2, 4, 5, 7, 8, 11, 12, 14];
  const sup = ['Nordwind GmbH', 'Atelier Lumen', 'Kōbō Sound', 'Pampa Outdoor', 'Bytewise Ltd', 'Café Origen', 'Fjord Tools', 'Maison Pixel'];
  const supC = ['DE', 'FR', 'JP', 'AR', 'GB', 'CO', 'NO', 'FR'];
  ins('suppliers', sup.map((n, i) => [i + 1, n, supC[i], `orders@${n.toLowerCase().replace(/[^a-z]+/g, '')}.example`]));
  const nouns: Record<number, string[]> = {
    2: ['Ultrabook 13', 'Workstation 16', 'Chromebook 14', 'Gaming 17'], 4: ['Mechanical TKL', 'Low-profile', 'Ergo split', 'Compact 60%'],
    5: ['Vertical mouse', 'Trackball', 'Silent mouse', 'Travel mouse'], 7: ['Studio cans', 'ANC earbuds', 'Open-back', 'Sport buds'],
    8: ['Bookshelf pair', 'Bluetooth cube', 'Soundbar', 'Smart speaker'], 11: ['Espresso machine', 'Grinder', 'Pour-over kit', 'Moka pot'],
    12: ['Desk lamp', 'LED strip', 'Floor lamp', 'Smart bulb'], 14: ['Tent 2p', 'Sleeping bag', 'Stove', 'Headlamp'],
  };
  const products: any[][] = [];
  let pid = 0;
  for (const c of leaf) for (const n of nouns[c]) for (const v of ['', ' Pro']) {
    pid++;
    products.push([pid, `SKU-${String(pid).padStart(4, '0')}`, n + v, c, r() < 0.92 ? int(1, sup.length) : null,
      Math.round((15 + r() * (c === 2 ? 1800 : 260)) * (v ? 1.4 : 1) * 100) / 100, int(0, 240), day(-400, 380)]);
  }
  ins('products', products);
  const tags = ['new', 'bestseller', 'eco', 'refurbished', 'wireless', 'premium', 'gift', 'bundle', 'clearance', 'handmade', 'compact', 'pro'];
  ins('tags', tags.map((t, i) => [i + 1, t]));
  const pt: any[][] = [];
  for (const p of products) { const k = int(1, 4); const seen = new Set<number>(); for (let i = 0; i < k; i++) { const t = int(1, tags.length); if (!seen.has(t)) { seen.add(t); pt.push([p[0], t]); } } }
  ins('product_tags', pt);
  const first = ['Alice', 'Bruno', 'Chloé', 'Diego', 'Emma', 'Farid', 'Gaëlle', 'Hugo', 'Inès', 'Jules', 'Kenji', 'Léa', 'Mateo', 'Nora', 'Oscar', 'Paula', 'Quentin', 'Rosa', 'Sami', 'Tess'];
  const last = ['Martin', 'García', 'Müller', 'Rossi', 'Dubois', 'Silva', 'Novak', 'Sato', 'Kowalski', 'Haddad', 'Moreau', 'López'];
  const places: [string, string][] = [['FR', 'Lyon'], ['FR', 'Paris'], ['FR', 'Nantes'], ['ES', 'Madrid'], ['ES', 'Valencia'], ['DE', 'Berlin'], ['BE', 'Gent'], ['IT', 'Torino'], ['GB', 'Leeds'], ['US', 'Austin'], ['CA', 'Montréal'], ['JP', 'Osaka']];
  const customers: any[][] = [];
  for (let i = 1; i <= 120; i++) {
    const n = `${pick(first)} ${pick(last)}`, [co, ci] = pick(places);
    customers.push([i, n, `${n.toLowerCase().normalize('NFD').replace(/[^a-z ]/g, '').replace(' ', '.')}${i}@mail.example`, co, ci, day(-300, 690), i > 10 && r() < 0.3 ? int(1, i - 1) : null]);
  }
  ins('customers', customers);
  ins('employees', [[1, 'Margaux Lefèvre', 'Head of sales', null], [2, 'Tomás Ruiz', 'Sales lead', 1], [3, 'Anna Becker', 'Sales lead', 1],
    [4, 'Yuki Tanaka', 'Account manager', 2], [5, 'Omar Benali', 'Account manager', 2], [6, 'Clara Fontaine', 'Account manager', 3],
    [7, 'Pietro Conti', 'Account manager', 3], [8, 'Sofia Lind', 'Support', 1], [9, 'Lucas Petit', 'Support', 8], [10, 'Ada Nwosu', 'Intern', 4]]);
  const status = ['delivered', 'delivered', 'delivered', 'delivered', 'shipped', 'paid', 'new', 'cancelled', 'refunded'];
  const orders: any[][] = [], items: any[][] = [];
  for (let o = 1; o <= 600; o++) {
    const c = customers[Math.floor(Math.pow(r(), 1.6) * customers.length)];
    orders.push([o, c[0], r() < 0.85 ? int(4, 7) : null, `${day(0, 715)}T${String(int(7, 22)).padStart(2, '0')}:${String(int(0, 59)).padStart(2, '0')}:00Z`, pick(status), c[3]]);
    const seen = new Set<number>();
    for (let k = int(1, 5); k > 0; k--) {
      const p = products[Math.floor(Math.pow(r(), 1.3) * products.length)];
      if (seen.has(p[0])) continue;
      seen.add(p[0]);
      items.push([o, p[0], int(1, 3), Math.round(p[5] * (r() < 0.2 ? 0.85 : 1) * 100) / 100]);
    }
  }
  ins('orders', orders);
  ins('order_items', items);
  const titles = ['Great value', 'Does the job', 'Not as described', 'Love it', 'Broke after a month', 'Excellent', 'Too noisy', 'Perfect gift'];
  const reviews: any[][] = [];
  for (let i = 1; i <= 250; i++) { const it = items[int(0, items.length - 1)], o = orders[it[0] - 1]; reviews.push([i, it[1], o[1], Math.max(1, Math.min(5, Math.round(3.8 + (r() - 0.5) * 4))), pick(titles), o[3].slice(0, 10)]); }
  ins('reviews', reviews);
  db.run('COMMIT');
  db.run('ANALYZE');
  db.run('PRAGMA query_only = 1');
}

function open(): Promise<Db> {
  dbp ??= (async () => {
    // @ts-ignore - no type declarations for the asm.js build
    const mod = await import('sql.js/dist/sql-asm.js');
    const init = (mod.default ?? mod) as (o?: object) => Promise<{ Database: new () => Db }>;
    const SQL = await init();
    const db = new SQL.Database();
    seed(db);
    return db;
  })();
  return dbp;
}

// ── Helpers, as in db-bridge.py ──

const q = (n: string) => '"' + String(n).replace(/"/g, '""') + '"';
const lit = (v: any) => (v === null || v === undefined ? 'NULL' : typeof v === 'number' && Number.isFinite(v) ? String(v) : typeof v === 'boolean' ? (v ? '1' : '0') : `'${String(v).replace(/'/g, "''")}'`);
const node = (name: string, kind: string, path: string[], leaf = false, detail = '', extra: Record<string, any> = {}) => ({ name, kind, path, leaf, detail, ...extra });
const rows = (db: Db, sql: string) => db.exec(sql)[0]?.values ?? [];
const deny = (m: string) => new BridgeError(403, m, { denied: true, demo: true });

const READ = /^(SELECT|WITH|VALUES|EXPLAIN|TABLE)\b/i;
function kind(stmt: string): 'read' | 'write' {
  const s = stmt.replace(/^(\s|--[^\n]*\n|\/\*[\s\S]*?\*\/)+/, '');
  if (READ.test(s)) return 'read';
  if (/^PRAGMA\b/i.test(s) && !s.includes('=')) return 'read';
  return 'write';
}

function columns(db: Db, table: string) {
  const t = rows(db, `SELECT type FROM sqlite_master WHERE name = ${lit(table)} AND type IN ('table', 'view')`);
  if (!t.length) throw new Error(`no table ${table}`);
  const info = rows(db, `PRAGMA table_info(${q(table)})`);
  const pk = info.filter((r) => r[5]).sort((a, b) => a[5] - b[5]).map((r) => r[1] as string);
  return { kind: t[0][0] as string, cols: info.map((r) => ({ name: r[1] as string, type: r[2] as string, nullable: !r[3], pk: !!r[5] })), pk };
}

const tables = (db: Db) => rows(db, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY 1").map((r) => r[0] as string);

/** Outgoing foreign keys of a table (referenced columns default to the target's primary key) */
function fksOut(db: Db, table: string): Fk[] {
  const g = new Map<number, Fk>();
  for (const r of rows(db, `PRAGMA foreign_key_list(${q(table)})`)) {
    let f = g.get(r[0]);
    if (!f) g.set(r[0], (f = { name: `fk_${table}_${r[0]}`, cols: [], label: r[2], ref: { db: 'main', table: r[2] }, refCols: [] }));
    f.cols.push(r[3]);
    f.refCols.push(r[4] ?? '');
  }
  for (const f of g.values()) if (f.refCols.some((c) => !c)) f.refCols = columns(db, f.label).pk;
  return [...g.values()];
}

function query(db: Db, text: string, limit: number) {
  const out: any[] = [];
  const stmts: string[] = [];
  // parse first: a write anywhere refuses the whole script, as the bridge does without --write
  for (const st of db.iterateStatements(text)) { stmts.push(st.getSQL()); st.free(); }
  if (!stmts.length) throw new Error('nothing to run');
  if (stmts.length > 50) throw new Error('at most 50 statements at a time');
  const bad = stmts.find((s) => kind(s) !== 'read');
  if (bad) throw deny(`the demo is read-only: ${bad.trim().split(/\s+/)[0].toUpperCase()} refused`);
  for (const sql of stmts) {
    const t0 = performance.now();
    let st: Stmt | null = null;
    try {
      st = db.prepare(sql);
      const cols = st.getColumnNames();
      const data: any[][] = [];
      let more = false;
      while (st.step()) { if (data.length >= limit) { more = true; break; } data.push(st.get()); }
      out.push({ columns: cols.map((n) => ({ name: n, type: '' })), rows: data, count: data.length, truncated: more, statement: sql.slice(0, 300), kind: 'read', ms: Math.round(performance.now() - t0) });
    } catch (e) {
      out.push({ error: String((e as Error).message ?? e).replace(/attempt to write a readonly database/, 'the demo is read-only'), statement: sql.slice(0, 300), kind: 'read' });
      break;
    } finally {
      st?.free();
    }
  }
  return { results: out };
}

function where(w: Record<string, any> | undefined, cols: { name: string }[]) {
  const names = new Set(cols.map((c) => c.name));
  const parts = Object.entries(w ?? {}).map(([k, v]) => {
    if (!names.has(k)) throw new Error(`no column ${k}`);
    return v === null ? `${q(k)} IS NULL` : `${q(k)} = ${lit(v)}`;
  });
  return parts.length ? ` WHERE ${parts.join(' AND ')}` : '';
}

function browse(db: Db, body: any) {
  const ref = body.ref ?? {};
  const { kind: k, cols, pk } = columns(db, ref.table);
  const lim = Math.max(1, Math.min(Number(body.limit) || 200, MAX_ROWS)), off = Math.max(0, Number(body.offset) || 0);
  const order = pk.length ? ` ORDER BY ${pk.map(q).join(', ')}` : '';
  const t0 = performance.now();
  const sql = `SELECT * FROM ${q(ref.table)}${where(body.where, cols)}${order} LIMIT ${lim + 1} OFFSET ${off}`;
  const data = rows(db, sql);
  return {
    columns: cols.map((c) => ({ name: c.name, type: c.type, pk: c.pk })), rows: data.slice(0, lim), count: Math.min(data.length, lim),
    truncated: data.length > lim, ms: Math.round(performance.now() - t0), pk, editable: false, offset: off,
    fks: k === 'table' ? fksOut(db, ref.table) : [], refs: k === 'table' && pk.length > 0, where: body.where ?? undefined,
  };
}

/** Rows pointing to one row: every foreign key of every table that references this table, with a count */
function refs(db: Db, body: any): { refs: RefGroup[] } {
  const table = body.ref?.table, row = body.row ?? {};
  const out: RefGroup[] = [];
  for (const t of tables(db)) {
    for (const f of fksOut(db, t)) {
      if (f.label !== table || f.refCols.some((c) => !(c in row))) continue;
      const w = f.cols.map((c, i) => `${q(c)} = ${lit(row[f.refCols[i]])}`).join(' AND ');
      const n = rows(db, `SELECT count(*) FROM ${q(t)} WHERE ${w}`)[0][0] as number;
      out.push({ name: f.name, label: t, ref: { db: 'main', table: t }, cols: f.cols, refCols: f.refCols, count: n });
    }
  }
  return { refs: out };
}

function tree(db: Db, path: string[]) {
  if (!path.length) {
    return rows(db, "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY 1").map(([n, t]) => {
      const c = t === 'table' ? rows(db, `SELECT count(*) FROM ${q(n)}`)[0][0] : null;
      return node(n, t, [n], false, c === null ? 'view' : `${c} rows`, { ref: { db: 'main', table: n } });
    });
  }
  const { cols } = columns(db, path[0]);
  const out: any[] = cols.map((c) => node(c.name, 'column', [...path, c.name], true, (c.type || 'any') + (c.nullable ? '' : ' not null'), { pk: c.pk }));
  for (const r of rows(db, `PRAGMA index_list(${q(path[0])})`)) {
    const cs = rows(db, `PRAGMA index_info(${q(r[1])})`).map((x) => x[2] ?? '?').join(', ');
    out.push(node(r[1], 'index', [...path, '#' + r[1]], true, `(${cs})`, { unique: !!r[2] }));
  }
  for (const f of fksOut(db, path[0])) out.push(node(f.name, 'fk', [...path, '→' + f.name], true, `(${f.cols.join(', ')}) → ${f.label} (${f.refCols.join(', ')})`));
  return out;
}

function explain(db: Db, text: string) {
  const stmts: string[] = [];
  for (const st of db.iterateStatements(text)) { stmts.push(st.getSQL()); st.free(); }
  if (stmts.length !== 1) throw new Error('EXPLAIN takes one statement');
  if (kind(stmts[0]) !== 'read') throw deny('the demo is read-only');
  const depth = new Map<number, number>([[0, 0]]);
  const lines = rows(db, 'EXPLAIN QUERY PLAN ' + stmts[0]).map(([id, parent, , detail]) => {
    depth.set(id, (depth.get(parent) ?? 0) + 1);
    return '  '.repeat(depth.get(id)! - 1) + '→ ' + detail;
  });
  return { text: lines.join('\n') };
}

function relations(db: Db) {
  const ts = tables(db);
  const links = ts.flatMap((t) => fksOut(db, t).map((f) => ({ name: f.name, from: t, to: f.label, cols: f.cols.join(', '), refCols: f.refCols.join(', ') })));
  return { tables: ts, links, rows: Object.fromEntries(ts.map((t) => [t, rows(db, `SELECT count(*) FROM ${q(t)}`)[0][0]])) };
}

/** One request of the bridge's API */
export async function demoApi(path: string, body: any = {}): Promise<any> {
  if (path === '/bridge') {
    return {
      version: 'demo', write: false, maxRows: MAX_ROWS, timeout: 0, store: 'demo', keychain: false, ssh: false, ssm: false, open: [], demo: true,
      engines: [{ id: 'sqlite', label: 'SQLite', kind: 'sql', lang: 'sql', port: 0, fields: ['path'], can: ['explain', 'relations'], available: true, pip: '' }],
    };
  }
  if (path === '/connections') return { connections: [CONN] };
  if (path === '/discover') return { suggestions: [] };
  if (path.startsWith('/connections/') || path === '/edit' || path === '/native') throw deny('the demo is read-only');
  const db = await open();
  switch (path) {
    case '/connect': {
      const v = rows(db, 'SELECT sqlite_version()')[0][0];
      return { version: `SQLite ${v} (demo)`, db: 'main', ms: 0 };
    }
    case '/disconnect': return { ok: true };
    case '/tree': return { nodes: tree(db, (body.path ?? []).map(String)) };
    case '/query': return query(db, String(body.text ?? ''), Math.max(1, Math.min(Number(body.limit) || 1000, MAX_ROWS)));
    case '/explain': return explain(db, String(body.text ?? ''));
    case '/browse': return browse(db, body);
    case '/refs': return refs(db, body);
    case '/relations': return relations(db);
  }
  throw new BridgeError(404, `no route ${path}`);
}
