// /db: query editor. A textarea over a highlighted <pre> (same font, same box, scroll kept in step), with a small
// completion popup: keywords of the language, plus the names the page learnt from the schema tree (tables,
// columns, collections, fields, keys). Ctrl/⌘+Enter runs, Tab indents or accepts, Ctrl+Space opens the list.

import { escapeHtml } from './db';

export type Lang = 'sql' | 'mongo' | 'redis' | 'partiql';

const SQL_KW = `SELECT FROM WHERE AND OR NOT IN IS NULL LIKE ILIKE BETWEEN EXISTS AS ON JOIN LEFT RIGHT INNER OUTER FULL CROSS NATURAL USING
GROUP BY ORDER HAVING LIMIT OFFSET FETCH FIRST NEXT ROWS ONLY DISTINCT ALL UNION INTERSECT EXCEPT WITH RECURSIVE CASE WHEN THEN ELSE END
INSERT INTO VALUES UPDATE SET DELETE RETURNING CREATE TABLE VIEW INDEX UNIQUE PRIMARY KEY FOREIGN REFERENCES DROP ALTER ADD COLUMN
TRUNCATE CONSTRAINT DEFAULT CHECK EXPLAIN ANALYZE SHOW DESCRIBE BEGIN COMMIT ROLLBACK ASC DESC NULLS TRUE FALSE CAST OVER PARTITION
WINDOW FILTER LATERAL COALESCE NULLIF COUNT SUM AVG MIN MAX NOW CURRENT_DATE CURRENT_TIMESTAMP INTERVAL EXTRACT DATE_TRUNC
LOWER UPPER LENGTH SUBSTRING TRIM CONCAT REPLACE ROUND ABS JSON_EXTRACT JSONB_EACH ROW_NUMBER RANK DENSE_RANK LAG LEAD STRING_AGG
ARRAY_AGG GROUP_CONCAT PRAGMA`.split(/\s+/);
const MONGO_KW = `db find findOne aggregate countDocuments estimatedDocumentCount distinct getIndexes stats insertOne insertMany
updateOne updateMany replaceOne deleteOne deleteMany createIndex dropIndex drop sort limit skip explain getCollection
$match $group $project $sort $limit $skip $unwind $lookup $addFields $set $unset $count $facet $bucket $sample $sum $avg $min $max
$push $addToSet $first $last $eq $ne $gt $gte $lt $lte $in $nin $and $or $not $nor $exists $type $regex $elemMatch $size $all
$inc $mul $rename $setOnInsert $pull $pop ObjectId ISODate NumberLong NumberDecimal true false null`.split(/\s+/);
const REDIS_KW = `GET MGET SET DEL EXISTS TYPE TTL PTTL EXPIRE PERSIST KEYS SCAN MATCH COUNT DBSIZE INFO HGET HMGET HGETALL HKEYS HVALS HLEN
HSET HDEL HSCAN LRANGE LLEN LINDEX LPUSH RPUSH LPOP RPOP SMEMBERS SISMEMBER SCARD SADD SREM SSCAN ZRANGE ZREVRANGE ZRANGEBYSCORE ZCARD
ZSCORE ZADD ZREM ZSCAN XRANGE XREVRANGE XLEN XADD INCR INCRBY DECR APPEND STRLEN GETRANGE MEMORY USAGE OBJECT ENCODING CONFIG
CLIENT LIST SLOWLOG JSON.GET WITHSCORES LIMIT`.split(/\s+/);
const PARTIQL_KW = `SELECT FROM WHERE AND OR NOT IN IS NULL MISSING BETWEEN EXISTS begins_with contains attribute_type size INSERT INTO VALUE
UPDATE SET REMOVE DELETE RETURNING ALL OLD NEW MODIFIED ORDER BY ASC DESC`.split(/\s+/);
export const KEYWORDS: Record<Lang, string[]> = { sql: SQL_KW, mongo: MONGO_KW, redis: REDIS_KW, partiql: PARTIQL_KW };
const KWSET: Record<Lang, Set<string>> = {
  sql: new Set(SQL_KW), mongo: new Set(MONGO_KW), redis: new Set(REDIS_KW.map((k) => k.toUpperCase())), partiql: new Set(PARTIQL_KW.map((k) => k.toUpperCase())),
};

/** Highlighted HTML of the text (always ends with a newline so the last line keeps its height) */
export function highlight(text: string, lang: Lang): string {
  const out: string[] = [];
  const re = lang === 'mongo'
    ? /(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|('(?:[^'\\\n]|\\.)*'?|"(?:[^"\\\n]|\\.)*"?)|(-?\b\d+(?:\.\d+)?\b)|(\$[A-Za-z]+)|([A-Za-z_][A-Za-z0-9_]*)(?=\s*\()|([A-Za-z_][A-Za-z0-9_]*)(?=\s*:)|([A-Za-z_$][A-Za-z0-9_$]*)/g
    : lang === 'redis'
      ? /(#[^\n]*)|('(?:[^'\\\n]|\\.)*'?|"(?:[^"\\\n]|\\.)*"?)|(-?\b\d+(?:\.\d+)?\b)|(^[ \t]*[A-Za-z.]+)|(\S+:\S*)|((?!))|([A-Za-z_][A-Za-z0-9_]*)/gm
      : /(--[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/)|('(?:[^']|'')*'?)|(-?\b\d+(?:\.\d+)?\b)|("(?:[^"]|"")*"?|`[^`]*`?)|([A-Za-z_][A-Za-z0-9_]*)(?=\s*\()|((?!))|([A-Za-z_][A-Za-z0-9_$]*)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    const i = m.index!;
    if (i > last) out.push(escapeHtml(text.slice(last, i)));
    const t = escapeHtml(m[0]);
    let cls = '';
    if (m[1]) cls = 'hl-c';
    else if (m[2]) cls = 'hl-s';
    else if (m[3]) cls = 'hl-n';
    else if (m[4]) cls = lang === 'mongo' ? 'hl-o' : lang === 'redis' ? 'hl-k' : 'hl-q';
    else if (m[5]) cls = lang === 'redis' ? 'hl-q' : 'hl-f';
    else if (m[6]) cls = 'hl-q';
    else if (m[7]) {
      const w = lang === 'mongo' ? m[7] : m[7].toUpperCase();
      if (KWSET[lang].has(w)) cls = 'hl-k';
    }
    out.push(cls ? `<span class="${cls}">${t}</span>` : t);
    last = i + m[0].length;
  }
  out.push(escapeHtml(text.slice(last)));
  return out.join('') + '\n';
}

export interface Completion { label: string; kind: string; detail?: string }

export class Editor {
  readonly ta: HTMLTextAreaElement;
  private pre: HTMLElement;
  private pop: HTMLUListElement;
  private items: Completion[] = [];
  private sel = 0;
  private start = 0;
  lang: Lang = 'sql';
  /** names learnt from the tree: label → kind (table, column, collection, field, key) and optional parent */
  names = new Map<string, Completion & { parent?: string }>();
  /** asked when the user types `table.`: the page fetches the table's columns, then calls refresh() */
  onMember: (parent: string) => void = () => {};
  onRun: () => void = () => {};
  onChange: () => void = () => {};

  constructor(box: HTMLElement) {
    box.classList.add('db-ed');
    box.innerHTML = '<pre class="db-ed-hl" aria-hidden="true"></pre><textarea class="db-ed-ta" spellcheck="false" autocapitalize="off" autocomplete="off" wrap="off"></textarea><ul class="db-ed-pop" role="listbox" hidden></ul>';
    this.pre = box.querySelector('pre')!;
    this.ta = box.querySelector('textarea')!;
    this.pop = box.querySelector('ul')!;
    this.ta.addEventListener('input', () => { this.paint(); this.complete(false); this.onChange(); });
    this.ta.addEventListener('scroll', () => { this.pre.scrollTop = this.ta.scrollTop; this.pre.scrollLeft = this.ta.scrollLeft; this.close(); });
    this.ta.addEventListener('keydown', (e) => this.key(e));
    this.ta.addEventListener('blur', () => setTimeout(() => this.close(), 150));
    this.ta.addEventListener('click', () => this.close());
    this.pop.addEventListener('mousedown', (e) => {
      const li = (e.target as HTMLElement).closest('li');
      if (!li) return;
      e.preventDefault();
      this.sel = Number(li.dataset.i);
      this.accept();
    });
  }

  get value() { return this.ta.value; }
  set value(v: string) { this.ta.value = v; this.paint(); }

  /** The selected text, or the whole text */
  get runnable() {
    const { selectionStart: a, selectionEnd: b, value } = this.ta;
    return b > a ? value.slice(a, b) : value;
  }

  setLang(l: Lang, placeholder: string) {
    this.lang = l;
    this.ta.placeholder = placeholder;
    this.paint();
  }

  insert(text: string) {
    this.ta.focus();
    const { selectionStart: a, selectionEnd: b, value } = this.ta;
    this.ta.value = value.slice(0, a) + text + value.slice(b);
    this.ta.selectionStart = this.ta.selectionEnd = a + text.length;
    this.paint();
    this.onChange();
  }

  paint() { this.pre.innerHTML = highlight(this.ta.value, this.lang); this.pre.scrollTop = this.ta.scrollTop; }

  refresh() { if (!this.pop.hidden) this.complete(true); }

  private key(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); this.close(); this.onRun(); return; }
    if (e.ctrlKey && e.key === ' ') { e.preventDefault(); this.complete(true); return; }
    if (!this.pop.hidden) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        this.sel = (this.sel + (e.key === 'ArrowDown' ? 1 : this.items.length - 1)) % this.items.length;
        this.renderPop();
        return;
      }
      if (e.key === 'Tab' || e.key === 'Enter') { e.preventDefault(); this.accept(); return; }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); this.close(); return; }
    }
    if (e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); this.insert('  '); }
  }

  private complete(force: boolean) {
    const pos = this.ta.selectionStart;
    const before = this.ta.value.slice(0, pos);
    const m = before.match(/([A-Za-z_$][\w$]*)\.([\w$]*)$/) || before.match(/()([A-Za-z_$][\w$:.-]*)$/);
    const word = m ? m[2] : '';
    const parent = m && m[1] ? m[1] : '';
    if (!force && word.length < 1 && !parent) return this.close();
    this.start = pos - word.length;
    const w = word.toLowerCase();
    let list: Completion[] = [];
    if (parent && this.lang !== 'redis') {
      list = [...this.names.values()].filter((n) => n.parent === parent && n.label.toLowerCase().startsWith(w));
      if (!list.length && !(this.lang === 'mongo' && parent === 'db')) this.onMember(parent);
      if (this.lang === 'mongo' && parent === 'db') list = [...this.names.values()].filter((n) => n.kind === 'collection' && n.label.toLowerCase().startsWith(w));
      if (this.lang === 'mongo' && parent !== 'db' && !list.length) list = MONGO_KW.filter((k) => /^[a-z]/.test(k) && k.toLowerCase().startsWith(w)).map((k) => ({ label: k, kind: 'method' }));
    } else {
      const seen = new Set<string>();
      for (const n of this.names.values()) if (!n.parent && n.label.toLowerCase().startsWith(w) && !seen.has(n.label)) { seen.add(n.label); list.push(n); }
      for (const n of this.names.values()) if (n.parent && n.label.toLowerCase().startsWith(w) && !seen.has(n.label)) { seen.add(n.label); list.push(n); }
      for (const k of KEYWORDS[this.lang]) if (k.toLowerCase().startsWith(w) && !seen.has(k)) { seen.add(k); list.push({ label: k, kind: 'kw' }); }
    }
    list = list.filter((c) => c.label !== word).slice(0, 14);
    if (!list.length) return this.close();
    this.items = list;
    this.sel = 0;
    this.renderPop();
    this.place();
  }

  private renderPop() {
    this.pop.innerHTML = this.items.map((c, i) => `<li data-i="${i}" role="option" class="${i === this.sel ? 'on' : ''}"><span>${escapeHtml(c.label)}</span><em>${escapeHtml(c.kind === 'kw' ? '' : c.detail || c.kind)}</em></li>`).join('');
    this.pop.hidden = false;
    (this.pop.children[this.sel] as HTMLElement | undefined)?.scrollIntoView({ block: 'nearest' });
  }

  /** Caret position: a mirror of the textarea's text up to the caret */
  private place() {
    const cs = getComputedStyle(this.ta);
    const lines = this.ta.value.slice(0, this.ta.selectionStart).split('\n');
    const lh = parseFloat(cs.lineHeight) || 18;
    const ctx = document.createElement('canvas').getContext('2d')!;
    ctx.font = `${cs.fontSize} ${cs.fontFamily}`;
    const x = ctx.measureText(lines[lines.length - 1]).width + parseFloat(cs.paddingLeft) - this.ta.scrollLeft;
    const y = lines.length * lh + parseFloat(cs.paddingTop) - this.ta.scrollTop + 2;
    this.pop.style.left = `${Math.max(0, Math.min(x, this.ta.clientWidth - 220))}px`;
    this.pop.style.top = `${Math.min(y, this.ta.clientHeight + 4)}px`;
  }

  private accept() {
    const c = this.items[this.sel];
    if (!c) return;
    const pos = this.ta.selectionStart;
    let label = c.label;
    if ((this.lang === 'sql' || this.lang === 'partiql') && c.kind !== 'kw' && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(label)) label = `"${label.replace(/"/g, '""')}"`;
    this.ta.value = this.ta.value.slice(0, this.start) + label + this.ta.value.slice(pos);
    this.ta.selectionStart = this.ta.selectionEnd = this.start + label.length;
    this.close();
    this.paint();
    this.onChange();
  }

  close() { this.pop.hidden = true; }
}
